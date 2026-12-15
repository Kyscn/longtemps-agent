"""Seed or inspect the throwaway SQLite service DB for integration.mjs."""
import json
import sys
from pathlib import Path

from persona_memory.store.api import open_store


action, db = sys.argv[1:]
store = open_store(db)
ctx = {"role_id": "role-a", "origin": "worker"}
samples = json.loads((Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "shared_acceptance_samples.json").read_text("utf-8"))
secret = samples["isolation"]["archive_only_canary"]
egg_line = "虚构彩蛋台词：银沙港的风铃响了。"
try:
    if action == "seed":
        row = {**samples["memory"], "storage": "archived", "body": "虚构存封正文 " + secret}
        store.commit(ctx, {"op_id": "fixture-seed", "expected_epoch": 0, "preconditions": [],
                     "evidence_refs": [], "export_keys": [], "changes": [{
                         "operation": "upsert", "collection": "memories", "key": row["memory_id"], "value": row,
                     }]})
    else:
        counts = {}
        for key in ("evidence", "turns", "egg_turns", "batches", "profiles", "policies"):
            rows = list(store.records(ctx, key).values())
            raw = json.dumps(rows, ensure_ascii=False)
            counts[key] = {"count": len(rows), "canary": raw.count(secret), "egg_line": raw.count(egg_line)}
        print(json.dumps(counts))
finally:
    store.close()
