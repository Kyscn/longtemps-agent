"""Real T01/T02 interoperation, offline, with a recorded synthetic model reply."""
from importlib.util import find_spec
import json
from pathlib import Path
import unittest

from persona_memory.consolidation.api import interpret, keys_for_lookup, prepare


def available(module):
    try:
        return find_spec(module) is not None
    except ModuleNotFoundError:
        return False


def synthetic_case():
    case = json.loads(Path(__file__).with_name("noodle.json").read_text(encoding="utf-8"))
    shared = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "shared_acceptance_samples.json"
    shared = json.loads(shared.read_text(encoding="utf-8"))
    job = prepare(case["batch"], [], case["policy"])
    proposal = interpret(job, case["recorded_output"])["proposals"][0]
    memory = dict(shared["memory"], **proposal["fields"])
    return case, shared, memory


def upsert(collection, key, value):
    return {"collection": collection, "key": key, "operation": "upsert", "value": value}


class RealStoreBridge(unittest.TestCase):
    @unittest.skipUnless(available("persona_memory.policy.api"), "T01 policy API not installed")
    def test_actual_score_from_validated_fields(self):
        from persona_memory.policy.api import score

        _, shared, memory = synthetic_case()
        policy = shared["policy"]
        for clock, variant, expected in [("initial", "pure_decay", 47.0), ("day_45", "pure_decay", 23.5),
                                         ("day_45", "capped_floor", 29.14)]:
            with self.subTest(clock=clock, variant=variant):
                actual = score(memory, dict(policy, variant=variant), shared["clock"][clock])
                self.assertAlmostEqual(actual["raw"], expected, places=6)
                self.assertEqual(actual["tier"], "P2")
                self.assertEqual(actual["archive_candidate"], clock == "day_45")

    @unittest.skipUnless(available("persona_memory.store.api"), "T02 SQLite API not installed")
    def test_candidate_evidence_and_stale_job_after_revoke(self):
        from persona_memory.store.api import open_store

        case, shared, first_meal = synthetic_case()
        first = shared["evidence"][0]
        other = dict(first, ref="s007/090", text="11月17日我在松桥面馆吃饭，分量刚好。")
        # The two visits have different dates and independent user evidence.
        other_meal = dict(first_meal, memory_id="other-meal", event_date="2026-11-17", body=other["text"],
                          source={"session_id": "s007", "turn": 9, "user_event_seq": 90},
                          attributes=[dict(first_meal["attributes"][0], evidence=other["ref"])])
        ctx = {"role_id": "role-a", "origin": "main", "session_id": "s007", "turn_id": "s007/r000012"}
        seed = {"op_id": "fictional-meal-seed", "expected_epoch": 0,
                "preconditions": [], "evidence_refs": [first["ref"], other["ref"]], "export_keys": [],
                "changes": [upsert("evidence", ev["ref"], ev) for ev in (first, other)] +
                           [upsert("memories", m["memory_id"], m) for m in (first_meal, other_meal)]}
        mid = first_meal["memory_id"]
        with open_store(":memory:") as store:
            receipt = store.commit(ctx, seed)
            self.assertEqual(store.commit(ctx, seed), receipt)
            repeat = dict(case["batch"]["writable_turns"][0], ref="s007/126", user_event_seq=126, turn=13)
            batch = dict(case["batch"], writable_turns=[repeat], expected_epoch=receipt["epoch"])
            spec = keys_for_lookup(batch)[0]
            rows = store.active_candidates(ctx, spec, first["at"], limit_per_tier=2)
            self.assertEqual([r["memory"]["memory_id"] for r in rows], [mid, "other-meal"])
            self.assertIn("event_date", rows[0]["matched_fields"])
            self.assertNotIn("event_date", rows[1]["matched_fields"])
            evidence = store.records(ctx, "evidence")
            for row in rows:
                refs = {a["evidence"] for a in row["memory"]["attributes"]}
                row["quotes"] = [{"ref": ref, "quote": evidence[ref]["text"]} for ref in refs]
            job = prepare(batch, rows, case["policy"])
            inputs = json.loads(job["messages"][1]["content"])
            snapshots = {item["memory_id"]: item for item in inputs["candidates"]}
            self.assertEqual(snapshots[mid]["revision"], 1)
            self.assertEqual(snapshots[mid]["quotes"], [{"ref": first["ref"], "quote": first["text"]}])
            self.assertEqual(job["source_refs"], ["s007/126"])

            revoke = dict(first, ref="s007/127", text="请撤回说汤太咸的那次经历。")
            pre = [{"collection": "memories", "key": mid, "revision": 1}]
            store.commit(ctx, {"op_id": "fictional-revoke", "expected_epoch": job["expected_epoch"],
                               "preconditions": pre, "evidence_refs": [revoke["ref"]], "export_keys": [],
                               "changes": [upsert("evidence", revoke["ref"], revoke),
                                           {"collection": "memories", "key": mid, "operation": "retire", "value": {}}]})
            with self.assertRaises(ValueError) as raised:
                store.commit(ctx, {"op_id": "stale-write", "expected_epoch": job["expected_epoch"],
                                   "preconditions": pre, "changes": [upsert("memories", mid, first_meal)],
                                   "evidence_refs": [], "export_keys": []})
            self.assertEqual(raised.exception.code, "conflict")
            self.assertEqual(store.role_snapshot(ctx)["epoch"], job["expected_epoch"] + 1)
            remaining = store.active_candidates(ctx, spec, first["at"])
            self.assertEqual([r["memory"]["memory_id"] for r in remaining], ["other-meal"])


if __name__ == "__main__":
    unittest.main()
