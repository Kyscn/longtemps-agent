"""Cross-module checks against an on-disk SQLite database of fictional evidence."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.policy.api import score
from persona_memory.retrieval.api import select
from persona_memory.retrieval.query import build_query
from persona_memory.retrieval.vector import search
from persona_memory.sessions.api import authorize, transition
from persona_memory.store.api import StoreError, open_store


SAMPLE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "shared_acceptance_samples.json"


def upsert(collection, key, value):
    return {"collection": collection, "key": key, "value": value, "operation": "upsert"}


class SQLiteSelectionTests(unittest.TestCase):
    def setUp(self):
        fixture = json.loads(SAMPLE.read_text(encoding="utf-8"))
        self.at = fixture["clock"]["day_45"]
        self.policy = fixture["policy"]
        self.ctx = {**fixture["trusted_context_example"], "at": self.at}
        self.memory = {**fixture["memory"], "entities": [{"name": "松桥面馆", "aliases": ["松面"]}]}
        self.spec = build_query("松面的店名叫什么？", {
            "intent": "exact", "entities": ["松面"], "asked_key": "venue_name",
            "user_evidence_ref": "s007/130", "at": self.at,
        }, [])
        temp = self.enterContext(TemporaryDirectory())
        self.path = Path(temp) / "fiction.sqlite3"
        evidence = fixture["evidence"][0]
        with open_store(self.path) as store:
            store.commit(self.ctx, {
                "op_id": "seed", "expected_epoch": 0, "evidence_refs": [evidence["ref"]],
                "changes": [upsert("evidence", evidence["ref"], evidence),
                            upsert("policies", self.policy["policy_version"], self.policy),
                            upsert("memories", self.memory["memory_id"], self.memory)],
            })

    def test_reopened_database_returns_alias_evidence_with_current_t01_score(self):
        with open_store(self.path) as store:
            rows = store.active_candidates(self.ctx, self.spec, self.at)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIn("entity", row["matched_fields"])
        self.assertEqual(score(row["memory"], self.policy, self.at), row["score"])
        self.assertEqual((23.5, "P2", True),
                         tuple(row["score"][k] for k in ("raw", "tier", "archive_candidate")))
        hits, _ = search({"query_text": "松面"}, rows)
        self.assertIn(("m0072", 1), hits)
        result = select(self.spec, rows, [], [], {},
                        {**self.ctx, "mode": "main", "phase": "tool", "scope": "active",
                         "allowed_tiers": ["P0", "P1", "P2"]})
        self.assertEqual(len(result["public_items"]), 1)
        item = result["public_items"][0]
        self.assertEqual(item["speaker"], "user")
        self.assertIn("松桥面馆", item["text"])
        self.assertLessEqual(set(item), {"text", "speaker", "date", "spoken_date"})
        self.assertEqual(result["trace"]["candidates"][0]["grade"], 2)
        self.assertEqual(result["seen_updates"][0]["memory_id"], "m0072")

    def test_moved_row_disappears_from_main_and_direct_archive_read_is_denied(self):
        with open_store(self.path) as store:
            store.commit(self.ctx, {
                "op_id": "move", "expected_epoch": 1,
                "preconditions": [{"collection": "memories", "key": "m0072", "revision": 1}],
                "changes": [upsert("memories", "m0072", {**self.memory, "storage": "archived"})],
            })
            self.assertEqual([], store.active_candidates(self.ctx, self.spec, self.at))
            with self.assertRaises(StoreError) as denied:
                store.archive_candidates(self.ctx, self.spec, self.at)
            self.assertEqual(denied.exception.code, "denied")

    def test_bound_deep_request_receives_only_target_event(self):
        event = {**self.ctx, "speaker": "user", "user_text": "请深度回忆那次去面馆的事。",
                 "user_event_ref": "s007/130", "turn_seq": 13, "target_event_id": "s007/124"}
        binding = transition(None, event, self.at)
        access = {**self.ctx, "user_event_ref": event["user_event_ref"], "scope": "archive_scoped",
                  "target_event_id": event["target_event_id"], "grant_id": binding["grant_id"],
                  "purpose": "deep_reply"}
        self.assertTrue(authorize(binding, access, self.at)["allowed"])
        other = {**self.memory, "memory_id": "other", "storage": "archived",
                 "body": "另一次虚构用餐。", "source": {"session_id": "s008", "user_event_seq": 1},
                 "attributes": []}
        with open_store(self.path) as store:
            store.commit(self.ctx, {"op_id": "bind-and-archive", "expected_epoch": 1,
                                    "changes": [upsert("bindings", self.ctx["session_id"], binding),
                                                upsert("memories", "other", other),
                                                upsert("memories", "m0072", {**self.memory,
                                                                            "storage": "archived"})]})
            rows = store.archive_candidates({**self.ctx, "access": access}, self.spec, self.at)
            self.assertEqual([r["memory"]["memory_id"] for r in rows], ["m0072"])
            result = select(self.spec, rows, [], [], {},
                            {**self.ctx, "mode": "deep", "phase": "tool", "scope": "archive_scoped",
                             "allowed_tiers": ["P0", "P1", "P2"], "archive_ids": ["m0072"]})
        self.assertEqual(len(result["public_items"]), 1)
        self.assertIn("松桥面馆", result["public_items"][0]["text"])
