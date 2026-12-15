"""Working notes on accepted public memories. Recheck their sources before sharing."""
import re
from collections import defaultdict

from persona_memory.persona.render import effective_at, entry_live
from persona_memory.retrieval.material import supported_detail
from .common import digest, instant


_REASONS = {
    "fact": "这是用户给出的具体信息，之后能按这件事核对。",
    "event": "这是一次具体经历，只能说明那一次发生了什么。",
    "preference": "这是用户表达过的偏好，遇到类似选择时可以参考。",
    "agreement": "这是用户提出的约定，使用时要遵守它原来的适用范围。",
}
_REQUEST = re.compile(r"整理(?:记忆)?(?:时|中|后)?.{0,10}(?:注意|留意|发现|观察|记下|保留)(?:到)?了?.{0,3}(?:什么|哪些)|"
                      r"(?:最近|刚才|这次|上次)(?:都)?整理(?:了|过)?(?:哪些|些?什么)|"
                      r"(?:看看?|读读?|说说|分享).{0,8}整理(?:记录|笔记|感想)|"
                      r"你(?:最近|这几次)(?:注意|留意|观察)到(?:了)?(?:些)?什么|"
                      r"为什么(?:会|要)?(?:留下|记下|保留|记住)(?:这|那)(?:些|几条|条)(?:记忆|记录)")


def asks_about_reflections(text):
    return not re.search(r"虚构|(?:编|写|讲)[^。！？\n]*(?:故事|童话|剧情|台本)", text) and bool(_REQUEST.search(text))


def reflection_followup(text):
    return bool(re.fullmatch(r"(?:为什么|依据呢?|凭什么|说说依据)[呢呀啊吗？?!！。\s]*", text.strip()))


def _memory_refs(row):
    refs = set(row.get("evidence_refs", ()))
    source = row.get("source") or {}
    if source.get("ref"):
        refs.add(source["ref"])
    return refs


def _can_share(row, snap, at):
    if (row.get("kind") not in _REASONS or not row.get("body")
            or row.get("storage") != "active" or row.get("status") != "current"
            or row.get("role_id") != snap["role_id"] or not effective_at(row, at)):
        return False
    refs = _memory_refs(row)
    blocked = snap.get("profiles", {}).get("current", {}).get("revoked_refs", ())
    if not refs or refs.intersection(blocked):
        return False
    for ref in refs:
        source = snap["evidence"].get(ref, {})
        if (source.get("speaker") != "user" or source.get("origin") != "main"
                or source.get("role_id") != snap["role_id"] or source.get("status", "current") != "current"
                or (snap.get("user_id") and source.get("user_id", snap["user_id"]) != snap["user_id"])
                or source.get("completed") is False or not source.get("text") or not source.get("at")
                or instant(source["at"]) > instant(at)):
            return False
    return True


def _describe(row, evidence):
    sentence = supported_detail(row, {ref:evidence[ref]["text"] for ref in _memory_refs(row)})
    if not sentence:
        return ""
    origin = (row.get("source") or {}).get("project_name")
    project = f"（来自{origin}）" if origin else ""
    return f"已核实的记忆{project}：{sentence}\n整理依据：{_REASONS[row['kind']]}"


def make_note(ctx, batch_id, session, note_ref, source_refs, changes, snap):
    links, lines, reasons = [], [], []
    for edit in changes:
        if edit["collection"] != "memories":
            continue
        row = edit["value"]
        support = sorted(_memory_refs(row).intersection(source_refs))
        if not support or not _can_share(row, snap, ctx["at"]):
            continue
        line = _describe(row, snap["evidence"])
        if line:
            links.append({"memory_id": edit["key"], "refs": support,
                          "content_digest": digest([row["kind"], row["body"]]),
                          "assertion_revision": row.get("assertion_revision", 0)})
            lines.append(line)
            reasons.append(_REASONS[row["kind"]])
    if not links:
        return None
    return {"ref": note_ref, "role_id": ctx["role_id"], "origin": "worker", "speaker": "worker",
            "confirmed": True, "session_id": session, "batch_id": batch_id, "kind": "reflection",
            "at": ctx["at"], "observations": links, "text": "\n".join(lines),
            # A persistent voice must never carry a fact that might subsequently be withdrawn.
            "method_text": "整理时核对用户原话。" + "".join(dict.fromkeys(reasons))}


def profile_notes(snap):
    notes = [n for n in snap["subconscious"].values() if n.get("kind") == "reflection"
             and n.get("origin") == "worker" and n.get("speaker") == "worker"
             and n.get("confirmed") and n.get("ref") and n.get("at")]
    captured=snap.get("captured_refs",set())
    if captured:
        batches=snap.get("batches",{})
        notes=[n for n in notes if n.get("method_text") or
               (not captured.intersection(batches.get(n.get("batch_id"),{}).get("source_refs",()))
                and not any(captured.intersection(o.get("refs",())) for o in n.get("observations",())))]
    notes.sort(key=lambda n: (instant(n["at"]), n["ref"]))
    # Keep personal details in the revocable observation, not in the model's reusable persona.
    return [{**n, "text": n.get("method_text", n["text"])} for n in notes[-5:]]


def reflection_material(service, ctx, snap):
    memories = service.store.records(ctx, "memories", curated=True)  # active documents only
    from ..retrieval.inline_text import personal_evidence
    evidence=personal_evidence(service.store.records(ctx,"evidence"),service.store.records(ctx,"turns").values())
    view = {**snap, "memories": memories, "evidence": evidence}
    at = ctx["at"]
    facts, seen = [], set()
    notes = sorted((n for n in snap["subconscious"].values() if n.get("kind") == "reflection"
                    and n.get("origin") == "worker" and n.get("confirmed") and n.get("at")),
                   key=lambda n: (instant(n["at"]), n["ref"]), reverse=True)
    # In 0.2.3 the note only identified the completed extraction batch. Reconstruct its link
    # from registered user evidence, never by interpreting old prose or replaying a transcript.
    batches = {b["batch_id"]: set(b["source_refs"]) for b in snap["batches"].values()
               if b.get("purpose") == "extract" and b.get("status") == "complete" and b.get("batch_id")}
    by_ref = defaultdict(list)
    for mid, row in memories.items():
        for ref in _memory_refs(row):
            by_ref[ref].append(mid)
    for note in notes:
        links = note.get("observations")
        if links is None:
            refs = batches.get(note.get("batch_id"), set())
            links = [{"memory_id": mid, "refs": [ref]} for ref in sorted(refs) for mid in by_ref[ref]]
        for link in links:
            mid = link["memory_id"]
            row = memories.get(mid)
            if (mid in seen or not row or not _can_share(row, view, at)
                    or not set(link["refs"]).intersection(_memory_refs(row))
                    or ("assertion_revision" in link and row.get("assertion_revision", 0) != link["assertion_revision"])
                    or ("content_digest" in link and link["content_digest"] != digest([row["kind"], row["body"]]))):
                continue
            line = _describe(row, view["evidence"])
            if line:
                facts.append(line)
                seen.add(mid)
            if len(facts) == 2:
                break
        if len(facts) == 2:
            break
    entries = snap.get("profiles", {}).get("current", {}).get("entries", [])
    habits = [e for e in entries if e.get("scope") == "habit" and entry_live(e, view, at)]
    if habits:
        latest = max(habits, key=lambda e: max(instant(view["evidence"][r]["at"]) for r in e["source_refs"]))
        facts.append("相处中暂时采用的做法：" + latest["text"] +
                     " 依据是不同主线回合里重复出现的反馈，这个做法可以由用户纠正。")
    elif facts:
        facts.append("目前还没有足够的重复反馈形成可核实的相处习惯。")
    return "\n".join(facts) or "目前没有仍可由主线证据核实的整理观察或相处习惯。"
