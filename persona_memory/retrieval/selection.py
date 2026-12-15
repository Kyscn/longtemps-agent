"""Request-scoped selection. Authorization, persistence and scoring are upstream."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import groupby
import math
from hashlib import sha256

from . import vector
from .answer_value import (STOP, compares_periods, current_query, evolving, hot_text, identifier_context, measurements, mentions, non_answering, object_focus, rate_question,
                           quantitative_words, section_focus, timeline_date, unmatched, warning_line)
from .material import EMPTY_FACT, compact_line, delivery_packet, foreground_header, group_heading, item_project, shared_project
from .material import deterministic_count, literal_parts, literal_window, render, serialize_public_item, source_speaker
from .query import prefetchable
from .relevance import applicable_rule, grade
from persona_memory.provenance import public_project, source_scope


TIERS = ("P0", "P1", "P2")
IDENTITY = ("role_id", "session_id", "turn_id")


def _int(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def _instant(value):
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if dt.utcoffset() is None:
        raise ValueError("at must include a timezone")
    return dt


def _effective(memory, now):
    from persona_memory.consolidation.graylist import available
    if memory.get("status") != "current" or "graylist" in memory and not available(memory, now):
        return False
    if memory.get("first_user_evidence_at"):
        first = _instant(memory["first_user_evidence_at"])
        if now < first:
            return False
        now = now.astimezone(first.tzinfo)
    for name in ("valid_from", "valid_to", "expires_at"):
        bound = memory.get(name)
        if bound:
            if len(str(bound)) == 10:
                day = date.fromisoformat(bound)
                if ((name != "valid_from" and now.date() > day)
                        or (name == "valid_from" and now.date() < day)):
                    return False
            elif (name != "valid_from" and now >= _instant(bound)
                  or name == "valid_from" and now < _instant(bound)):
                return False
    return True


def _recent(memory, now):
    when = memory.get("event_date")
    if memory.get("kind") != "event" or not when:
        return False
    try:
        if len(str(when)) == 10:
            return 0 <= (now.date() - date.fromisoformat(when)).days <= 30
        age = now - _instant(when)
    except (TypeError, ValueError):
        return False
    return timedelta(0) <= age <= timedelta(days=30)


def _rows(candidates, standing, options, spec, now):
    all_rows = [(row, True) for row in (*candidates, *standing)]
    all_rows.extend((row, False) for row in options.get("vector_pool", ()))
    role = options.get("role_id")
    if role is None and len({r.get("memory", r).get("role_id") for r, _ in all_rows}) > 1:
        raise ValueError("a selection must be scoped to a single role")
    latest = {}
    for row, _ in all_rows:
        m = row.get("memory", row)
        if role is None or m.get("role_id") == role:
            key, revision = m["memory_id"], m["revision"]
            latest[key] = max(latest.get(key, -1), revision)
    allowed = set(options.get("allowed_tiers", TIERS))
    archive_ids = set(options.get("archive_ids", ()))
    archives = options.get("mode") == "deep" and options.get("scope") == "archive_scoped"
    rows, lexical, sources = {}, set(), defaultdict(set)
    for row, base in all_rows:
        m = row.get("memory", row)
        key = m["memory_id"]
        if (role is not None and m.get("role_id") != role) or m["revision"] != latest.get(key):
            continue
        storage = m.get("storage")
        if storage != "active" and not (storage == "archived" and archives and key in archive_ids):
            continue
        if not _effective(m, now):
            continue
        if spec.get("requires_user_witness") and source_speaker(m) != "user":
            continue
        score = row.get("score") or {}
        if score.get("current") is False:
            continue
        tier, raw = score.get("tier"), score.get("raw")
        if (tier not in TIERS or isinstance(raw, bool) or not isinstance(raw, (int, float))
                or not math.isfinite(raw) or not 0 <= raw <= 100):
            raise ValueError("each current candidate requires a T01 score")
        if tier not in allowed:
            continue
        if "memory" not in row:
            m = {k: v for k, v in m.items() if k not in ("score", "matched_fields", "sources")}
        if key in rows and (rows[key]["memory"] != m or rows[key]["score"]["raw"] != raw
                            or rows[key]["score"]["tier"] != tier):
            raise ValueError("conflicting current snapshots for one memory revision")
        resolved = row.get("fact_query") or rows.get(key, {}).get("fact_query")
        rows[key] = {"memory": m, "score": score, "fact_query": resolved}
        if base:
            lexical.add(key)
            sources[key].update(row.get("sources") or ())
            sources[key].update(row.get("matched_fields") or ())
    # The vector encoder may only see rows that could be used in this mode.
    metrics = None
    hits = {}
    if options.get("vector_enabled") is True or "vector_pool" in options:
        restrict_p2 = (options.get("mode") != "deep" and spec.get("intent") == "open"
                       and options.get("proactive_p2") is not True)
        vector_pool = [row for row in rows.values() if not restrict_p2 or row["score"]["tier"] != "P2"
                       or applicable_rule(spec, row["memory"])]
        hits, metrics = vector.search(spec, vector_pool, enabled=options.get("vector_enabled") is True,
                                      provider=options.get("vector_provider"),
                                      limit=options.get("vector_limit", 12))
    for key, _ in hits:
        sources[key].add("vector")
    use = lexical | {key for key, _ in hits}
    return [(rows[k], sorted(sources[k]), hits.get((k, rows[k]["memory"]["revision"])))
            for k in sorted(use)], metrics


@dataclass
class Choice:
    memory: dict
    score: dict
    reason: dict
    log: dict
    rule: bool
    bucket: str
    key: tuple
    query: dict
    rel_tier: int
    item: dict | None = None
    fields: list = field(default_factory=list)
    cost: int = 0
    proactive_p2: bool = False


def _assistant(memory):
    return bool(memory.get("assistant_record") or memory.get("source_speaker") == "assistant"
                or source_speaker(memory) == "assistant")


def _lane(memory):
    return "user" if source_speaker(memory) == "user" and not _assistant(memory) else "other"


def _rank(row, sources, similarity, spec, now, weighted, verified_target, options):
    m, score = row["memory"], row["score"]
    spec = row["fact_query"] or spec
    result = grade(spec, m, sources, verified_event_target=verified_target)
    exact = result["grade"] == 2 and any(spec.get(k) for k in (
        "asked_key", "time_window", "must", "must_not", "scene_cues", "entities"))
    exact |= bool({"verified_quoted_utterance", "verified_user_statement"}.intersection(result["reasons"]))
    hybrid = options.get("hybrid_hits")
    fused = (hybrid or {}).get(m["memory_id"])
    if hybrid is not None and not applicable_rule(spec,m):
        if (not fused or not m.get("evidence_refs") or spec.get("time_window") and
                "in_time_window" not in result["reasons"] and "witnessed_agenda_utterance" not in sources
                or "outside_time_window" in result["reasons"] or any(x.endswith("_violated") for x in result["reasons"])):
            result = {**result,"grade":0,"field_keys":[]}
        elif not spec.get("asked_key") and not spec.get("must") and not spec.get("must_not"):
            reason = "witnessed_agenda_utterance" if "witnessed_agenda_utterance" in sources else "hybrid_recall"
            result = {**result,"grade":2,"field_keys":["body"],"reasons":[*result["reasons"],reason]}
    if m.get("attachment"):
        from .media import topic_match
        if (not fused or not topic_match(spec.get("query_text",""),m) or
                m.get("chunk_ids") and not any(w in spec.get("query_text","") for w in ("目录","概览","总览"))):
            result={**result,"grade":0,"field_keys":[]}
    rule = applicable_rule(spec, m)
    preferred = m.get("kind") == "preference" or (m.get("kind") == "agreement" and
                                                  m.get("agreement_mode") == "ordinary")
    bucket = "other"
    if rule:
        bucket = "rule"
    elif preferred:
        bucket = "preference_agreement"
    elif _recent(m, now):
        bucket = "recent_event"
    confirmed = m.get("last_reconfirmed_at") or m.get("first_user_evidence_at")
    stamp = _instant(confirmed).timestamp() if confirmed else float("-inf")
    scope, priority = source_scope(m, options)
    key = (-result["grade"], -priority if weighted else 0, -score["raw"] if weighted else 0, -int(bool(m.get("pinned"))) if weighted else 0,
           -result["match_strength"], -stamp if weighted else 0, m["memory_id"])
    rel_tier = result["grade"]
    if hybrid is not None:
        signal = fused or {}
        if not result["grade"]:
            rel_tier = 0
        elif rule or exact or signal.get("matched_working_plan") or signal.get("matched_recent_advice") or signal.get("matched_original_question"):
            rel_tier = 3
        elif signal.get("lex_hit") and signal.get("sem_hit") and (
                signal.get("provider") == "ollama" or signal.get("strong_lex_hit")):
            rel_tier = 2
        else:
            rel_tier = 1
        direct = signal.get("direct_rrf", signal.get("rrf", 0))
        key = (-rel_tier, -direct, *key)
    low_value = bool(spec.get("natural_recall") and not rule and non_answering(m,spec.get("query_text","")))
    if hybrid is not None:
        key = (-rel_tier, int(low_value), *key[1:])
    log = {"memory_id": m["memory_id"], "revision": m["revision"], "tier": score["tier"],
           "raw": score["raw"], "grade": result["grade"], "relevance_tier": rel_tier, "reasons": result["reasons"],
           "source_scope":scope, "source_priority":priority,
           "match_strength": result["match_strength"], "sources": sources, "bucket": bucket,
           "pinned": bool(m.get("pinned")), "confirmation_at": confirmed,
           "selected": False, "decision": "pending", "non_answering": low_value}
    if similarity is not None:
        log["vector_similarity"] = similarity
    if fused:
        log.update(fused)
    if m.get("graylist", {}).get("state") == "yellow":
        log.update(graylist_state="yellow", graylist_reason=m["graylist"]["reason"])
    return Choice(m, score, result, log, rule, bucket, key, spec, rel_tier)


def _cost(choice, counter, mode, deep_serializer, encoder=serialize_public_item):
    size = _int(counter(encoder(choice.item)), "token_count")
    if mode != "deep" or choice.memory["storage"] != "archived":
        return size
    if deep_serializer is not None:
        text = deep_serializer(choice.memory, dict(choice.item))
        if not isinstance(text, str):
            raise ValueError("deep_serializer must return the actual material text")
        return _int(counter(text), "deep_token_count")
    body = {"text": choice.memory.get("body") or "", "speaker": choice.item["speaker"]}
    return max(size, _int(counter(serialize_public_item(body)), "deep_token_count"))


def _remaining(budget, unit, ceiling):
    maximum = min(ceiling, _int(budget.get("max_" + unit, ceiling), unit))
    return max(0, maximum - _int(budget.get("used_" + unit, 0), unit))


def _protected(memory, now):
    from persona_memory.policy.api import high_risk
    if high_risk(memory):
        return "safety"
    if memory.get("owner_role") not in ("third_party", "uncertain") and source_speaker(memory) == "user":
        if memory.get("kind") == "agreement" and memory.get("agreement_mode") == "ordinary":
            return "commitment"
        if memory.get("entry_role") == "plan" and memory.get("plan_state") == "active":
            when = memory.get("event_time") or memory.get("event_date")
            if not when or (when >= now.date().isoformat() if len(when) == 10 else _instant(when) >= now):
                return "plan"
    if any(a.get("action") == "correct" and a.get("at") and timedelta(0) <= now-_instant(a["at"]) <= timedelta(days=30)
           for a in memory.get("action_history", ())):
        return "correction"


def _quota_reason(c, groups, used_p2, preferences, open_question):
    if c.memory.get("group_id") in groups:
        return "family_already_selected"
    if c.proactive_p2 and used_p2:
        return "proactive_p2_limit"
    if open_question and c.bucket == "preference_agreement" and preferences >= 2:
        return "preference_agreement_limit"
    return None


def _source_coverage(choice):
    """Only query words literally supported by the body count as complementary."""
    if _lane(choice.memory) != "user":
        return {}
    from .lexical import terms
    row = choice.memory
    source = row.get("source")
    refs = set(row.get("evidence_refs", ()))
    if isinstance(source, dict):
        refs.update(filter(None, (source.get("ref"), source.get("user_event_ref"))))
    words = set(choice.query.get("keywords") or terms(choice.query.get("query_text", "")))
    words.difference_update({"a", "an", "the", "is", "are", "do", "i", "my", "me", "you", "of", "to", "in", "on", "what", "where", "how", "did"})
    return {"refs": sorted(refs), "raw": bool(row.get("user_record")),
            "hits": sorted(words.intersection(terms(row.get("body", ""))))}


def _redundant(a, b):
    if not a or not b or a["raw"] == b["raw"] or set(a["refs"]).isdisjoint(b["refs"]):
        return False
    raw, formal = (a, b) if a["raw"] else (b, a)
    return not set(raw["hits"]).difference(formal["hits"])


def _rank_passages(choices, counter, encoder):
    """Prefer explicit answer sections within a witnessed utterance or dated turn."""
    from .lexical import terms
    if not choices: return
    question = choices[0].query.get("query_text","")
    focus = object_focus(question)
    frequency = rate_question(question)
    groups = defaultdict(list)
    for c in choices:
        source = c.memory.get("source") or {}
        if not isinstance(source,dict): continue
        speaker = source_speaker(c.memory)
        if source.get("ref"):
            groups["utterance",speaker,source["ref"]].append(c)
        day=(c.item or {}).get("spoken_date") or timeline_date(c.memory)
        if frequency and speaker=="user" and day and source.get("session_id"):
            groups["frequency",speaker,source["session_id"],day].append(c)
        if focus and all(source.get(k) for k in ("session_id","turn_id","at")):
            groups["turn",speaker,source["session_id"],source["turn_id"],source["at"]].append(c)
    for group, members in groups.items():
        if len(members)<2: continue
        leader=min(members,key=lambda c:c.key)
        body=leader.memory.get("body","")
        if leader.rel_tier<2 and group[0]!="frequency": continue
        shared=set(terms(body)).intersection(terms(question))-STOP
        def matches(c):
            text=c.memory.get("body","")
            if group[0]=="utterance": return section_focus(question,text)
            if group[0]=="frequency":
                topic,values=measurements(question,text)
                return bool(values and topic.intersection(shared))
            return focus in text and bool(shared.intersection(terms(text)))
        if matches(leader): continue
        passages=[c for c in members if c.rel_tier and not c.log.get("non_answering") and matches(c)]
        if not passages: continue
        passage=min(passages,key=lambda c:c.key)
        leader.rel_tier,passage.rel_tier=passage.rel_tier,leader.rel_tier
        old_key=passage.key
        if group[0]=="frequency" and passage.cost>leader.cost:
            # A richer passage inherits the original slot's byte allowance.
            # Keep its explicit interval, so a second date can still fit.
            source=_elastic_source(passage,None)
            subject,rates=measurements(question,passage.memory.get("body",""))
            if source and rates:
                words={w for rate in rates for w in terms(rate)}|subject
                fitted=literal_window(passage.item,source,words,leader.cost,counter,encoder=encoder)
                if fitted is None or not measurements(question,literal_parts(fitted)[1])[1]:
                    fitted=literal_window(passage.item,source,{w for rate in rates for w in terms(rate)},leader.cost,counter)
                if fitted and measurements(question,literal_parts(fitted)[1])[1]:
                    passage.item=fitted
                    passage.cost=counter(encoder(fitted))
                    passage.fields=["body_window",*(["event_date"] if fitted.get("date") else [])]
                    passage.log.update(item_tokens=passage.cost,projected_fields=passage.fields,literal_window=True)
        passage.key=(*leader.key[:2],leader.key[2]-1e-9,*passage.key[3:])
        leader.key=old_key
        leader.log["passage_rrf"],passage.log["passage_rrf"]=passage.log.get("rrf",0),leader.log.get("rrf",0)
        passage.log["source_section_of"]=leader.memory["memory_id"]


def _plan_natural(choices, vectors, now, previous, floor, counts, slots,
                  groups, used_p2, preferences, open_question, prior_coverage=(), counter=deterministic_count, encoder=serialize_public_item,
                  prefetch_slots=0):
    from os.path import commonprefix
    from .lexical import terms
    # Only demote an entire evidence tier when a grounded alternative supports
    # the subject. Otherwise retain the strong source as a soft fallback.
    prompts=[c for c in choices if c.rel_tier==2 and c.log.get("non_answering")]
    if prompts:
        best=max(c.log.get("vector_similarity") or 0 for c in prompts)
        alternatives=[c for c in choices if c.rel_tier and not c.log.get("non_answering")
                      and c.log.get("sem_hit") and (c.log.get("vector_similarity") or 0)>=best+.02]
        for c in prompts:
            topical=set(terms(c.query.get("query_text",""))).intersection(terms(c.memory.get("body","")))-STOP
            if any(len(topical.intersection(terms(a.memory.get("body",""))))>=2 for a in alternatives):
                c.rel_tier=1
                c.key=(-1,*c.key[1:])
    _rank_passages(choices,counter,encoder)
    selected = list(previous)
    tokens = {}
    def similarity(a, b):
        if evolving(a,b):
            return 0.
        ka, kb = a.memory["memory_id"], b.memory["memory_id"]
        left = a.memory.get("canonical_text") or a.memory.get("body", "")
        right = b.memory.get("canonical_text") or b.memory.get("body", "")
        prefix = commonprefix((left,right))
        if len(prefix) >= 8 and 2*len(prefix) >= min(len(left),len(right)):
            # Embeddings also encode the shared context. Distinct, independently
            # worded details after a long common lead should keep their evidence rank.
            first, second = set(terms(left[len(prefix):])), set(terms(right[len(prefix):]))
            if len(first) >= 2 and len(second) >= 2 and first.isdisjoint(second):
                return 0.
        if ka in vectors and kb in vectors:
            cosine = min(1., sum(x*y for x,y in zip(vectors[ka], vectors[kb])))
            # A shared subject is expected in a recall result. Penalize redundancy
            # only in the near-duplicate band of the document similarity measure.
            return max(0., (cosine-.90)/.10)
        for k, card in ((ka,a), (kb,b)):
            if k not in tokens:
                tokens[k] = set(terms(card.memory.get("canonical_text") or card.memory.get("body", "")))
        overlap = len(tokens[ka] & tokens[kb]) / max(1, len(tokens[ka] | tokens[kb]))
        return max(0., (overlap-.65)/.35)
    coverage = list(prior_coverage)
    if any(c.memory.get("user_record") for c in choices) or any(x.get("raw") for x in coverage):
        coverage.extend(_source_coverage(c) for c in previous)
        pending = []
        for c in sorted(choices, key=lambda item: item.key):
            entry = _source_coverage(c)
            if any(_redundant(entry, other) for other in coverage):
                c.log["decision"] = "same_user_event"
                continue
            pending.append(c)
            if entry:
                coverage.append(entry)
    else:
        pending = list(choices)
    planned = []
    groups = set(groups)
    peak = max((c.log.get("rrf", 0) for c in pending), default=0) or 1
    # A numerical assertion can answer a quantity question better than another
    # request on the topic among comparable single-channel user hits.
    weak_users=[c for c in pending if c.rel_tier==1 and _lane(c.memory)=="user" and not c.log.get("non_answering")]
    weak_peak=max((c.log.get("rrf",0) for c in weak_users), default=0)
    for c in weak_users:
        if c.log.get("rrf",0)>=.8*weak_peak and quantitative_words(c.query.get("query_text",""),c.memory.get("body","")):
            c.key=(c.key[0],c.key[1],-weak_peak-.000001,*c.key[3:])
            c.log["quantity_evidence"]=True
    metrics = {}
    def measurement(c):
        mid=c.memory["memory_id"]
        if mid not in metrics:
            metrics[mid]=measurements(c.query.get("query_text",""),c.memory.get("body",""))
        return metrics[mid]
    def witnessed_turn(c):
        source=c.memory.get("source") or {}
        if not isinstance(source,dict) or not (source.get("user_event_ref") or source.get("assistant_event_ref")): return None
        if source.get("session_id") and source.get("turn_id"):
            return source["session_id"],source["turn_id"]
        return None
    user_peak = max((c.log.get("rrf",0) for c in (*selected,*pending) if _lane(c.memory)=="user"), default=0)
    for c in pending:
        c.log["lane_floor_eligible"] = (not c.log.get("non_answering") and
                (_lane(c.memory)=="user" or c.log.get("rrf",0) >= .72*user_peak))
    if pending and current_query(pending[0].query.get("query_text","")):
        leader = min(pending,key=lambda c:c.key)
        words = set(terms(leader.query.get("query_text",""))) - STOP - {"now","currently","current","latest","updated","previously","still","现在","目前","最新","以前","之前","如今"}
        def topic(c):
            return words.intersection(terms(c.memory.get("body","")))
        lead_topic = topic(leader)
        related = [c for c in pending if c.rel_tier==leader.rel_tier and c.rel_tier>=2
                   and c.log.get("rrf",0)>=.72*peak and not c.log.get("non_answering")
                   and lead_topic.intersection(topic(c)) and timeline_date(c.memory)]
        if len({timeline_date(c.memory) for c in related})>1:
            newest = max(timeline_date(c.memory) for c in related)
            for c in related:
                if timeline_date(c.memory)==newest:
                    c.log["update_bonus"]=.06
                    c.key=(c.key[0],c.key[1],c.key[2]-.06*peak,*c.key[3:])
    reserved = {kind for c in selected if (kind := _protected(c.memory, now))}
    while pending and len(planned) < slots:
        eligible = []
        for c in pending:
            reason = _quota_reason(c, groups, used_p2, preferences, open_question)
            if reason:
                c.log["decision"] = reason
            else:
                eligible.append(c)
        if not eligible:
            break
        owed = [c for c in eligible if c.rel_tier >= 2 and c.log['lane_floor_eligible'] and counts[_lane(c.memory)] < floor[_lane(c.memory)]]
        complement=None
        # A same-turn restatement supplies no independent measurement. When
        # the user asks about a quantity, preserve the first witness and spend
        # the next slot on a different, literally supported value of that quantity.
        if len(selected)==1 and _lane(selected[0].memory)=="user" and (owed or compares_periods(selected[0].query.get("query_text",""))):
            first=selected[0]
            witness=witnessed_turn(first)
            words,values=measurement(first)
            echo_only=owed and all(_lane(c.memory)=="other" and witnessed_turn(c)==witness for c in owed)
            compare_dates=not owed and compares_periods(first.query.get("query_text",""))
            if witness and values and (echo_only or compare_dates):
                alternatives=[]
                for c in eligible:
                    if _lane(c.memory)!="user" or c.log.get("non_answering") or not witnessed_turn(c) or witnessed_turn(c)==witness:continue
                    if c.log.get("rrf",0)<.8*weak_peak:continue
                    topic,other=measurement(c)
                    if compare_dates and timeline_date(c.memory)==timeline_date(first.memory):continue
                    if words.intersection(topic) and other and other.isdisjoint(values):
                        alternatives.append(c)
                if alternatives:
                    complement=min(alternatives,key=lambda c:c.key)
                    complement.log["independent_measurement"]=True
                    for echo in owed:echo.log["lane_floor_eligible"]=False
        if complement or owed or not selected:
            chosen = complement or min(owed or eligible, key=lambda c: c.key)
        else:
            def priority(c):
                kind = _protected(c.memory, now)
                reserve = bool(kind and kind not in reserved and len(reserved) < 2)
                relevance = c.log.get("passage_rrf", c.log.get("rrf", 0))/peak
                redundancy = max(similarity(c, prior) for prior in selected)
                return (-int(reserve), -c.rel_tier, int(c.log.get('non_answering',False)), -(.8*(relevance+c.log.get('update_bonus',0)) - .2*redundancy + .15*bool(c.log.get("quantity_evidence"))), c.key)
            chosen = min(eligible, key=priority)
        from .adjacency import allocate_session, session_slot_key
        if not complement:
            order_by = (lambda card: card.key) if owed or not selected else priority
            chosen = allocate_session(chosen, eligible, selected, peak, order_by)
        mate = chosen.log.get("adjacent_answer_id")
        if mate:
            partner = next((c for c in eligible if c.memory["memory_id"] == mate), None)
            if partner:
                chosen = partner
            elif any(c.memory["memory_id"] == mate for c in selected) and chosen.log.get("non_answering"):
                other = [c for c in eligible if c is not chosen and not c.log.get("non_answering")
                         and c.rel_tier >= chosen.rel_tier and session_slot_key(c.memory) == session_slot_key(chosen.memory)]
                if other:
                    chosen = min(other, key=lambda c: c.key)
        if len(planned)<prefetch_slots and chosen.log.get("non_answering") and chosen.memory.get("user_record"):
            from .answer_value import pure_question
            if pure_question(chosen.memory["body"]):
                statements=[card for card in eligible if not card.log.get("non_answering")]
                if statements:
                    chosen=min(statements,key=lambda card:card.key)
        planned.append(chosen)
        selected.append(chosen)
        eligible.remove(chosen)
        pending = eligible
        if chosen.log["lane_floor_eligible"]:
            counts[_lane(chosen.memory)] += 1
        group = chosen.memory.get("group_id")
        if group:
            groups.add(group)
        used_p2 |= chosen.proactive_p2
        preferences += int(chosen.bucket == "preference_agreement")
        kind = _protected(chosen.memory, now)
        if kind and kind not in reserved and len(reserved) < 2:
            reserved.add(kind)
            chosen.log["protected_slot"] = kind
    return planned


def _elastic_source(c, deep_serializer):
    if (deep_serializer is not None or c.rule or c.memory.get("attachment")
            or any(c.query.get(k) for k in ("asked_key", "quoted_utterance", "user_statement"))
            or not {"body","body_window"}.intersection(c.fields)):
        return None
    original = c.memory.get("body") or ""
    body = literal_parts(c.item)[1]
    return original if body and body in original else None


MIN_WINDOW_BODY_BYTES = 120
def _fit_batch(batch, budget, counter, deep_serializer, dense=False, encoder=serialize_public_item):
    """Lock short or indivisible items first. Only publish changes after the whole batch fits."""
    from .lexical import terms
    if sum(c.cost for c in batch) <= budget:
        return True
    bounds = []
    seeds = {}
    for c in batch:
        source = _elastic_source(c, deep_serializer)
        words = set(terms(c.query.get("query_text", ""))) if source else set()
        minimum = c.cost
        if source:
            body = literal_parts(c.item)[1]
            floor = min(MIN_WINDOW_BODY_BYTES, len(body.encode())) if dense else 0
            tiny = (c.item if floor == len(body.encode()) else
                    literal_window(c.item, source, words, budget, counter, minimum_only=True, min_body_bytes=floor, encoder=encoder))
            seeds[id(c)] = (tiny, floor)
            if tiny is None:
                return False
            minimum = counter(encoder(tiny))
        bounds.append((minimum, source, words))

    if sum(low for low, _, _ in bounds) > budget:
        return False

    # A short card keeps its full size. An indivisible word or metadata-heavy
    # card can require more than an equal share, even before adding context.
    def allocation(c, low, level):
        return min(c.cost, max(low, level))

    lo, hi = 0, budget
    while lo < hi:
        level = (lo + hi + 1) // 2
        if sum(allocation(c, low, level) for c, (low, _, _) in zip(batch, bounds)) <= budget:
            lo = level
        else:
            hi = level - 1
    quotas = [allocation(c, low, lo) for c, (low, _, _) in zip(batch, bounds)]
    spare = budget - sum(quotas)
    fitted = []
    for c, (_, source, words), quota in zip(batch, bounds, quotas):
        target = min(c.cost, quota + spare)
        item = c.item if target == c.cost else literal_window(c.item, source, words, target, counter, encoder=encoder)
        seed, floor = seeds.get(id(c), (None, 0))
        if floor and (item is None or len(literal_parts(item)[1].encode()) < floor):
            item = seed
        if item is None:
            return False
        cost = _int(counter(encoder(item)), "window_cost")
        fitted.append((item, cost))
        spare += quota-cost

    # Later windows may stop at a sentence/word boundary and return unused bytes.
    for index, (c, (_, source, words)) in enumerate(zip(batch, bounds)):
        item, cost = fitted[index]
        if spare and cost < c.cost:
            limit = min(c.cost, cost + spare)
            wider = c.item if limit == c.cost else literal_window(c.item, source, words, limit, counter, encoder=encoder)
            if wider is not None and len(literal_parts(wider)[1].encode()) >= seeds.get(id(c), (None, 0))[1]:
                new_cost = _int(counter(encoder(wider)), "window_cost")
                if cost < new_cost <= limit:
                    item, cost, spare = wider, new_cost, spare - (new_cost-cost)
        if item is not c.item:
            c.log.update(raw_item_bytes=c.cost, item_tokens=cost, literal_window=True)
            c.item, c.cost = item, cost
            # Do not mark structured fields from the unrendered part as seen.
            c.fields = ["body_window"] + (["event_date"] if item.get("date") else [])
            c.log["projected_fields"] = c.fields
    return True


def select(spec, candidates, standing, seen, budget, options):
    """Select from this role's authorized snapshot. Nothing is mutated in place."""
    mode = options.get("mode", "main")
    phase = options.get("phase", "tool")
    scope = options.get("scope", "active")
    if mode not in ("main", "egg", "deep") or phase not in ("prefetch", "tool") or scope not in ("active", "archive_scoped"):
        raise ValueError("invalid retrieval mode, phase or scope")
    if spec.get("intent") not in ("open", "exact", "period", "standing_rule"):
        raise ValueError("invalid query intent")
    now = _instant(options["at"])
    identity = {k: options[k] for k in IDENTITY if options.get(k) is not None}
    # T00 binds covered profile fields before calling, and keeps per-turn history.
    prior = [r for r in seen if all(r.get(k) == identity.get(k) for k in IDENTITY)]
    covered = defaultdict(set)
    for r in prior:
        covered[r["memory_id"], r["revision"]].update(r["fields"])
    max_items, max_tokens = (6, 900) if mode == "deep" else (4, 600)
    items_left = _remaining(budget, "items", max_items)
    tokens_left = _remaining(budget, "tokens", max_tokens)
    if phase == "prefetch":
        previous = sum(r.get("phase") == "prefetch" for r in prior)
        items_left = min(items_left, max(0, 2 - previous))

    counter = options.get("token_counter", deterministic_count)
    compact = mode=="main" and counter is deterministic_count and options.get("deep_serializer") is None
    prior_stage = options.get("prepared_delivery")
    context = options.get("delivery_context",{"hot_memory":{}})
    available = tokens_left
    def ordinary_encoding(item):
        if item["text"].startswith(("〔附件来源：","〔长文本摘录：")):
            return serialize_public_item(item)
        return "\n"+compact_line(item,item_project(item))
    encoder = ordinary_encoding if compact else serialize_public_item

    def header_for(items, warning):
        if phase!="tool" or prior_stage is None:
            return foreground_header(items,context), warning
        prev=prior_stage.get("public_items",[])
        project=shared_project(items)
        different=project!=shared_project(prev)
        needs_warning=warning and warning!=options.get("previous_warning","")
        return (group_heading(project) if different or needs_warning else ""), (warning if needs_warning else "")

    def initial_bytes():
        if phase!="tool" or prior_stage is None or budget.get("used_tokens",0):return 0
        return options.get("prepared_shell_bytes",0)

    def packet_bytes(items,warning=""):
        if not items:return 0
        header,note=header_for(items,warning)
        join=int(phase=="tool" and prior_stage is not None)
        prefix=initial_bytes()+join
        text=delivery_packet(items,header,note,limit=available-prefix)
        return prefix+len(text.encode())

    trace = {"counter": options.get("counter_name", "utf8-bytes-estimate" if counter is deterministic_count else "injected"),
             "phase": phase, "candidates": [], "standing_overflow": [], "pin_review_topics": [],
             "vector": None}
    out = {"public_items": [], "trace": trace, "seen_updates": [], "token_count": 0}
    if phase == "prefetch" and not prefetchable(spec):
        trace["decision"] = "not_recognized_open_question"
        return out

    ranking = options.get("ranking", "weighted")
    if ranking not in ("weighted", "relevance"):
        raise ValueError("invalid ranking mode")
    weighted = ranking == "weighted"
    rows, trace["vector"] = _rows(candidates, standing, options, spec, now)
    if "embedding" in options:
        trace["vector"] = options["embedding"]
    ranked = []
    for row, sources, sim in rows:
        if spec.get("requires_user_witness") and _lane(row["memory"]) != "user":
            continue
        verified_target = (mode == "deep" and row["memory"]["storage"] == "archived"
                           and "authorized_target" in sources)
        ranked.append(_rank(row, sources, sim, spec, now, weighted, verified_target, options))
    if options.get("adjacent_pairs"):
        by_id = {c.memory["memory_id"]: c for c in ranked}
        inputs = {row["memory"]["memory_id"]: (row, sources, sim) for row, sources, sim in rows}
        for mid, seed_id in options["adjacent_pairs"].items():
            seed, partner = by_id.get(seed_id), by_id.get(mid)
            if not seed or not partner or seed.rel_tier < 1 or seed.rule or partner.rule:
                continue
            direct = seed.log.get("direct_rrf", seed.log.get("rrf", 0))
            signal = dict(options["hybrid_hits"].get(mid, {}))
            signal["rrf"] = max(signal.get("rrf", 0), direct)
            signal["direct_rrf"] = max(signal.get("direct_rrf", 0), direct)
            candidate = _rank(*inputs[mid], spec, now, weighted, False, {**options, "hybrid_hits": {mid: signal}})
            if candidate.reason["grade"]:
                candidate.rel_tier = max(candidate.rel_tier, seed.rel_tier)
                candidate.log.update(adjacent_answer_of=seed_id, relevance_tier=candidate.rel_tier, non_answering=False)
                candidate.key = (-candidate.rel_tier, 0, -signal["direct_rrf"]-1e-9, *candidate.key[3:])
                by_id[mid] = candidate
                seed.log["adjacent_answer_id"] = mid
        ranked = list(by_id.values())
    ranked.sort(key=lambda c: c.key)
    # A relevant confirmed card owns the topic in every lane, including protected rule slots.
    # Retain the yellow candidate in diagnostics, and allow it when there is no confirmed match.
    from persona_memory.consolidation.graylist import same_topic
    deferred = set()
    for choice in ranked:
        if choice.log.get("graylist_state") == "yellow" and any(
                other.reason["grade"] and other.log.get("graylist_state") != "yellow"
                and not other.memory.get("user_record") and not other.memory.get("assistant_record")
                and same_topic(choice.memory, other.memory) for other in ranked):
            deferred.add(choice.memory["memory_id"])
    if deferred:
        ranked.sort(key=lambda choice: choice.memory["memory_id"] in deferred)
    trace["candidates"] = [c.log for c in ranked]
    pins = Counter(topic for c in ranked if c.memory.get("pinned") for topic in set(c.memory.get("topics") or []))
    trace["pin_review_topics"] = sorted(topic for topic, count in pins.items() if count >= 5)
    by_scene = Counter(c.reason["unique_scene_key"] for c in ranked if c.reason.get("unique_scene_key"))
    verified_unique = set(options.get("unique_event_ids", ()))
    open_question = spec.get("intent") == "open" and mode != "deep"
    preferences = sum(r.get("bucket") == "preference_agreement" for r in prior)
    has_recent = any(r.get("bucket") == "recent_event" for r in prior)
    used_p2 = any(r.get("proactive_p2") for r in prior)
    usable = []
    for c in ranked:
        m, result = c.memory, c.reason
        mid = m["memory_id"]
        unique = (result.get("unique_scene_key") and by_scene[result["unique_scene_key"]] == 1
                  and (options.get("scene_pool_complete") is True or mid in verified_unique))
        c.proactive_p2 = open_question and not c.rule and c.score["tier"] == "P2"
        if mid in deferred:
            c.log["decision"] = "confirmed_topic_preferred"
        elif not result["grade"]:
            c.log["decision"] = "irrelevant_or_conflict"
        elif (m.get("agreement_mode") == "standing" or spec.get("intent") == "standing_rule") and not c.rule:
            c.log["decision"] = "rule_not_applicable"
        elif c.proactive_p2 and not (options.get("proactive_p2") is True and m["storage"] == "active" and
                result["grade"] == 2 and (result["scene_match"] or unique)):
            c.log["decision"] = "proactive_p2_ineligible"
        else:
            if m.get("attachment"):
                from .media import public_passage, CONTINUE, DELIVERY, size
                text=public_passage(m,spec.get("query_text",""))
                c.item=None
                if not covered[mid,m["revision"]] and size(text)<=DELIVERY:
                    c.item={"text":text+(CONTINUE if m.get("part_total",0)>1 else "")}
                c.fields=["body"]
            else:
                c.item, c.fields = render(m, result, c.query, covered[mid, m["revision"]], c.rule)
            if c.item is not None and mode == "deep":
                # Deep jobs send the approved text and speaker, without foreground card metadata.
                c.item.pop("spoken_date", None)
                if "event_date" not in result["field_keys"]:
                    c.item.pop("date", None)
            if c.item is None:
                c.log["decision"] = "covered_or_no_public_fields"
            else:
                source = c.memory.get("source")
                project = item_project({**source,"source_project":public_project(source.get("project_name"))}) if isinstance(source,dict) else None
                if project and not m.get("attachment"):
                    c.item["source_project"] = project
                c.cost = _cost(c, counter, mode, options.get("deep_serializer"),encoder)
                c.log["projected_fields"] = c.fields
                c.log["item_tokens"] = c.cost
                usable.append(c)

    if phase == "prefetch" and any(not c.rule and not c.log["non_answering"] for c in usable):
        from .answer_value import prefetch_echo
        deferred=[c for c in usable if c.log["non_answering"] and prefetch_echo(c.memory,spec.get("query_text",""))]
        for c in deferred:
            c.log["decision"]="deferred_non_answering"
        usable=[c for c in usable if c.log["decision"]!="deferred_non_answering"]

    media_groups=set()
    shown_lines = {r["visible_digest"]: r.get("source_coverage", {}).get("raw", False)
                   for r in prior if r.get("visible_digest")}
    def add(c):
        nonlocal preferences, has_recent, used_p2, items_left, tokens_left
        group=c.memory.get("group_id")
        bound = _quota_reason(c, media_groups, used_p2, preferences, open_question)
        # The host deduplicates identical displayed lines, including across phases.
        visible = {k: c.item[k] for k in ("speaker", "source_project", "spoken_date", "text") if k in c.item}
        digest = sha256(serialize_public_item(visible).encode()).hexdigest()
        if digest in shown_lines and (shown_lines[digest] or c.memory.get("user_record")):
            c.log["decision"] = "duplicate_visible_utterance"
            return
        if bound:
            decision = bound
        elif items_left <= 0:
            decision = "item_limit"
        elif c.cost > tokens_left or (compact and packet_bytes([*out["public_items"],c.item],warning_line(spec.get("query_text",""),out.get("unmatched_anchors",[])))>available):
            decision = "token_limit"
        else:
            decision = "selected"
            if group:
                media_groups.add(group)
            shown_lines[digest] = bool(c.memory.get("user_record"))
            out["public_items"].append(c.item)
            out["token_count"] += c.cost
            out["seen_updates"].append({**identity, "memory_id": c.memory["memory_id"],
                "revision": c.memory["revision"], "fields": c.fields, "phase": phase,
                "bucket": c.bucket, "proactive_p2": c.proactive_p2,
                "short_body": len(literal_parts(c.item)[1].encode()) <= MIN_WINDOW_BODY_BYTES,
                "assistant_record": _assistant(c.memory), "lane": _lane(c.memory),
                "source_coverage": _source_coverage(c), "visible_digest": digest,
                "floor_eligible": c.log.get("lane_floor_eligible",True)})
            items_left -= 1
            tokens_left -= c.cost
            used_p2 |= c.proactive_p2
            preferences += int(c.bucket == "preference_agreement")
            has_recent |= c.bucket == "recent_event"
            c.log["selected"] = True
            c.log["selection_order"] = len(out["public_items"])
            asked = c.query.get("asked_key")
            c.log["answer_attributes"] = [
                a.copy() for a in c.reason.get("public_attributes", ())
                if c.reason["grade"] == 2 and a["key"] == asked and a["polarity"] == "affirmed"
                and (asked in c.fields or f"{a['subject']}/{asked}" in c.fields)
            ]
        c.log["decision"] = decision
        if c.rule and decision in ("item_limit", "token_limit"):
            trace["standing_overflow"].append(c.memory["memory_id"])

    for c in usable:
        if c.rule:
            add(c)
    if spec.get("natural_recall") and "hybrid_hits" in options and mode == "main":
        prior_keys = {(r["memory_id"],r["revision"]) for r in prior}
        previous = [c for c in ranked if not c.rule and (c.memory["memory_id"],c.memory["revision"]) in prior_keys]
        regular = [c for c in usable if not c.rule]
        known = {(c.memory["memory_id"], c.memory["revision"]): _lane(c.memory) for c in previous}
        counts = Counter()
        for r in prior:
            if r.get("bucket") != "rule" and r.get("floor_eligible",True):
                lane = r.get("lane") or known.get((r["memory_id"], r["revision"]))
                counts[lane or ("other" if r.get("assistant_record") else "user")] += 1
        floor = {"user": 1, "other": 2 if spec.get("assistant_recall") or spec.get("last_assistant_advice") else 1}
        total_slots = _remaining(budget, "items", max_items) - len(out["public_items"])
        serializer = options.get("deep_serializer")
        eligible = []
        for c in regular:
            if c.cost > tokens_left:
                from .lexical import terms
                source = _elastic_source(c, serializer)
                if not source or literal_window(c.item, source, set(terms(c.query.get("query_text",""))),
                                                tokens_left, counter, minimum_only=True, encoder=encoder) is None:
                    c.log["decision"] = "token_limit"
                    continue
            eligible.append(c)
        prior_counts = counts.copy()
        plan = _plan_natural(eligible, options.get("document_vectors", {}), now, previous,
                             floor, counts, total_slots, media_groups, used_p2, preferences, open_question,
                             [r["source_coverage"] for r in (*prior, *out["seen_updates"]) if r.get("source_coverage")],counter,encoder,
                             prefetch_slots=items_left if phase=="prefetch" else 0)
        # Budget strong future tool hits together with the prefetch prefix, without
        # marking future hits as seen. Weak future hits never shorten this prefix.
        batch = plan[:items_left]
        if phase == "prefetch":
            batch += [c for c in plan[items_left:] if c.rel_tier >= 2 or c.log.get("independent_measurement") or c.log.get("session_slot_before")]
        originals={id(c):c.item for c in batch}
        while batch:
            multi = len(batch) + len(prior) + len(out["public_items"]) > 1
            items=[*out["public_items"],*(c.item for c in batch)]
            shared=shared_project(items)
            if compact:
                # Cost each visible separator and line once. A shared project lives in the header.
                def encode_batch(item):
                    if item["text"].startswith(("〔附件来源：","〔长文本摘录：")):
                        return serialize_public_item(item)
                    return "\n"+compact_line(item,shared)
                for c in batch:
                    c.cost=counter(encode_batch(c.item))
                header,_=header_for(items,"")
                room=tokens_left-len(header.encode())-initial_bytes()
                # A tool-only continuation already contributes the leading separator in each row.
                if phase=="tool" and prior_stage is not None and header:room-=1
            else:
                encode_batch=encoder
                room=tokens_left
            dense = multi and budget.get("max_tokens", 600) >= 240
            if not dense and multi:
                # Below the dense window regime a complete answer can otherwise become
                # a word or two while room goes to the question that led to it.
                pairs = {c.log["adjacent_answer_of"]: c for c in batch if c.log.get("adjacent_answer_of")}
                seed_index = next((i for i, c in enumerate(batch) if c.memory["memory_id"] in pairs
                    and pairs[c.memory["memory_id"]].cost <= room and sum(v.cost for v in batch) > room), None)
                if seed_index is not None:
                    batch.pop(seed_index).log["decision"] = "token_limit"
                    continue
            weak = [i for i,c in enumerate(batch) if c.rel_tier < 2 and not (c.log.get("independent_measurement") or c.log.get("session_slot_before"))]
            if len(batch) > 1 and weak and sum(c.cost for c in batch) > room:
                index = weak[-1]
            elif _fit_batch(batch, max(0,room), counter, serializer, dense, encode_batch):
                break
            else:
                totals = prior_counts + Counter(_lane(c.memory) for c in batch)
                surplus = [i for i,c in enumerate(batch) if not c.log.get('lane_floor_eligible') or totals[_lane(c.memory)] > floor[_lane(c.memory)]]
                index = (surplus or [-1])[-1]
            seed_id = batch[index].log.get("adjacent_answer_of")
            if seed_id:
                index = next((i for i, card in enumerate(batch) if card.memory["memory_id"] == seed_id), index)
            batch.pop(index).log["decision"] = "token_limit"
        # First establish which evidence would be delivered without an advisory.
        # Refit these same cards when a warning requires bytes. The warning is
        # never allowed to evict a source or to split an exact field receipt.
        question = spec.get("query_text","")
        earlier = options.get("previous_public_items", [])
        background = options.get("anchor_background", "")
        evidence = [*earlier,*out["public_items"],*(c.item for c in batch)]
        if options.get("anchor_hot_rows"):
            background = hot_text(options["anchor_hot_rows"],evidence)
        anchors = unmatched(question, evidence, background)
        spent = options.get("previous_warning","")
        # A cropped name is an avoidable false advisory. Reuse the very same
        # source and quota to show its explicit referent before issuing a note.
        for anchor in anchors.copy():
            for c in batch:
                original=originals[id(c)]
                if original is c.item or not mentions(anchor,original["text"]): continue
                source=_elastic_source(c,serializer)
                if not source: continue
                focused=literal_window(original,source,{anchor.casefold()},c.cost,counter,encoder=encode_batch)
                if focused and mentions(anchor,focused["text"]):
                    c.item=focused
                    c.cost=counter(encode_batch(focused))
                    c.log.update(anchor_preserved=True,item_tokens=c.cost)
                    break
        evidence=[*earlier,*out["public_items"],*(c.item for c in batch)]
        background=hot_text(options["anchor_hot_rows"],evidence) if options.get("anchor_hot_rows") else options.get("anchor_background","")
        anchors=unmatched(question,evidence,background)
        if (anchors or spent) and batch:
            notice = spent or warning_line(question, anchors)
            header,note=header_for([c.item for c in batch],notice)
            overhead=len("\n".join(filter(None,[header,note])).encode())+initial_bytes()
            if phase=="tool" and prior_stage is not None and (header or note):overhead+=1
            room=tokens_left-overhead
            if _fit_batch(batch,max(0,room),counter,serializer,False,encode_batch):
                out["unmatched_anchors"] = anchors
                if anchors:
                    for c in batch:
                        if not _elastic_source(c,serializer): continue
                        label,body=literal_parts(c.item)
                        literal=identifier_context(question,body)
                        if literal and literal!=body:
                            c.item={**c.item,"text":label+literal}
                            c.cost=counter(encode_batch(c.item))
                            c.fields=["body_window",*(["event_date"] if c.item.get("date") else [])]
                            c.log.update(identifier_context=True,item_tokens=c.cost,projected_fields=c.fields)
        for c in batch[:items_left]:
            add(c)
        for c in regular:
            if c.log["decision"] == "pending":
                c.log["decision"] = "item_limit"
        if compact and out["public_items"]:
            out["token_count"]=packet_bytes(out["public_items"],warning_line(question,out.get("unmatched_anchors",[])))
        return out
    for _, group in groupby((c for c in usable if not c.rule), key=lambda c: c.key[:2]):
        group = list(group)
        if open_question:
            recent = [c for c in group if c.bucket == "recent_event" and c.cost <= tokens_left
                      and (not c.proactive_p2 or not used_p2)]
            reserve = recent[0] if recent and not has_recent else None
            for c in group:
                if c.bucket == "preference_agreement" and (not reserve or
                        items_left > 1 and tokens_left >= c.cost + reserve.cost):
                    add(c)
            if reserve:
                add(reserve)
        for c in group:
            if c.log["decision"] == "pending":
                add(c)
    if compact and out["public_items"]:
        out["token_count"]=packet_bytes(out["public_items"])
    return out
