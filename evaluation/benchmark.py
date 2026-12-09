"""Paired retrieval experiment on isolated, annotated fictional case libraries."""
from datetime import datetime, timedelta
import json
import re
from time import perf_counter
import unicodedata

from persona_memory.policy.api import plan_archive, score
from persona_memory.retrieval.relevance import applicable_rule, grade
from persona_memory.retrieval.vector import search


EPOCH = datetime.fromisoformat("2026-12-01T10:00:00+08:00")
DAYS = (0, 45, 90, 180, 365)
COMMON = {"high_water": 12, "low_water": 9, "max_moves": 50}
GROUPS = ("A", "B", "C", "D")


def units(text):
    return len(re.findall(r"[A-Za-z]+|[0-9]+|[^\s]", unicodedata.normalize("NFC", text)))


def document(record):
    evidence = record["id"]
    subjects = record["entities"] or [evidence]
    attributes = [{"key": key, "subject": subjects[0], "value": value,
                   "polarity": record.get("polarity", {}).get(key, "affirmed"), "evidence": evidence}
                  for key, value in record["attributes"].items()]
    return {"memory_id": evidence, "role_id": record["case_id"], "revision": 1,
            "kind": record["kind"], "body": record["text"], "topics": record["topics"],
            "entities": record["entities"], "importance": record["importance"],
            "trait_matches": {str(record["affinity"]): 1}, "attributes": attributes,
            "first_user_evidence_at": (EPOCH - timedelta(days=record["age_days"])).isoformat(),
            "agreement_mode": record.get("agreement_mode"), "evidence_refs": [evidence],
            "status": record["status"], "storage": record["storage"],
            "event_date": record.get("event_date") or record["attributes"].get("event_date"),
            "source": {"ref": evidence, "speaker": "user", "origin": "main"}}


def request_slots(question):
    keys = ("intent", "topics", "entities", "asked_key", "scene_cues", "must",
            "must_not", "time_window", "reference_unresolved")
    return {**{k: question[k] for k in keys if k in question}, "query_text": question["text"]}


def lexical_match(spec, memory):
    return (bool(set(spec["entities"]) & set(memory["entities"]))
            or bool(set(spec["topics"]) & set(memory["topics"]))
            or any(cue in memory["body"] for cue in spec["scene_cues"])
            or bool(spec.get("time_window") and memory["event_date"]))


def options(experiment):
    if experiment == "token_capacity":
        return {"capacity_mode": "tokens", "token_high_water": 520, "token_low_water": 400,
                "tokenizer_version": "han-word-v1", "summary_version": "body-v1"}
    if experiment == "entity_deferral":
        return {"defer_unique_source": True}
    if experiment == "floor":
        return {"variant": "capped_floor"}
    if experiment == "unprotected":
        return {"recent_protection_days": 0}
    return {}


def select_material(records, spec, day, arm, experiment=None):
    """Gold labels and category are deliberately absent from this interface."""
    start = perf_counter()
    now = EPOCH + timedelta(days=day)
    memories = [document(r) for r in records if r["scope"] == "main"
                and r["storage"] == "active" and r["status"] == "current"]
    strengths = {str(r["affinity"]): r["affinity"] for r in records}
    policy = {**COMMON, "directions": strengths, **options(experiment)}
    migration = plan_archive(memories, policy, now) if arm == "C" else {}
    moved = set(migration.get("move_ids", []))
    active = [m for m in memories if m["memory_id"] not in moved]
    extra, vector_metrics = {}, None
    if experiment == "vector":
        extra, vector_metrics = search(spec, active)

    pool, ranked, details = [], [], {}
    for m in active:
        key = m["memory_id"]
        raw = score(m, policy, now)
        via_vector = (key, 1) in extra
        match = grade(spec, m, ["vector"] if via_vector else [])
        detail = {"raw": raw["raw"], "tier": raw["tier"], "grade": match["grade"]}
        details[key] = detail
        standing = applicable_rule(spec, m)
        if arm == "D":
            pool.append(key)
            ranked.append((0, 0, 0, key, m["body"]))
            continue
        if not (lexical_match(spec, m) or via_vector or standing):
            continue
        pool.append(key)
        if not match["grade"]:
            continue
        proactive_p2 = (arm == "C" and spec["intent"] == "open"
                        and raw["tier"] == "P2" and not standing)
        if proactive_p2 and not (experiment == "proactive_p2" and match["scene_match"]):
            continue
        detail["cued_p2"] = proactive_p2
        ranked.append((-int(standing), -match["grade"], -raw["raw"] if arm != "A" else 0,
                       key, m["body"]))
    ranked.sort(key=lambda item: item[:3])
    sent, materials, total, cued_count = [], [], 0, 0
    skipped = None
    for _, _, _, key, body in ranked:
        item = {"speaker": "user", "text": body}
        size = units(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
        if arm == "D" and total + size > 2048:
            sent, materials, total, skipped = [], [], 0, "full_library_above_2048"
            break
        if arm != "D" and (len(sent) >= 4 or total + size > 600):
            continue
        if details[key].get("cued_p2"):
            if cued_count:
                continue
            cued_count += 1
        sent.append(key)
        materials.append(item)
        total += size
    return {"candidate_ids": pool, "top4_ids": [item[3] for item in ranked[:4]],
            "sent_ids": sent, "materials": materials, "material_units": total,
            "active_ids": [m["memory_id"] for m in active], "moved_ids": sorted(moved),
            "deferred_ids": migration.get("deferred_ids", []), "details": details,
            "vector": vector_metrics, "skipped": skipped,
            "retrieval_ms": round(1000 * (perf_counter() - start), 4)}
