"""Real T02 SQLite/FTS, T08 bindings and T06 file publisher with fictitious content."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.sessions.api import authorize, transition, worker_binding
from persona_memory.store.api import open_store
from persona_memory.store.common import StoreError
from persona_memory.workspaces.api import publish
from test_sessions import AT, FIXTURES, MAIN, OTHER, ROLE, TARGET, event, identity, read_request


EGG_LINE = "彩蛋独有台词：青铜狐狸在月球上叠纸船。"
MARKER = FIXTURES["isolation"]["archive_only_canary"]


def change(collection, key, value):
    return {"collection": collection, "key": key, "operation": "upsert", "value": value}


class StoreBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="t08-synthetic-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = open_store(self.root / "isolated.sqlite")
        self.addCleanup(self.store.close)
        self.main = {**identity(1), "at": AT}
        self.profile = {"status": "published", "text": "讲解时先举一个虚构例子。", "profile_version": "p0001"}
        self.memory = deepcopy(FIXTURES["memory"])
        self.memory["score"] = {"display": 47, "raw": 47.0, "tier": "P2", "archive_candidate": False}
        self.commit(self.main, "initial", [
            change("evidence", TARGET, FIXTURES["evidence"][0]),
            change("memories", self.memory["memory_id"], self.memory),
            change("profiles", "current", self.profile),
        ], [("profile", "current"), ("memory", self.memory["memory_id"])])

    def commit(self, ctx, op, changes, exports=()):
        epoch = self.store.role_snapshot(ctx)["epoch"]
        return self.store.commit(ctx, {
            "op_id": op, "expected_epoch": epoch, "preconditions": [],
            "changes": changes, "evidence_refs": [], "export_keys": [
                {"object_kind": kind, "object_id": key} for kind, key in exports
            ],
        })

    def archive(self, key, ref, body):
        value = {**self.memory, "memory_id": key, "storage": "archived",
                 "body": body, "attributes": [], "source": {"user_event_ref": ref}}
        return change("memories", key, value)

    def test_worker_grants_table_restricts_target_and_deadline_before_private_sql(self):
        target_key, other_key = "dedup-target", "dedup-other"
        self.commit(self.main, "archive-for-worker", [
            self.archive(target_key, TARGET, "虚构面馆的存封同源材料。"),
            self.archive(other_key, OTHER, "同一家虚构面馆的其他事件。"),
        ])
        deadline = "2026-12-01T10:05:00+08:00"
        job = {"role_id": ROLE, "session_id": "worker-test", "turn_id": "worker/001",
               "origin": "worker", "job_id": "dedup-001", "expires_at": deadline,
               "target_event_id": TARGET}
        bound = worker_binding(job, AT)
        access = {**job, "grant_id": bound["grant_id"], "scope": "worker_dedup", "purpose": "worker_dedup"}
        ctx = {**job, "at": AT, "access": access}
        self.commit(ctx, "grant-for-worker", [change("grants", job["job_id"], bound)])
        self.assertEqual(self.store.role_snapshot(ctx)["grants"][job["job_id"]]["grant_id"], bound["grant_id"])
        rows = self.store.archive_candidates(ctx, {"topics": ["饮食"]}, AT)
        self.assertEqual([r["memory"]["memory_id"] for r in rows], [target_key])
        statements = []
        self.store._db.set_trace_callback(statements.append)
        try:
            for when, overrides in [(AT, {"target_event_id": OTHER}), (AT, {"job_id": "unknown-job"}),
                                    (deadline, {}), (deadline, {"expires_at": "2099-01-01T00:00:00Z"})]:
                with self.subTest(when=when, overrides=overrides):
                    attempted = {**ctx, "at": when, "access": {**access, **overrides}}
                    with self.assertRaises(StoreError) as denied:
                        self.store.archive_candidates(attempted, {"topics": ["饮食"]}, when)
                    self.assertEqual(denied.exception.code, "denied")
            self.assertFalse(any("archive_" in sql.lower() for sql in statements), statements)
        finally:
            self.store._db.set_trace_callback(None)

    def test_archive_sql_reads_zero_until_persisted_scope_covers_target(self):
        target_key, other_key = "m-test-target", "m-test-other"
        self.commit(self.main, "archive-pair", [
            self.archive(target_key, TARGET, "松桥面馆内部注记 " + MARKER),
            self.archive(other_key, OTHER, "松桥面馆另一次活动，仅属于另一事件。"),
        ])
        bound = transition(None, event(1, "继续回忆这件事。", "recall_continuous"), AT)
        req = {**read_request(1), "grant_id": bound["grant_id"]}
        private = {**self.main, "access": req}
        spec = {"intent": "exact", "entities": ["松桥面馆"], "topics": ["饮食"]}
        sql = []
        self.store._db.set_trace_callback(sql.append)  # Observe actual SQL; never open the archive for this assertion.
        try:
            for ctx in [self.main, private]:
                with self.assertRaises(StoreError) as denied:
                    self.store.archive_candidates(ctx, spec, AT)
                self.assertEqual(denied.exception.code, "denied")
            public_rows = self.store.active_candidates(self.main, spec, AT)
            self.assertTrue(public_rows)
            self.assertNotIn(MARKER, repr(public_rows))
            self.assertEqual(self.store.get_records(self.main, [target_key, other_key]), [])
            self.assertFalse(any("archive_" in statement.lower() for statement in sql), sql)
            self.commit(self.main, "register-binding", [change("bindings", MAIN, bound)])
            sql.clear()
            rows = self.store.archive_candidates(private, spec, AT)
            self.assertEqual([r["memory"]["memory_id"] for r in rows], [target_key])
            self.assertIn(MARKER, rows[0]["memory"]["body"])
            self.assertTrue(any("archive_docs" in statement.lower() for statement in sql))
            self.assertEqual([m["memory_id"] for m in self.store.get_records(private, [other_key, target_key])],
                             [target_key])
            sql.clear()
            for wrong in ({"grant_id": "other-grant"}, {"target_event_id": OTHER},
                          {"turn_id": "other-turn"}, {"user_event_ref": "unbound-event"}):
                forged = {**self.main, "access": {**req, **wrong}}
                with self.assertRaises(StoreError) as denied:
                    self.store.archive_candidates(forged, spec, AT)
                self.assertEqual(denied.exception.code, "denied")
            self.assertFalse(any("archive_" in statement.lower() for statement in sql), sql)
        finally:
            self.store._db.set_trace_callback(None)

    def flush(self):
        paths = []
        for job in self.store.lease_exports(ROLE, 12):
            snapshot = self.store.snapshot_for_export(job)
            receipt = publish(job, snapshot, self.root / "workspace")
            self.assertEqual(receipt["result"], "written")
            self.store.ack_export({**receipt, "lease_token": job["lease_token"]})
            paths.append(receipt["relative_path"])
        return paths

    def main_snapshot(self):
        return {kind: self.store.records(self.main, kind) for kind in ("profiles", "evidence", "turns", "memories")}

    def test_egg_sqlite_turn_publishes_only_in_subconscious_and_leaves_main_intact(self):
        name = "e003"
        self.flush()
        before = self.main_snapshot()
        self.assertTrue(before["evidence"])
        self.assertEqual(before["memories"][self.memory["memory_id"]]["score"]["raw"], 47)
        self.assertEqual(before["profiles"]["current"]["text"], self.profile["text"])
        role_dir = self.root / "workspace" / "角色资料" / ROLE
        short = role_dir / "人设" / "当前版本" / "短人设.md"
        short_before = short.read_bytes()
        entry = event(1, "进入彩蛋。", "enter_egg", None, egg_session_id=name)
        bound = transition(None, entry, AT)
        egg = {**identity(1, name, "egg"), "at": AT}
        user_text = "彩蛋里的狐狸在做什么？"
        first = event(1, user_text, "ordinary", None, session=name, origin="egg")
        bound = transition(bound, first, AT)
        self.assertTrue(authorize(bound, {**egg, "scope": "egg", "purpose": "egg_reply"}, AT)["allowed"])
        turn_id = egg["turn_id"]
        turn = {**egg, "turn": 1, "user_text": user_text, "assistant_text": EGG_LINE, "completed_at": AT}
        for collection in ("evidence", "turns", "profiles", "memories"):
            with self.assertRaises(StoreError) as denied:
                self.commit(egg, "reject-" + collection, [change(collection, "wrong", turn)])
            self.assertEqual(denied.exception.code, "denied")
        self.commit(egg, "egg-line", [change("egg_turns", turn_id, turn)], [("egg_turn", turn_id)])
        expected = "潜意识/彩蛋会话/e003/回合记录/r000001.md"
        self.assertEqual(self.flush(), [expected])
        self.assertEqual(self.store.records(egg, "egg_turns")[turn_id]["assistant_text"], EGG_LINE)
        found = [p.relative_to(role_dir).as_posix() for p in role_dir.rglob("*.md")
                 if EGG_LINE in p.read_text(encoding="utf-8")]
        self.assertEqual(found, [expected])
        self.assertEqual(before, self.main_snapshot())
        self.assertEqual(short_before, short.read_bytes())
