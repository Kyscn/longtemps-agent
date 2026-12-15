"""Grade the evidence in an already-authorized current memory. No score is calculated here."""

import re
import unicodedata
from datetime import datetime, timedelta


def _term(value):
    if not isinstance(value, str):
        return ""
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _terms(values):
    if isinstance(values, str):
        values = [values]
    return {term for value in (values or []) if (term := _term(value))}


def _has_ref(value):
    if isinstance(value, list):
        return any(_has_ref(ref) for ref in value)
    return bool(_term(value))


def _record_evidence(memory):
    source = memory.get("source") or {}
    if isinstance(source, dict) and (source.get("ref") or
            (source.get("session_id") and source.get("user_event_seq") is not None)):
        return True
    return _has_ref(source) or _has_ref(memory.get("evidence_refs"))


def _evidenced_attributes(memory):
    return [a for a in memory.get("attributes") or [] if isinstance(a, dict)
            and a.get("subject") and a.get("key") and a.get("value") not in (None, "")
            and a.get("polarity") in ("affirmed", "denied") and _has_ref(a.get("evidence"))]


def _entity_groups(memory, *, include_unbound_aliases=True):
    groups = []
    for item in memory.get("entities") or []:
        if isinstance(item, dict):
            groups.append(_terms([item.get("name") or item.get("key")]) | _terms(item.get("aliases")))
        else:
            groups.append(_terms([item]))
    aliases = memory.get("entity_aliases", memory.get("aliases"))
    if isinstance(aliases, dict):
        for name, related in aliases.items():
            groups.append(_terms([name]) | _terms(related))
    elif aliases and include_unbound_aliases:
        # Old flat aliases have no owner information; spelling variants must not
        # count as a second independent scene cue.
        groups.append(set().union(*groups) | _terms(aliases))
    return groups


def applicable_rule(spec, memory):
    """Scope matching only. The selector additionally enforces revision, validity and access."""
    if (memory.get("kind") != "agreement" or memory.get("agreement_mode") != "standing"
            or memory.get("status") != "current" or memory.get("storage") != "active"):
        return False
    topics = memory.get("applicable_topics", memory.get("rule_topics", memory.get("topics")))
    if memory.get("scope") in ("every_turn", "global") and not topics:
        return True
    return bool(_terms(topics) & _terms(spec.get("topics")))


def _date_match(value, window):
    """Compare an instant or a local calendar day with [start, end). Partial days are unknown."""
    if not value:
        return "unknown"
    try:
        start, end = (datetime.fromisoformat(str(window[k]).replace("Z", "+00:00"))
                      if window.get(k) else None for k in ("from_inclusive", "to_exclusive"))
        limits = [bound for bound in (start, end) if bound is not None]
        if not limits or any(bound.tzinfo is None for bound in limits) or (start and end and start >= end):
            return "unknown"
        event = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if len(str(value)) == 10:
            day = event.replace(tzinfo=limits[0].tzinfo)
            tomorrow = day + timedelta(days=1)
            if (start and tomorrow <= start) or (end and day >= end):
                return "conflict"
            if (start and day < start) or (end and tomorrow > end):
                return "unknown"
        elif event.tzinfo is None:
            return "unknown"
        elif (start and event < start) or (end and event >= end):
            return "conflict"
        return "match"
    except (ValueError, OverflowError, TypeError):
        return "unknown"


def _contains_cue(text, cue):
    """A short quoted cue can be part of an evidenced sentence. Avoid simple negated mentions."""
    for match in re.finditer(re.escape(cue), _term(text)):
        clause = re.split(r"[，。！？；,.!?;]", _term(text)[:match.start()])[-1]
        if not re.search(r"(?:没(?:有)?|未|并非|不是|否认|不曾|不)[^\s]{0,3}$", clause):
            return True
    return False


def _constraint(condition, attrs, expected):
    if not isinstance(condition, dict) or not all(condition.get(k) not in (None, "")
                                                  for k in ("subject", "key", "value")):
        return "unknown"
    polarities = {a["polarity"] for a in attrs
                  if all(a[k] == condition[k] for k in ("subject", "key", "value"))}
    if polarities - {expected}:
        return "conflict"
    return "match" if expected in polarities else "unknown"


def blend_neighbors(spec, rows, cosines, provider, hits, neighbors, at):
    """Admit a witnessed association as secondary evidence behind its direct seed."""
    from .lexical import terms
    by_id = {row["memory"]["memory_id"]: row for row in rows}
    links = {h["memory_id"]: h for h in neighbors if h["memory_id"] in by_id}
    peak = max((h["rrf"] for h in hits.values()), default=0)
    for signal in hits.values():
        signal["direct_rrf"] = signal["rrf"]
    nearby = [by_id[k] for k in links if k not in hits]
    signals = fuse(spec, nearby, {k:cosines[k] for k in links if k not in hits and k in cosines}, provider)
    clues = re.sub(r"今天|明天|昨天|后天|上午|下午|明早|晚上|现在|几点|时候|我要|能否|是否|一下|(?:下|上|本)?周[一二三四五六日天]?", " ", spec["query_text"])
    keywords = set(terms(clues))
    for mid, signal in signals.items():
        overlap = keywords.intersection(terms(by_id[mid]["memory"].get("body", "")))
        if not (signal["bm25"] > 0 and overlap or (cosines.get(mid) or 0) >= (.50 if provider == "ollama" else .35)):
            continue
        hits[mid] = {**signal, "rrf": min(signal["rrf"], peak*.88)}
    # Use the direct-seed snapshot only. A newly admitted neighbor cannot become
    # another origin, or turn a general association into a personal claim.
    if peak and not any(spec.get(k) for k in ("asked_key","time_window","working_plan_query","requires_user_witness","must","must_not","attachment_only")):
        from persona_memory.policy.api import high_risk
        for mid, link in links.items():
            seed = hits.get(link["seed"], {})
            if mid in hits or not seed.get("direct_rrf") or link["hop"] not in (1, 2) or link["weight"] < .4:
                continue
            if seed.get("bm25", 0) <= 0 and (seed.get("vector_similarity") or 0) < .5:
                continue
            memory = by_id[mid]["memory"]
            if (not memory.get("evidence_refs") or memory.get("attachment") or high_risk(memory)
                    or memory.get("owner_role") in ("third_party","uncertain")
                    or memory.get("evidence_mode") in ("reported","hypothetical","inferred")
                    or memory.get("kind") not in ("event","fact") or memory.get("entry_role")=="plan"):
                continue
            strength = min(.85,link["weight"])*(.9 if link["hop"]==1 else .75)
            hits[mid] = {"rrf":seed["direct_rrf"]*strength, "bm25":by_id[mid].get("bm25",0),
                         "vector_similarity":cosines.get(mid)}
    now = datetime.fromisoformat(at)
    for mid, signal in hits.items():
        row = by_id[mid]["memory"]
        stamp = row.get("last_reconfirmed_at") or row.get("first_user_evidence_at")
        age = max(0, (now-datetime.fromisoformat(stamp)).total_seconds()/86400) if stamp else None
        recency = .002/(1+age/30) if age is not None else 0
        link = links.get(mid)
        if link:
            signal.update(graph_hop=link["hop"], graph_weight=link["weight"], graph_seed=link["seed"])
        signal["rrf"] *= 1 + recency + (.018*link["weight"]/link["hop"] if link else 0)


def fuse(spec, rows, cosines, provider):
    """RRF over qualifying lexical and semantic hits. Recency never creates a hit."""
    import re
    if spec.get("previous_question"):
        from .answer_value import pure_question
        previous=[r["memory"] for r in rows if r["memory"].get("user_record") and pure_question(r["memory"]["body"])]
        if not previous:return {}
        from datetime import datetime
        last=max(previous,key=lambda m:(datetime.fromisoformat(m["source"]["at"]),m["memory_id"]))
        mid=last["memory_id"]
        lexical=next((r.get("bm25",0) for r in rows if r["memory"]["memory_id"]==mid),0)
        return {mid:{"rrf":1/61,"matched_original_question":True,"bm25":lexical,
                     "vector_similarity":cosines.get(mid),"strong_lex_hit":False,
                     "lex_hit":False,"sem_hit":False,"provider":provider}}
    question=spec["query_text"]
    from .preference import choice_verb,preference_witnesses
    verb=choice_verb(question) if spec.get("requires_user_witness") and not any(
        spec.get(k) for k in ("asked_key","must","must_not","time_window","entities","entity_hints")) else None
    choices=preference_witnesses(verb,rows) if verb else None
    if choices is not None:
        # Compare viable answers to each other. Repeated old questions must not set their cutoff.
        rows=[row for row in rows if row["memory"]["memory_id"] in choices]
        cosines={key:value for key,value in cosines.items() if key in choices}
    lexical = {r["memory"]["memory_id"]:r.get("bm25",0) for r in rows}
    best = max(lexical.values(),default=0)
    lex = sorted((k for k,v in lexical.items() if v > 0 and v >= best*.18),
                 key=lambda k:(-lexical[k],k))
    minimum = .42 if provider=="ollama" else .20
    cutoff = max(minimum,max(cosines.values(),default=0)-.10)
    semantic = sorted((k for k,v in cosines.items() if v>=cutoff),key=lambda k:(-cosines[k],k))
    lex_set, sem_set = set(lex), set(semantic)
    scores = {}
    for ranking in (lex,semantic):
        for rank,k in enumerate(ranking,1):
            scores[k] = scores.get(k,0)+1/(60+rank)
    recent_advice = []
    if spec.get("last_assistant_advice"):
        advice = [r["memory"] for r in rows if r["memory"].get("advice_reply")]
        if advice:
            from datetime import datetime
            latest = max(advice, key=lambda m:datetime.fromisoformat(m["source"]["at"]))
            recent_advice = [m for m in advice if m["source"]["turn_ref"] == latest["source"]["turn_ref"]]
            scores = {m["memory_id"]:1/(60+m["reply_part"]+1) for m in recent_advice}
    result = {}
    personal_method=bool(re.search(r"我|我们|咱",question) and re.search(r"怎么|怎样|如何|什么(?:招|办法)|想.*安排|避免",question))
    for row in rows:
        m = row["memory"]
        mid = m["memory_id"]
        body=" ".join(filter(None,[m.get("body"),m.get("canonical_text"),*m.get("tags",[])]))
        if choices is not None and mid not in choices:
            continue
        choice_hit=choices is not None and provider=="ollama" and mid in sem_set and cosines[mid]>=.50
        if row.get("working_plan") and spec.get("working_plan_query"):
            scores.setdefault(mid,1/61)
        if not recent_advice and spec.get("conversational_recall") and not (row.get("working_plan") and spec.get("working_plan_query")):
            from .lexical import terms
            substantive=terms(re.sub(r"今天|明天|上午|下午|晚上|是不是|还要多久|现在|来着|几[点时]|[零一二两三四五六七八九十0-9]+[点时分]|我要|我想|要去|是否|有点|这个|那个|帮我|一下"," ",question))
            if not choice_hit and not any(t in body for t in substantive) and cosines.get(mid,0)<(.62 if provider=="ollama" else .45):continue
        if mid not in scores:
            continue
        if spec.get("open_advice"):
            from .lexical import terms
            # A venue/date or the word "recommend" alone is no evidence about
            # what the user is selecting. Remove framing shared with the card.
            focus = re.sub(r"(?:推荐|建议)[^，。！？?]{0,40}?(?:今天|明天|昨天|当日|当时)的", " ", question)
            for name in m.get("entities", ()):
                if isinstance(name,str) and name:
                    focus = re.sub(re.escape(name) + r"(?=今天|明天|昨天|当时|那里|附近|这次)", " ", focus)
            focus = re.sub(r"推荐|建议|关于|挑选|怎么选|怎么安排|你能|给我|为我|帮我|一些|有些|今天|明天|昨天|一道|一个|一下", " ", focus)
            clues = terms(focus)
            if not clues or not any(term in body for term in clues):
                if not choice_hit and (m.get("kind") != "preference" or cosines.get(mid,0) < .58):
                    continue
        if personal_method:
            if (not re.search(r"我|咱|自己|(?:先|就|再|要|把|用).{1,12}(?:后|再|就)",body)
                    or re.search(r"(?:我(?:本人)?(?:没(?:有)?|未)(?:参与|参加|采用|试过)|(?:没(?:有)?|未)(?:帮.{0,4}解决|解决|奏效|见效|报告效果|记录.{0,6}(?:做法|效果))|(?:我的|我自己).{0,7}(?:还没|尚未)|仅(?:为|是)他人)",body)):
                continue
        if not choice_hit and re.search(r"偏好|喜好|我(?:最|更)?喜欢(?:什么|哪)",spec["query_text"]) and m.get("kind")!="preference":
            continue
        if spec.get("entity_hints") and not any(h in body for h in spec["entity_hints"]):
            continue
        result[mid] = {
            "rrf": scores[mid], "bm25": lexical[mid], "vector_similarity": cosines.get(mid),
            "lex_hit": mid in lex_set, "sem_hit": mid in sem_set, "provider": provider,
            "strong_lex_hit": lexical[mid] > 0 and lexical[mid] >= best * .45,
            "matched_working_plan": bool(row.get("working_plan") and spec.get("working_plan_query")),
            "matched_recent_advice": bool(recent_advice and m in recent_advice),
        }
    return result


def grade(spec, memory, sources=(), *, verified_event_target=False):
    """Return an internal grade, reason codes, tie strength and permitted field keys."""
    if spec.get("quoted_utterance") and "verified_quoted_utterance" in sources:
        return {"grade": 2, "reasons": ["verified_quoted_utterance"], "match_strength": 1,
                "field_keys": ["body"], "public_attributes": [], "scene_match": False, "unique_scene_key": None}
    if spec.get("user_statement") and "verified_user_statement" in sources:
        return {"grade": 2, "reasons": ["verified_user_statement"], "match_strength": 1,
                "field_keys": ["body"], "public_attributes": [], "scene_match": False, "unique_scene_key": None}
    if not applicable_rule(spec, memory):
        return _evidence_grade(spec, memory, sources, verified_event_target)
    rule = {"grade": 2, "reasons": ["applicable_standing_rule"], "match_strength": 1,
            "field_keys": ["body"], "public_attributes": [], "scene_match": False, "unique_scene_key": None}
    if spec.get("asked_key"):
        # A covered rule action can still supply a newly requested, grounded fact.
        fact = _evidence_grade(spec, memory, sources, verified_event_target)
        if fact["grade"] == 2 and spec["asked_key"] in fact["field_keys"]:
            rule["field_keys"].extend(fact["field_keys"])
            rule["public_attributes"] = fact["public_attributes"]
            rule["context_attributes"] = fact.get("context_attributes", [])
            rule["context_cues"] = fact.get("context_cues", [])
            rule["reasons"].extend(fact["reasons"])
            rule["match_strength"] += fact["match_strength"]
    return rule


def _evidence_grade(spec, memory, sources, verified_event_target):
    reasons, missing, field_keys, public_attrs = [], [], [], []
    strength = 0
    scene_match = False
    unique_scene_key = None

    def result(level):
        return {"grade": level, "reasons": reasons + missing, "match_strength": strength,
                "field_keys": list(dict.fromkeys(field_keys)) if level else [],
                "public_attributes": [a for a in public_attrs if a["key"] in field_keys] if level else [],
                "scene_match": scene_match if level == 2 else False,
                "unique_scene_key": unique_scene_key if level == 2 else None}

    def conflict(reason):
        reasons.append(reason)
        return result(0)

    if memory.get("status", "current") != "current":
        return conflict("inactive_revision")

    attrs = _evidenced_attributes(memory)
    record_evidence = _record_evidence(memory)
    topics = _terms(memory.get("topics")) & _terms(spec.get("topics"))
    if topics:
        reasons.append("topic")
        strength += len(topics)

    # Only the caller that verified the deep-session binding and row ID can set
    # this argument. The same string inside a spec or a search hit has no effect.
    concrete = ("asked_key", "asked_subject", "entities", "time_window", "time_unresolved",
                "scene_cues", "must", "must_not")
    if (verified_event_target is True and memory.get("kind") == "event" and record_evidence
            and _term(memory.get("body")) and not any(spec.get(k) for k in concrete)
            and (not spec.get("topics") or topics)):
        reasons.append("matched_bound_event")
        strength += 1
        field_keys.append("body")
        return result(2)

    requested = _terms(spec.get("entities"))
    groups = _entity_groups(memory)
    names = set().union(*groups)
    found = requested & names
    same_objects = set().union(*(group for group in groups if group & found))
    if requested and names and not found:
        return conflict("different_entity")
    if found:
        reasons.append("entity")
        strength += len(found)
    if requested - found:
        missing.append("entity_unknown")

    cues = _terms(spec.get("scene_cues"))
    cue_hits, cue_scopes = set(), []
    for cue in sorted(cues):
        negative = any(a["polarity"] == "denied" and _term(a["value"]) == cue for a in attrs)
        affirmations = [a for a in attrs if a["polarity"] == "affirmed" and _contains_cue(a["value"], cue)]
        positive = bool(affirmations)
        if affirmations:
            cue_scopes.append({a["subject"] for a in affirmations})
        if negative and not positive:
            return conflict("scene_denied")
        if positive and negative:
            missing.append("scene_ambiguous")
        if positive or (record_evidence and (_contains_cue(memory.get("body"), cue)
                                             or cue in _terms(memory.get("scene_cues")))):
            cue_hits.add(cue)
    if cue_hits:
        reasons.append("scene_evidence")
        strength += len(cue_hits)
    if cues - cue_hits:
        missing.append("scene_unknown")

    window = spec.get("time_window")
    date_value = memory.get("event_date")
    date_ok = record_evidence or any(a["key"] == "event_date" and a["polarity"] == "affirmed"
                                     and a["value"] == date_value for a in attrs)
    date_hit = False
    if window:
        date_state = _date_match(date_value, window) if date_ok else "unknown"
        if date_state == "conflict":
            return conflict("outside_time_window")
        if date_state == "match":
            reasons.append("in_time_window")
            strength += 1
            date_hit = True
        else:
            missing.append("date_unknown")

    condition_hits, condition_subjects = [], set()
    for slot, expected in (("must", "affirmed"), ("must_not", "denied")):
        for cond in spec.get(slot) or []:
            state = _constraint(cond, attrs, expected)
            if state == "conflict":
                return conflict(slot + "_violated")
            if state == "match":
                reasons.append(slot + "_evidenced")
                strength += 1
                condition_hits.append(cond["key"])
                condition_subjects.add(cond["subject"])
            else:
                missing.append(slot + "_unknown")

    entity_subjects = {a["subject"] for a in attrs if _term(a["subject"]) in same_objects
                       or (a["polarity"] == "affirmed" and _term(a["value"]) in same_objects)}
    # An asked field on meal A cannot inherit the taste evidence of meal B.
    scopes = [scope for scope in (entity_subjects, condition_subjects, *cue_scopes) if scope]
    if spec.get("asked_subject"):
        scopes.append({spec["asked_subject"]})
    scoped_attrs = attrs
    if scopes:
        subjects = set.intersection(*scopes)
        scoped_attrs = [a for a in attrs if a["subject"] in subjects]
        if not subjects:
            missing.append("no_common_subject")
    # Exclude self-contradictory facts even from partial/secondary projections.
    polarities = {}
    for a in scoped_attrs:
        polarities.setdefault((a["subject"], a["key"], str(a["value"])), set()).add(a["polarity"])
    public_attrs = [a for a in scoped_attrs if len(polarities[a["subject"], a["key"], str(a["value"])]) == 1]
    asked = spec.get("asked_key")
    answered = False
    if asked == "event_date" and date_value and date_ok:
        answered = True
    elif asked:
        values = [a for a in scoped_attrs if a["key"] == asked]
        # A negative value cannot answer an open name question. Inconsistent versions
        # cannot establish a unique positive answer either.
        affirmed = {(a["subject"], str(a["value"])) for a in values if a["polarity"] == "affirmed"}
        denied = {(a["subject"], str(a["value"])) for a in values if a["polarity"] == "denied"}
        answered = len(affirmed) == 1 and not (affirmed & denied)
    if asked and answered:
        reasons.append("asked_field_evidenced")
        field_keys.append(asked)
        strength += 1
        public_attrs = [a for a in public_attrs if a["key"] != asked or a["polarity"] == "affirmed"]
    elif asked:
        missing.append("asked_field_unknown")

    if spec.get("time_unresolved") or (spec.get("reference_unresolved") and not verified_event_target):
        missing.append("unresolved_query")

    if _terms(sources) & {"vector", "fts", "text", "body", "fulltext"}:
        reasons.append("approximate_hit")
    # An index can still identify a related field on a legacy row without a
    # source citation. It contributes a clue, never an affirmative/negative fact.
    clue_keys = {asked} if asked else set()
    for slot in ("must", "must_not"):
        clue_keys.update(c.get("key") for c in spec.get(slot) or [] if isinstance(c, dict))
    if not reasons and clue_keys and any(isinstance(a, dict) and a.get("key") in clue_keys
                                         for a in memory.get("attributes") or []):
        reasons.append("partial_attribute_match")
    if not reasons:
        return conflict("no_matching_evidence")

    # A field like "name" may occur in unrelated topics. The field alone cannot
    # answer a query whose known topic disagrees with that memory.
    if spec.get("topics") and memory.get("topics") and not (topics or found or cue_hits):
        return conflict("different_topic")

    usable_record = record_evidence and bool(memory.get("body"))
    independent = {cue for cue in cue_hits if all(cue not in name and name not in cue
                                                   for name in same_objects | requested)}
    event = memory.get("kind") == "event" and (usable_record or bool(attrs))
    scene_match = bool(event and found and independent)
    if event and spec.get("shared_event_reference") and (found or independent):
        unique_scene_key = "|".join(sorted(requested)) + "::" + "|".join(sorted(cues))

    # A preference/action with evidence is usable for an open decision. An arbitrary
    # fact cannot be upgraded merely because it shares a broad topic.
    actionable_keys = {"preference", "taste_preference", "dietary_preference",
                       "action", "rule_action", "agreement_action"}
    decision_fields = [a["key"] for a in public_attrs if topics and a["key"] in actionable_keys]
    open_query = spec.get("intent") == "open"
    direct = (answered or condition_hits or scene_match or unique_scene_key
              or (date_hit and spec.get("intent") == "period")
              or (found and (usable_record or attrs) and not asked)
              or (open_query and decision_fields))
    if not asked:
        field_keys.extend(condition_hits or decision_fields)
    if date_hit:
        field_keys.append("event_date")
    if not field_keys:
        field_keys.extend(a["key"] for a in public_attrs if a["key"] != asked)
        if not field_keys and usable_record and not (asked and scoped_attrs) and not scopes:
            field_keys.append("body")
    detail = result(2 if direct and not missing else 1)
    if detail["grade"] == 2 and answered:
        # Carry the evidence identifying *which* event answered the question.
        # A bare venue name omits the link between the taste cue and that venue.
        constraints = [(c["subject"], c["key"], c["value"], polarity)
                       for slot, polarity in (("must", "affirmed"), ("must_not", "denied"))
                       for c in spec.get(slot) or []]
        context = [a for a in public_attrs if a["key"] != asked and
                   ((a["polarity"] == "affirmed" and any(_contains_cue(a["value"], cue) for cue in cue_hits))
                    or (a["subject"], a["key"], a["value"], a["polarity"]) in constraints)]
        detail["context_attributes"] = context
        detail["context_cues"] = sorted(cue for cue in cue_hits if not any(
            a["polarity"] == "affirmed" and _contains_cue(a["value"], cue) for a in public_attrs
            if a["key"] == asked or a in context))
    return detail
