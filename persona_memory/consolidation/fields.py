"""Validate the model-owned portion of a proposed memory."""

import re
import unicodedata
from .projection import SchemaError
from bisect import bisect_left
from datetime import date, datetime


KINDS = {"fact", "event", "preference", "agreement"}
REQUIRED = {
    "body", "kind", "event_date", "topics", "entities", "attributes",
    "importance", "trait_matches",
}
OPTIONAL = {
    "owner_role", "owner_name",
    "kind_status", "kind_candidates", "agreement_mode", "valid_from", "valid_to",
    "applicable_topics", "rule_action","canonical_text","event_time","entry_role","plan_state","tags",
}
ATTRIBUTE_KEYS = {"subject", "key", "value", "polarity", "evidence"}


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise SchemaError(f"{name}: expected nonempty text")
    return value


def _text_list(value, name):
    if not isinstance(value, list):
        raise SchemaError(f"{name}: expected an array")
    items = [_text(item, name) for item in value]
    if len(set(items)) != len(items):
        raise ValueError(f"{name}: duplicate value")
    return items


def _one_of(value, choices, name):
    if not isinstance(value, str) or value not in choices:
        raise SchemaError(f"{name}: expected one of {', '.join(sorted(choices))}")
    return value


def _score_input(value, choices, name):
    if type(value) not in (float, int) or value not in choices:
        raise SchemaError(f"{name}: expected one of {choices}")
    return value


def _event_date(value):
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise SchemaError("event_date: expected YYYY-MM-DD or null")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise SchemaError("event_date: invalid calendar date") from exc
    return value


def _bound(value, name):
    if value is None:
        return None
    value = _text(value, name)
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SchemaError(f"{name}: invalid date or timestamp") from exc
    raise SchemaError(f"{name}: expected YYYY-MM-DD or a timestamp with timezone")


def _topics(items, policy, name):
    items = _text_list(items, name)
    catalog = policy.get("topic_catalog", policy.get("topics"))
    if catalog is None:
        return items
    if isinstance(catalog, dict):
        catalog = catalog.get("topics")
    if not isinstance(catalog, list):
        raise ValueError("topic_catalog: expected a list of published topics")
    keys = set()
    for row in catalog:
        key = row.get("key") if isinstance(row, dict) else row
        keys.add(_text(key, "topic_catalog.key"))
    for topic in items:
        if topic not in keys and topic != "未归类":
            raise ValueError(f"{name}: unpublished topic {topic!r}")
    return items


def _check_dish_flavor(attr, snippets, name):
    if attr["subject"].split(":")[0] != "dish" or attr["key"] != "flavor":
        return
    # Reject explicit mismatches. A taste preference is about the person,
    # while the dish's flavor applies to the dish itself.
    cues = []
    value = re.escape(attr["value"])
    for snippet in snippets:
        for clause in re.split(r"[。！？，；、,;!?\n]", snippet):
            clause = clause.strip()
            if not clause or attr["value"] not in clause:
                continue
            if re.fullmatch(rf"(?:我|用户|这位用户)(?:平时|一向|一直)?(?:喜欢|爱|偏好|不喜欢|不爱)(?:吃|喝)?{value}(?:的)?", clause):
                cues.append("preference")
            elif re.fullmatch(rf"(?:这|那)?(?:道|份|碗)?(?:菜|汤|面)(?:吃起来|喝起来|是)?(?:一点也|一点都)?(?:不|没有){value}(?:味|的)?", clause):
                cues.append("denied")
            elif re.fullmatch(rf"(?:这|那)?(?:道|份|碗)?(?:菜|汤|面)(?:吃起来|喝起来|是|很|特别|有点)?{value}(?:味|的)?", clause):
                cues.append("affirmed")
            else:
                cues.append("other")
    if cues and "other" not in cues and attr["polarity"] not in cues:
        raise ValueError(f"{name}: dish subject or flavor polarity disagrees with quoted evidence")


def _reordered_attribute(value, snippet):
    # Accept two intact Han constituents from one phrase in reversed order.
    # Only grammatical glue can separate them; punctuation, negation, quantities
    # and alternative objects cannot supply an unrelated modifier.
    if not re.fullmatch(r"[\u3400-\u9fff]{4,}", value) or re.search(r"[零〇一二两三四五六七八九十百千万亿]", value):
        return False
    for cut in range(2,len(value)-1):
        first, second = value[:cut], value[cut:]
        if first in snippet and second in snippet and re.search(second+r"(?:的|只(?:喝|吃|用|选|要)?|[ \t])*"+first,snippet):
            return True
    return False


def _attributes(items, quotes, contexts):
    if not isinstance(items, list):
        raise SchemaError("attributes: expected an array")
    result = []
    claims = {}
    for index, item in enumerate(items):
        name = f"attributes[{index}]"
        if not isinstance(item, dict) or set(item) != ATTRIBUTE_KEYS:
            raise SchemaError(f"{name}: expected subject, key, value, polarity and evidence")
        attr = {key: _text(item[key], f"{name}.{key}") for key in item}
        _one_of(attr["polarity"], {"affirmed", "denied"}, f"{name}.polarity")
        snippets = quotes.get(attr["evidence"])
        if not snippets:
            raise ValueError(f"{name}.evidence: missing verified quotation for this reference")
        literal_only = attr["subject"].split(":")[0]=="dish" and attr["key"]=="flavor"
        if not any(attr["value"] in snippet or (not literal_only and _reordered_attribute(attr["value"],snippet))
                   for snippet in snippets):
            raise ValueError(f"{name}.value: value absent from its quoted evidence")
        _check_dish_flavor(attr, contexts[attr["evidence"]], name)
        claim = (attr["subject"], attr["key"], attr["value"])
        if claim in claims and claims[claim] != attr["polarity"]:
            raise ValueError(f"{name}.polarity: contradictory claims in a single memory")
        claims[claim] = attr["polarity"]
        if attr not in result:
            result.append(attr)
    return result


def _classification(fields):
    kind = _one_of(fields["kind"], KINDS, "kind")
    status = _one_of(fields.get("kind_status", "resolved"), {"resolved", "provisional"}, "kind_status")
    result = {"kind": kind, "kind_status": status}
    candidates = _text_list(fields.get("kind_candidates", []), "kind_candidates")
    if set(candidates) - KINDS:
        raise ValueError("kind_candidates: unknown kind")
    if status == "provisional" and (kind not in candidates or len(candidates) < 2):
        raise ValueError("kind_candidates: provisional classification requires chosen kind and an alternative")
    if status == "resolved" and candidates and candidates != [kind]:
        raise ValueError("kind_candidates: resolved classification conflicts with alternatives")
    if candidates:
        result["kind_candidates"] = candidates
    return result


def _agreement(fields, policy, contexts):
    mode = fields.get("agreement_mode")
    if fields["kind"] == "agreement":
        _one_of(mode, {"ordinary", "standing"}, "agreement_mode")
    elif mode is not None:
        raise ValueError("agreement_mode: requires kind=agreement")
    if mode != "standing":
        if "applicable_topics" in fields or "rule_action" in fields:
            raise ValueError("rule_action/applicable_topics: require standing agreement")
        return {"agreement_mode": mode}
    topics = _topics(fields.get("applicable_topics"), policy, "applicable_topics")
    if not topics:
        utterances = [text for spans in contexts.values() for text in spans]
        every_turn = r"每(?:一)?(?:轮|次对话|次聊天)|无论.{0,8}话题|(?:以后|今后|从今往后|一直)(?:都|请|就|直接)*(?:叫我|称呼我|喊我)"
        exclusions = r"(?:仅限|只限|只在|如果|假如|别再?|不要|不必|不用|禁止)|(?:聊|讲|说到|讨论).{1,12}(?:时|的时候)"
        if fields.get("topics") or not any(re.search(every_turn,t) and not re.search(exclusions,t) for t in utterances):
            raise ValueError("applicable_topics: an unscoped standing agreement requires explicit global user evidence")
    return {"agreement_mode": mode, "applicable_topics": topics,
            "rule_action": _text(fields.get("rule_action"), "rule_action")}


def _check_employment(memory, lines):
    # These explicit, single-statement forms have defined interpretations.
    # Restrict the guard to the employment statement being proposed.
    employment = r"(?:工作|任职|上班)"
    if len(lines) != 1 or not re.search(employment, memory["body"]):
        return
    source = re.sub(r"\s+", "", lines[0]).rstrip("。！!")
    place = r"[^，。；！？,;!?]{1,24}?"
    duration = r"[一二三四五六七八九十百半两零〇0-9]+(?:年|个月)"
    if re.fullmatch(rf"我在{place}{employment}了{duration}", source):
        if (memory["kind"] != "event" or memory["kind_status"] != "provisional"
                or set(memory.get("kind_candidates", [])) != {"event", "fact"}):
            raise ValueError("kind: duration alone supports provisional event with event/fact candidates")
        if re.search(r"(?:目前|现在|当前|至今|仍然|仍在|现任)", memory["body"]) and not re.search(r"未知|不明确|未说明|不确定", memory["body"]):
            raise ValueError("body: duration alone does not establish current employment")
        for attr in memory["attributes"]:
            if attr["key"] in {"current_workplace", "current_work_location", "current_work_city", "current_employer"}:
                raise ValueError("attributes: duration alone does not establish current employment")
    elif re.fullmatch(rf"(?:从)?[0-9]{{4}}年?(?:到|至|[-—])[0-9]{{4}}年?[，,]?我在{place}{employment}", source):
        if memory["kind"] != "event" or memory["kind_status"] != "resolved":
            raise ValueError("kind: closed employment period is an event")
    elif re.fullmatch(rf"我(?:目前|现在|当前)在{place}{employment}(?:[，,]?(?:已经|已有){duration}了?)?", source):
        if memory["kind"] != "fact" or memory["kind_status"] != "resolved":
            raise ValueError("kind: explicitly current employment is a fact at the time of speaking")


def _check_scope(memory, quotes, action):
    lines = list(dict.fromkeys(line for snippets in quotes.values() for line in snippets))
    if memory["agreement_mode"] == "standing":
        # A future enduring instruction in a later clause can supersede
        # a limitation about the user's current situation.
        temporary = r"这几天|仅限今天|只限今天|就这次|只(?:在|限|是)?这次"
        enduring = r"以后|今后|始终|每次|一律|直到.{0,6}改口"
        if any(re.search(temporary, line) for line in lines) and not any(re.search(enduring, line) for line in lines):
            raise ValueError("agreement_mode: explicitly temporary request cannot be standing")
    if action == "create":
        _check_employment(memory, lines)
    keys = {attr["key"] for attr in memory["attributes"]}
    if keys & {"venue_name", "user_reported_taste"} and keys & {"preference", "food_preference", "taste_preference"}:
        raise ValueError("attributes: split meal experience and stable preference into separate proposals")


def _quotation_context(source, snippet):
    # Keep qualifying words such as 不, 这几天 or 目前 in the same sentence.
    # Do not expand a complete quoted sentence into the following sentence.
    separators = "。！？!?；;\n"
    boundaries = [m.start() for m in re.finditer(f"[{separators}]", source)]
    seen_ranges = set()
    context = None
    for span in re.finditer(re.escape(snippet), source):
        start, end = span.span()
        left = bisect_left(boundaries, start)
        right = bisect_left(boundaries, end - 1)
        start = boundaries[left - 1] + 1 if left else 0
        end = boundaries[right] + 1 if right < len(boundaries) else len(source)
        if (start, end) in seen_ranges:
            continue
        seen_ranges.add((start, end))
        sentence = source[start:end].strip().rstrip(separators)
        if context is not None and context != sentence:
            raise ValueError("quotes.quote: occurs in different contexts, supply a longer excerpt")
        context = sentence
    if context is None:
        raise ValueError("quotes.quote: text does not occur in source")
    return context


def _ownership(fields, quotes, require_owner):
    if "owner_role" not in fields and require_owner:
        raise SchemaError("owner_role: required for extract with situation")
    role = _one_of(fields.get("owner_role", "user"), {"user", "joint", "third_party", "uncertain"}, "owner_role")
    name = fields.get("owner_name")
    if role not in ("user", "joint") and (fields.get("entry_role") == "plan" or fields.get("plan_state") is not None):
        raise ValueError(f"owner_role: {role} cannot have entry_role=plan or plan_state")
    if role == "third_party" and name is None:
        raise ValueError("owner_name: required for third_party")
    if name is not None:
        if role not in ("joint", "third_party"):
            raise ValueError(f"owner_name: must be null for {role}")
        if not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 40 or not name.isprintable():
            raise ValueError("owner_name: expected a short printable name without surrounding whitespace")
        if not any(name in q for snippets in quotes.values() for q in snippets):
            raise ValueError("owner_name: absent from quoted evidence")
        if role == "third_party":
            for key in ("body", "canonical_text"):
                if (key == "body" or fields.get(key)) and (not isinstance(fields[key], str) or name not in fields[key]):
                    raise ValueError(f"owner_name: absent from {key}")
    return {"owner_role": role, "owner_name": name}


def validate_fields(fields, *, quotes, policy, action, previous=None, source_texts=None, require_owner=False):
    """Return a fresh JSON value, or raise ValueError identifying the rejected field.

    A model can describe evidence about an existing target using merge/correct.
    Target identity, old revision, dates of confirmation and final score are
    owned by the caller. Quoted evidence has already been bound to user events.
    """
    _one_of(action, {"create", "merge", "correct"}, "action")
    if not isinstance(fields, dict):
        raise SchemaError("fields: expected an object")
    if REQUIRED - fields.keys() == {"event_date"}:
        fields = {**fields, "event_date": None}
    unknown = fields.keys() - REQUIRED - OPTIONAL
    missing = REQUIRED - fields.keys()
    if unknown:
        raise SchemaError(f"fields: unknown or service-owned keys {sorted(unknown)}")
    if missing:
        raise SchemaError(f"fields: missing keys {sorted(missing)}")
    if not isinstance(quotes, dict) or not quotes:
        raise ValueError("quotes: expected verified user quotations")
    if source_texts is not None and not isinstance(source_texts, dict):
        raise ValueError("source_texts: expected ref to full user text mapping")
    contexts = {}
    for ref, snippets in quotes.items():
        _text(ref, "quotes.ref")
        if not isinstance(snippets, list) or not snippets:
            raise ValueError(f"quotes[{ref}]: expected nonempty quotation list")
        contexts[ref] = []
        for snippet in snippets:
            _text(snippet, "quotes.quote")
            context = snippet
            if source_texts is not None:
                source = _text(source_texts.get(ref), "source_texts.ref")
                context = _quotation_context(source, snippet)
            contexts[ref].append(context)
    if not isinstance(policy, dict) or not isinstance(policy.get("directions", {}), dict):
        raise ValueError("policy.directions: expected registered direction map")
    result = _classification(fields)
    result.update(_ownership(fields, quotes, require_owner))
    result.update(_agreement(fields, policy, contexts))
    result["body"] = _text(fields["body"], "body")
    result["event_date"] = _event_date(fields["event_date"])
    result["topics"] = _topics(fields["topics"], policy, "topics")
    result["entities"] = _text_list(fields["entities"], "entities")
    evidence = [source_texts[ref] for ref in quotes] if source_texts else [q for group in quotes.values() for q in group]
    if action in ("merge", "correct") and previous:
        evidence += [previous.get("body", ""), *previous.get("entities", [])]
    for entity in result["entities"]:
        if not any(entity.strip().casefold() in text.casefold() for text in evidence):
            raise ValueError("entities: name absent from referenced user evidence or previous target")
    result["attributes"] = _attributes(fields["attributes"], quotes, contexts)
    result["importance"] = _score_input(fields["importance"], (.2, .4, .6, .8, 1), "importance")
    matches = fields["trait_matches"]
    if not isinstance(matches, dict):
        raise SchemaError("trait_matches: expected an object")
    result["trait_matches"] = {}
    for direction, match in matches.items():
        if direction not in policy.get("directions", {}):
            raise ValueError(f"trait_matches: unknown direction {direction!r}")
        result["trait_matches"][direction] = _score_input(match, (0, .5, 1), f"trait_matches.{direction}")
    for key in ("canonical_text","entry_role","plan_state","event_time","tags"):
        if key not in fields:continue
        v=fields[key]
        if key=="tags":
            v=_text_list(v,key)
            if len(v)>4 or any(len(t)>20 or t!=t.strip() or any(unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in t) for t in v):
                raise SchemaError("tags: expected up to four short words")
            if set(v).intersection(matches):raise ValueError("tags cannot be trait_matches keys")
        elif v is not None:
            if key=="entry_role":_one_of(v,KINDS|{"plan"},key)
            elif key=="plan_state":
                _one_of(v,{"active","done","cancelled","superseded"},key)
                if fields.get("entry_role")!="plan":raise ValueError("plan_state requires a plan")
            elif key=="canonical_text":
                if len(_text(v,key))>200 or not v.isprintable():raise ValueError("canonical_text: invalid length or control character")
            elif key=="event_time":
                if not isinstance(v,str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::00)?(?:Z|[+-]\d\d:\d\d)",v):
                    raise SchemaError("event_time: expected a zoned local minute")
                datetime.fromisoformat(v)
        result[key]=v
    bounds = {key: _bound(fields[key], key) for key in ("valid_from", "valid_to") if key in fields}
    start, end = bounds.get("valid_from"), bounds.get("valid_to")
    if start is not None and end is not None and (type(start) is not type(end) or start > end):
        raise ValueError("valid_from/valid_to: inconsistent or reversed interval")
    result.update({key: fields[key] for key in bounds})
    _check_scope(result, contexts, action)
    return result
