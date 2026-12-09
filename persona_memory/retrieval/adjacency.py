"""One-hop dialogue completion over already authorized foreground candidates."""
from collections import defaultdict
from datetime import datetime
import re

from .answer_value import evolving, measurements, mentions, non_answering, query_anchors
from .material import literal_parts, source_speaker


def session_slot_key(memory):
    source = memory.get("source")
    session = source.get("session_id") if isinstance(source, dict) else None
    return session if isinstance(session, str) and session.strip() and session != "archive" else None


def question(memory):
    body = literal_parts({"text": memory.get("body", "")})[1].strip()
    if not body:
        return False
    last = body.rstrip(" ”’」』\"'")
    return non_answering(memory, "") or bool(re.search(
        r"[?？]$|(?:要不要|要不我们|不如我们|愿不愿意|能不能|请问|shall we\b|would you like to\b)[^。！？.!?]{1,64}[。！.!]?$",
        last, re.I))


def asking_seed(memory):
    if not question(memory):
        return False
    if non_answering(memory, ""):
        return True
    from .material import _sentences
    text = literal_parts({"text": memory.get("body", "")})[1]
    # A witness may give a complete account before changing topic to ask for help.
    # Following that new question would replace the witness with an unrelated reply.
    for begin, end in _sentences(text):
        clause = text[begin:end].strip()
        if not question({"body": clause}) and (len(re.findall(r"[\u3400-\u9fff]", clause)) >= 12 or len(clause.split()) >= 7):
            return False
    return True


def answer(memory):
    if not memory.get("body", "").strip() or non_answering(memory, ""):
        return False
    if not question(memory):
        return True
    # A substantive reply may end with a follow-up. An invitation alone cannot answer a question.
    from .material import _sentences
    text = literal_parts({"text": memory["body"]})[1]
    for begin, end in _sentences(text):
        clause = text[begin:end].strip()
        if clause and not question({"body": clause}) and len(clause.encode()) >= 12:
            return True
    return False


def public_location(memory, ctx):
    src = memory.get("source") or {}
    session = session_slot_key(memory)
    if not session or not src.get("turn_id") or memory.get("attachment") or not memory.get("evidence_refs"):
        return None
    if src.get("at"):
        try:
            if datetime.fromisoformat(src["at"]) > datetime.fromisoformat(ctx["at"]):
                return None
        except (KeyError, TypeError, ValueError):
            return None
    for obj in (memory, src):
        if (obj.get("status", "current") != "current" or obj.get("public", True) is not True
                or obj.get("user_record_public", True) is not True
                or any(obj.get(k) for k in ("local_only", "private", "sensitive", "care_source"))
                or obj.get("visibility") in ("private", "local_only", "sensitive")
                or obj.get("privacy") in ("private", "local_only", "sensitive")
                or obj.get("origin", "main") != "main"
                or obj.get("user_id", ctx.get("user_id")) != ctx.get("user_id")
                or obj.get("project_id") and obj["project_id"] != ctx.get("project_id")):
            return None
    return session, src["turn_id"]


def find_pairs(rows, hits, spec, ctx, read_order):
    if not hits or any(spec.get(k) for k in ("user_statement", "quoted_utterance", "named_fact", "asked_key",
            "time_window", "must", "must_not", "attachment_only", "last_advice", "source_requested")):
        return {}
    allowed = {}
    by_turn = defaultdict(list)
    for row in rows:
        m = row["memory"]
        loc = public_location(m, ctx)
        if loc and source_speaker(m) in ("user", "assistant"):
            allowed[m["memory_id"]] = (m, loc)
            by_turn[loc].append(m)
    top = sorted(hits, key=lambda mid: (-hits[mid].get("direct_rrf", hits[mid]["rrf"]), mid))[:4]
    seeds = [(mid, *allowed[mid]) for mid in top if mid in allowed and asking_seed(allowed[mid][0])]
    if not seeds:
        return {}
    order = read_order(ctx, {loc[0] for _, _, loc in seeds})
    pairs = {}
    for mid, seed, loc in seeds:
        if loc not in order:
            continue
        assistant = source_speaker(seed) == "assistant"
        if not assistant and spec.get("requires_user_witness"):
            continue
        speaker = "user" if assistant else "assistant"
        target = order[loc] if assistant else loc
        candidates = [m for m in by_turn.get(target, ()) if source_speaker(m) == speaker
                      and (speaker == "user" or m.get("assistant_record"))
                      and answer(m)]
        if candidates:
            partner = min(candidates, key=lambda m: (not bool(m.get("user_record") or m.get("assistant_record")),
                          question(m), -hits.get(m["memory_id"], {}).get("rrf", 0), m.get("utter_part", 0), m["memory_id"]))
            pairs.setdefault(partner["memory_id"], mid)
    return pairs


def allocate_session(chosen, eligible, selected, peak, priority):
    """Defer repeats only while a grounded card from a competing conversation can enter."""
    session = session_slot_key(chosen.memory)
    if not selected or session is None:
        return chosen
    prior = [c for c in selected if session_slot_key(c.memory) == session]
    if not prior or chosen.log.get("independent_measurement"):
        return chosen
    mid = chosen.memory["memory_id"]
    if any(c.log.get("adjacent_answer_of") == mid or c.memory["memory_id"] == chosen.log.get("adjacent_answer_of") for c in prior) or chosen.log.get("update_bonus"):
        return chosen
    query = chosen.query.get("query_text", "")
    def independent(candidate):
        topics, values = measurements(query, candidate.memory.get("body", ""))
        if not topics or not values:
            return False
        for witness in selected:
            previous_topics, previous_values = measurements(query, witness.memory.get("body", ""))
            if topics & previous_topics and previous_values and values.isdisjoint(previous_values):
                return True
        return False
    if any(evolving(chosen, c) for c in prior) and independent(chosen):
        return chosen
    competitors = []
    counts = {session_slot_key(c.memory) for c in selected}
    for c in eligible:
        other = session_slot_key(c.memory)
        if not other or other == session or c.log.get("non_answering") or c.rel_tier < 1:
            continue
        witnessed = source_speaker(c.memory) == "user" and independent(c)
        anchored = any(mentions(a, c.memory.get("body", "")) for a in query_anchors(query))
        if (c.rel_tier < 2 and c.log.get("rrf", 0) < .55 * peak and
                not (witnessed or anchored or c.log.get("independent_measurement"))):
            continue
        if sum(session_slot_key(p.memory) == other for p in selected) >= len(prior):
            continue
        if len(prior) == 1 and (other in counts or source_speaker(c.memory) != "user" or
                not (chosen.log.get("non_answering") or source_speaker(chosen.memory) == "assistant" or chosen.rel_tier == 1)):
            continue
        competitors.append((c, witnessed, anchored))
    if competitors:
        winner, witnessed, anchored = min(competitors, key=lambda v: (not v[1], not v[2], priority(v[0])))
        if witnessed:
            winner.log["independent_measurement"] = True
        winner.log["session_slot_before"] = mid
        return winner
    return chosen

