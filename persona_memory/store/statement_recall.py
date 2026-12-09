"""Resolve a literal clue and any co-mentioned fact through one completed user event."""
import re

from persona_memory.consolidation.grounding import direct_statement
from persona_memory.retrieval.material import supported_detail
from persona_memory.retrieval.named_fact import name_in_statement
from .index import collect_matches


def _allowed(memory, ctx):
    source = memory.get("source") or {}
    return (memory.get("speaker") == "user"
            and (not isinstance(source, dict) or (source.get("speaker", "user") == "user"
                 and source.get("origin", "main") == "main" and source.get("user_id", ctx["user_id"]) == ctx["user_id"]))
            and memory.get("evidence_mode") not in {"hypothetical", "reported", "inferred"}
            and not memory.get("attachment"))


_READ_TITLE=re.compile(r"(?:^|[。！？!?；;，,\n])\s*(?:我|本人)(?:自己)?(?:之前|以前|上次|最近|曾经|刚刚|刚才|曾)?(?:读|看)(?:过|了|完)?(?:[一这那]?[本部篇](?:书|小说|文章|散文)?)?(?:名?[叫为](?:做|作)?)?\s*《([^《》\n]{1,100})》")


def reading_titles(db,ctx,pool,open_witness):
    # Verify the title against the user's original statement even for a legacy, untyped fact.
    rows=db.execute("SELECT key FROM active_docs WHERE role=? AND status='current' AND instr(json_extract(value,'$.body'),'《')>0",
                    (ctx["role_id"],))
    hits={}
    for key, in rows:
        memory=pool.get(key)
        if not memory or not _allowed(memory,ctx):
            continue
        for ref in memory.get("evidence_refs",()):
            source=open_witness(db,ctx,ref) or {}
            if (source.get("restricted") or "pasted_text_intro" in source and not source["pasted_text_intro"]
                    or not any(row["memory_id"]==key for row,_ in source.get("memories",()))):
                continue
            text=source.get("pasted_text_intro",source.get("text",""))
            for match in _READ_TITLE.finditer(text):
                title=match[1]
                if "《"+title+"》" in memory["body"] and direct_statement(text,match[0].lstrip("。！？!?；;，,\n ")):
                    hits.setdefault(title,{})[key]="《"+title+"》"
    return next(iter(hits.values())) if len(hits)==1 else {}


def statement_candidates(db, ctx, request, pool, open_witness):
    if request.get("reading_title"):
        return reading_titles(db,ctx,pool,open_witness)
    clue, role = request["clue"], ctx["role_id"]
    # The noun alone may be indexed, but its full qualifier must occur in the
    # authenticated user statement ("妈妈的猫" and "邻居的猫" are different clues).
    matches = collect_matches(db, "active", role, {"entities": [clue, clue.rsplit("的", 1)[-1]]}, pool=pool)
    events, witnesses = {}, {}
    for key in matches:
        anchor = pool.get(key)
        if not _allowed(anchor, ctx):
            continue
        for ref in anchor.get("evidence_refs", ()):
            if ref not in witnesses:
                witnesses[ref] = open_witness(db, ctx, ref) or {}
            witness = witnesses[ref]
            if (witness.get("restricted") or not direct_statement(witness.get("text", ""), clue)
                    or not any(m["memory_id"] == key for m, _ in witness.get("memories", ()))):
                continue
            events[ref] = witness
    # A shared word across different conversations cannot identify a single occasion.
    if len(events) != 1:
        return {}
    ref, witness = next(iter(events.items()))
    original = witness["text"]
    anchor_ids, anchors, companions = set(), {}, {}
    for memory, _ in witness["memories"]:
        memory = pool.get(memory["memory_id"])
        if not memory or not _allowed(memory, ctx):
            continue
        body = memory.get("body", "").strip()
        passage = body if body and direct_statement(original, body) else supported_detail(memory, {ref: original})
        if not passage:
            continue
        names = {a["subject"] for a in memory.get("attributes", ())
                 if a.get("key") in {"name", "名字", "名称", "姓名"} and a.get("polarity") == "affirmed"
                 and a.get("evidence") == ref and isinstance(a.get("value"), str) and a["value"] in passage
                 and name_in_statement(original, a["subject"], a["value"])}
        anchored = clue in passage or any(name in clue and name in passage for name in names)
        if anchored:
            anchor_ids.add(memory["memory_id"])
        if request["naming"] and not names and not re.search(r"名叫|叫做|叫作|名字是|名称是", passage):
            continue
        if anchored:
            anchors[memory["memory_id"]] = passage
        # Consolidation may store the two statements as two facts or as one.
        if not anchored or len(names) > 1:
            companions[memory["memory_id"]] = passage
    if len(anchor_ids) != 1:
        return {}
    selected = companions if request["companion"] else anchors
    return selected if len(selected) == 1 else {}
