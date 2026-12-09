"""Answer a single named identifier lookup from the same authorized public projection as a tool."""
import re

from persona_memory.retrieval.api import build_query, select
from persona_memory.retrieval.named_fact import named_fact_query, occasion_matches
from .common import instant


_FIELD = re.compile(r"(?:编号|号码|编码|代号|领取号)$")


def _scope_receipt(status, content):
    return {"verified_answer": {"kind": "field_scope", "status": status, "content": content},
            "conversation_recall": "这是在核对用户以前的聊天。本轮仅向用户表达下面这句话即可。\n" + content}


def unavailable(spec):
    occasion = {"current":"这次", "previous":"上次", "next":"下次"}.get(spec.get("occasion"), "")
    if spec.get("source_requested"):
        content = "我没找到能核对这件事出处的用户原话。"
    elif spec.get("name_question"):
        content = f"我还没查到能确定「{spec['named_fact'][0]}」名字的记录。"
    else:
        content = f"我没找到你提过{occasion}{spec['named_fact'][1]}的聊天记录，暂时没法确定。"
    return _scope_receipt("unverified", content)


def clarification(e, spec, names):
    if len(names) == 1 and spec.get("name_question"):
        return _scope_receipt("clarify", f"我记得不止一个名字和「{names[0]}」有关。你指的是哪一个？")
    # Keep a bounded public choice. With a long list ask for the full name.
    options = names[:4]
    content = ("你指的是" + "还是".join(f"「{name}」" for name in options) + "？"
               if len(names) <= 4 else "有多项记录符合这个简称。你指的是哪一个？请告诉我全名。")
    if len(names) <= 4:
        e["field_choice"] = {"names": options, "field": spec["named_fact"][1],
                             "occasion": spec.get("occasion"), "source_requested": spec.get("source_requested", False)}
        listed = "和".join(f"「{name}」" for name in options)
        recall = (f"用户在以前的聊天中分别提过{listed}。仅凭「{spec['named_fact'][0]}」可以指其中任意一个。"
                  "本轮缺少的是全名，只需问用户指上述哪一个。")
        return {"verified_answer": {"kind": "field_scope", "status": "clarify", "content": content},
                "conversation_recall": recall}
    return _scope_receipt("clarify", content)


def _confirmed(spec, e):
    recent = e.get("recent_public") or []
    choice = recent[-1].get("field_choice") if recent else None
    if choice:
        name = re.sub(r"^(?:我(?:指的|说的|问的)是|是)", "", e["text"].strip()).strip("。！？?!「」“” ")
        if name in choice["names"]:
            return {**spec, "intent": "exact", "named_fact": (name.casefold(), choice["field"]),
                    **({"name_question": True} if choice["field"] == "名字" else {}),
                    "confirmed_name": name, "occasion": choice["occasion"], "source_requested": choice["source_requested"]}
    return None


def _source_answer(s, c, e, spec, canonical, field, attrs):
    from persona_memory.consolidation.grounding import direct_statement
    for a in attrs:
        source = s.store.mood_witness(c, a["evidence"]) or {}
        if source.get("restricted"):
            continue
        for sentence in re.findall(r"[^，,。！？!?；;\n]+[。！？!?；;]?", source.get("text", "")):
            sentence = sentence.strip()
            if (len(sentence) > 110 or canonical not in sentence or field not in sentence or
                    str(a["value"]) not in sentence or not direct_statement(source["text"], sentence)):
                continue
            if spec.get("occasion") and not occasion_matches(spec["occasion"], a["value"], sentence, canonical, field):
                continue
            stamp = instant(source["at"]).astimezone()
            place = source["project"]
            entry = {"date": stamp.date().isoformat(), "time": stamp.strftime("%H:%M"), "project": place,
                     "summary": f"{canonical}的{field}", "user_sentence": sentence}
            e.setdefault("speech_refs", []).append(a["evidence"])
            where = f"，在「{place}」" if place else ""
            return {"verified_answer": {"kind": "speech", "status": "found", "records": [entry]},
                    "conversation_recall": f"{stamp:%Y-%m-%d %H:%M}{where}，你当时说过「{sentence}」"}
    return None


def identifier_answer(s, c, e):
    # The direct and tool paths parse the same complete request, including pauses.
    spec = named_fact_query(build_query(e["text"], {"at": c["at"]}, []))
    spec = _confirmed(spec, e) or spec
    if not spec.get("named_fact") or not (spec.get("name_question") or _FIELD.search(spec["named_fact"][1])):
        return None
    from .conversation import budget
    rows, names = s.store.named_fact_candidates(c, spec, c["at"])
    if names:
        return clarification(e, spec, names)
    selection = select(spec, rows, [], e["seen"], budget(e),
                       {**c, "mode": "main", "phase": "tool", "scope": "active"})
    s.last_trace = selection["trace"]
    full = [r for r in selection["trace"]["candidates"] if r["grade"] == 2 and r["decision"] != "confirmed_topic_preferred"]
    guarded = spec.get("occasion") or spec.get("source_requested") or spec.get("name_question")
    if not full:
        return unavailable(spec) if guarded else None
    priority = max(r["source_priority"] for r in full)
    top = [r for r in full if r["source_priority"] == priority]
    if any(not r.get("answer_attributes") for r in top):
        return unavailable(spec) if guarded else None
    values = {str(a["value"]) for r in top for a in r["answer_attributes"]}
    if len(values) != 1:
        return unavailable(spec) if guarded else None
    value, = values
    e["seen"].extend(selection["seen_updates"])
    e["used_items"] += len(selection["public_items"])
    e["used_tokens"] += selection["token_count"]
    canonical = rows[0]["fact_query"]["named_fact"][0]
    field = spec["named_fact"][1]
    if spec.get("source_requested"):
        return _source_answer(s, c, e, spec, canonical, field, [a for r in top for a in r["answer_attributes"]]) or unavailable(spec)
    result = field_answer(spec, canonical, value)
    if rows[0]["fact_query"].get("witnessed_name"):
        result["public_items"] = selection["public_items"]
        result["budget"] = budget(e)
        result["verified_answer"]["memory_ids"] = [u["memory_id"] for u in selection["seen_updates"]]
    return result


def field_answer(spec, canonical, value):
    owner, field = spec["named_fact"]
    strict = bool(spec.get("strict_field_reply"))
    if len(owner) < 3 or not canonical.casefold().startswith(owner):
        owner = canonical
    return {"exact_answer": value if strict else f"{owner}的{field}是「{value}」。",
            "verified_answer": {"kind": "identifier", "status": "found", "strict": strict,
                                "subject": owner, "field": field, "value": value}}
