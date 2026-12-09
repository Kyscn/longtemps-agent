"""0b supplement using the production SQLite candidate source and T04 selector."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from persona_memory.app import Service
from persona_memory.policy.api import score
from persona_memory.retrieval.api import build_query, select
from .benchmark import DAYS, EPOCH, request_slots
from .replay import read, save
from .service import Client, context, populate


def run():
    data = read("holdout.json")
    rows = []
    with TemporaryDirectory(prefix="t09-vector-") as temporary:
        root = Path(temporary)
        now = [EPOCH]
        with Service(root/"fiction.sqlite", root/"roles", clock=lambda: now[0], small_library=True) as app:
            for q in data["questions"]:
                if q["experiment"] != "vector":
                    continue
                case = q["case_id"]
                role = context(case, "vector-public", 1)
                sources = [r for r in data["records"] if r["case_id"] == case]
                refs = populate(Client(app.handle), case, sources, now, {"算法与数据结构"}, None, [])
                for day in DAYS:
                    now[0] = EPOCH + timedelta(days=day)
                    at = now[0].isoformat()
                    slots = {**request_slots(q), "at": at, "user_evidence_ref": "vector-public/1"}
                    spec = build_query(q["text"], slots, [])
                    indexed = app.store.active_candidates(role, spec, at)
                    scan = app.store.scan_active(role, limit=100)
                    if scan["next_cursor"] is not None:
                        raise ValueError("fixture exceeds vector pool")
                    index_scores = {c["memory"]["memory_id"]: c["score"] for c in indexed}
                    pool = []
                    map_id = {}
                    for m in scan["rows"]:
                        key = m["memory_id"]
                        map_id[key] = [refs[r] for r in m["evidence_refs"] if r in refs]
                        if key not in index_scores:
                            # T04 encodes the union; scan_active adds admin-only
                            # source counts which are absent on indexed rows.
                            pool.append({"memory": m, "score": score(m, {}, at)})
                    for enabled in (False, True):
                        opts = {**role, "at": at, "mode": "main", "scope": "active", "phase": "tool",
                                "allowed_tiers": ["P0","P1","P2"], "vector_enabled": enabled, "vector_pool": pool}
                        result = select(spec, indexed, [], [], {"max_tokens": 600, "max_items": 4}, opts)
                        def evidence(ids):
                            return [ref for key in ids for ref in map_id[key]]
                        sent = evidence(x["memory_id"] for x in result["seen_updates"])
                        rows.append({"qid": q["id"], "day": day, "vector": enabled, "spec": spec,
                                     "index_ids": evidence(index_scores), "trace": result["trace"],
                                     "public_items": result["public_items"], "sent_evidence": sent,
                                     "expected": q["expected_ids"], "sent_hit": set(q["expected_ids"]) <= set(sent)})
    return {"rows": rows, "unique_questions": 25, "fixed_extraction": True,
            "vector_provider": "T04 CharacterNgrams",
            "hits": {label: sum(r["sent_hit"] for r in rows if r["vector"] == enabled)
                     for label,enabled in (("off",False),("on",True))}, "pairs": len(rows)//2}


if __name__ == "__main__":
    report = run()
    save(Path("交接/T09/vector-sqlite.json"), report)
    print(report["hits"], report["pairs"])
