import copy
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from persona_memory.policy.api import score
from persona_memory.store.api import StoreError, open_store


FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "tests" / "fixtures" /
                     "shared_acceptance_samples.json").read_text(encoding="utf-8"))
AT, DAY45 = FIXTURE["clock"]["initial"], FIXTURE["clock"]["day_45"]
CTX = {**FIXTURE["trusted_context_example"], "policy": FIXTURE["policy"], "at": AT}


def item(collection, key, value, operation="upsert"):
    return dict(collection=collection, key=key, operation=operation, value=value)


def tx(op, epoch, changes, refs=(), exports=(), checks=()):
    return dict(op_id=op, expected_epoch=epoch, preconditions=list(checks),
                changes=changes, evidence_refs=list(refs), export_keys=list(exports))


def export_key(key="m0072"):
    return {"object_kind": "memory", "object_id": key}


def memory(key="m0072", **values):
    record = {**copy.deepcopy(FIXTURE["memory"]), "memory_id": key, **values}
    record["score"] = score(record, CTX["policy"], AT)
    return record


def seed(store, *records, with_export=False):
    evidence = FIXTURE["evidence"][0]
    changes = [item("evidence", evidence["ref"], evidence)]
    for record in records:
        changes.append(item("memories", record["memory_id"], record))
    keys = [export_key(r["memory_id"]) for r in records] if with_export else []
    return store.commit(CTX, tx("seed", 0, changes, [evidence["ref"]], keys))


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.store = open_store(":memory:")
        self.addCleanup(self.store.close)

    def test_fields_alias_dates_fts_and_live_scores(self):
        seed(self.store, memory(entity_aliases={"松桥面馆": ["松桥"]}))
        for spec, channel in [({"entities": ["松桥"]}, "entity"),
                              ({"asked_key": "venue_name"}, "key"),
                              ({"topics": ["饮食"]}, "topic"),
                              ({"scene_cues": ["汤太咸"]}, "body"),
                              ({"time_window": FIXTURE["query_example"]["time_window"]}, "event_date")]:
            with self.subTest(spec=spec):
                rows = self.store.active_candidates(CTX, spec, DAY45)
                self.assertEqual(["m0072"], [r["memory"]["memory_id"] for r in rows])
                self.assertIn(channel, rows[0]["matched_fields"])
                self.assertAlmostEqual(23.5, rows[0]["score"]["raw"])
                self.assertTrue(rows[0]["score"]["archive_candidate"])
        self.assertFalse(self.store.active_candidates(CTX, {"entities": ["无人岛"]}, AT))
        self.assertFalse(self.store.get_records({**CTX, "role_id": "role-b"}, ["m0072"]))

    def test_archive_unreferenced_by_ordinary_sql(self):
        private = memory("only-private", storage="archived", body="PRIVATE_MARKER")
        seed(self.store, private)
        accessed = set()

        def trace(action, table, *args):
            if action == sqlite3.SQLITE_READ:
                accessed.add(table)
            return sqlite3.SQLITE_OK

        self.store._db.set_authorizer(trace)
        self.assertEqual([], self.store.active_candidates(CTX, FIXTURE["query_example"], AT))
        self.assertEqual([], self.store.get_records(CTX, ["only-private"]))
        self.assertEqual([], self.store.scan_active(CTX, None, 10)["rows"])
        for c in [CTX, {**CTX, "scope": "archive_scoped", "target_event_id": "s007/124"},
                  {**CTX, "access": {"scope": "archive_scoped"}}]:
            with self.assertRaises(StoreError) as error:
                self.store.archive_candidates(c, FIXTURE["query_example"], AT)
            self.assertEqual("denied", error.exception.code)
        self.assertFalse(any(t.startswith("archive") for t in accessed), accessed)

    def test_real_binding_is_target_limited_and_does_not_restore(self):
        from persona_memory.sessions.api import transition
        ctx = {**CTX, "turn_id": "s007/r15", "user_event_ref": "s007/150"}
        target = "s007/124"
        event = {**ctx, "turn_seq": 15, "speaker": "user", "user_text": "再深度回忆一下。",
                 "intent": "recall_once", "target_event_id": target, "relation": "same"}
        bound = transition(None, event, AT)
        unrelated = memory("m-other", storage="archived", source={"ref": "s007/125"}, attributes=[])
        seed(self.store, memory(storage="archived"), unrelated)
        self.store.commit(ctx, tx("bind", 1, [item("bindings", ctx["session_id"], bound)]))
        access = {**ctx, "scope": "archive_scoped", "target_event_id": target, "grant_id": bound["grant_id"]}
        scoped = {**ctx, "access": access}
        result = self.store.archive_candidates(scoped, {"asked_key": "venue_name"}, AT)
        self.assertEqual(["m0072"], [row["memory"]["memory_id"] for row in result])
        self.assertEqual("archived", self.store.get_records(scoped, ["m0072"])[0]["storage"])
        self.assertFalse(self.store.scan_active(CTX, None, 10)["rows"])
        self.assertEqual(2, self.store.role_snapshot(CTX)["epoch"])
        for invalid in [{"grant_id": "other"}, {"target_event_id": "s007/125"},
                        {"session_id": "another"}, {"turn_id": "s007/r16"}, {"origin": "egg"}]:
            with self.assertRaises(StoreError, msg=invalid):
                self.store.archive_candidates({**ctx, "access": {**access, **invalid}}, {}, AT)

    def test_restore_requires_trusted_context_and_exact_source(self):
        seed(self.store, memory(storage="archived"))
        with self.assertRaises(StoreError):
            self.store.for_restore(CTX, "s007/124")
        ctx = {**CTX, "access": {**CTX, "scope": "manual_restore", "target_event_id": "s007/124"}}
        self.assertEqual(["m0072"], [x["memory_id"] for x in self.store.for_restore(ctx, "s007/124")])
        with self.assertRaises(StoreError):
            self.store.for_restore(ctx, "m0072")

    def test_replay_after_revoke_and_concurrent_session_visibility(self):
        seed(self.store, memory())
        confirmed = memory(confirmations_after_creation=1, last_reconfirmed_at=DAY45)
        confirm = tx("confirm", 1, [item("evidence", "s2/e12", {"text": "就是那家店，汤太咸"}),
                                    item("memories", "m0072", confirmed)], ["s2/e12"],
                     [export_key()], [{"collection": "memories", "key": "m0072", "revision": 1}])
        first = self.store.commit(CTX, confirm)
        again = dict(confirm, op_id="different-op", expected_epoch=2, preconditions=[],
                     changes=[item("memories", "m0072", {**confirmed, "confirmations_after_creation": 2})])
        with self.assertRaises(StoreError):
            self.store.commit(CTX, again)
        self.store.commit(CTX, tx("revoke", 2, [item("memories", "m0072", {}, "retire")]))
        self.assertEqual(first, self.store.commit(CTX, confirm))
        self.assertFalse(self.store.get_records({**CTX, "session_id": "s008"}, ["m0072"]))
        for bad in [dict(confirm, expected_epoch=3), dict(confirm, op_id="stale-batch")]:
            with self.assertRaises(StoreError) as error:
                self.store.commit(CTX, bad)
            self.assertEqual("conflict", error.exception.code)
        self.assertEqual(3, self.store.role_snapshot(CTX)["epoch"])

    def test_paging_partial_tx_rollback_and_versions(self):
        seed(self.store, memory("a"), memory("c"), memory("b"))
        pg = self.store.scan_active(CTX, None, 2)
        self.assertEqual(["a", "b"], [r["memory_id"] for r in pg["rows"]])
        self.assertEqual(3, pg["rows"][0]["active_entity_source_counts"]["松桥面馆"])
        self.assertEqual("b", pg["next_cursor"])
        self.assertIsNone(self.store.scan_active(CTX, pg["next_cursor"], 2)["next_cursor"])
        with self.assertRaises(StoreError):
            self.store.commit(CTX, tx("rollback", 1, [item("profiles", "current", {"text":"不应提交"}),
                                                     item("memories", "k", {"kind": "bad"})]))
        self.assertEqual({}, self.store.role_snapshot(CTX)["profiles"])
        self.assertEqual(1, self.store.role_snapshot(CTX)["epoch"])
        bad = tx("missing-ref", 1, [item("profiles", "current", {})], ["unknown-ref"])
        with self.assertRaises(StoreError):
            self.store.commit(CTX, bad)
        self.assertEqual({}, self.store.role_snapshot(CTX)["profiles"])

    def test_egg_cannot_create_main_evidence(self):
        with self.assertRaises(StoreError):
            self.store.commit({**CTX, "origin": "egg"}, tx("bad", 0, [item("evidence", "e", {})]))
        with self.assertRaises(StoreError):
            self.store.commit(CTX, tx("bad2", 0, [item("turns", "e", {"origin":"egg"})]))
        with self.assertRaises(StoreError):
            self.store.commit(CTX, tx("bad3", 0, [item("evidence", "e", {"speaker":"assistant"})]))
        self.assertEqual(0, self.store.role_snapshot(CTX)["epoch"])

    def test_versioned_tokens_and_topic_index_update(self):
        from persona_memory.policy.api import summary_token_count
        seed(self.store, memory(), memory("b", evidence_mode="hypothetical"))
        rows = self.store.scan_active(CTX, None, 2)["rows"]
        self.assertEqual([1,1], [r["active_entity_source_counts"]["松桥面馆"] for r in rows])
        for row in rows:
            self.assertEqual("han-word-v1", row["tokenizer_version"])
            self.assertEqual("body-v1", row["summary_version"])
            self.assertEqual(summary_token_count(row["body"]), row["summary_token_count"])
        def policy(alias):
            return {**CTX["policy"], "topic_table":{"version":alias,"topics":[{"key":"饮食","aliases":[alias]}]}}
        self.store.commit(CTX, tx("p",1,[item("policies","current",policy("吃饭"))]))
        self.assertEqual(2, len(self.store.active_candidates(CTX, {"topics":["吃饭"]}, AT)))
        self.store.commit(CTX, tx("p2",2,[item("policies","current",policy("三餐"))]))
        self.assertEqual([], self.store.active_candidates(CTX, {"topics":["吃饭"]}, AT))
        self.assertEqual(2, len(self.store.active_candidates(CTX, {"topics":["三餐"]}, AT)))

    def test_unexported_legacy_memory_has_no_old_file(self):
        seed(self.store, FIXTURE["memory"])
        self.store.commit(CTX, tx("first-export",1,[item("memories","m0072",memory())],exports=[export_key()]))
        job = self.store.lease_exports("role-a",1)[0]
        self.assertIsNone(job["old_relative_path"])
        self.assertEqual(FIXTURE["export_example"]["new_relative_path"],job["new_relative_path"])

    def test_date_only_query_with_hours_timezone_and_exclusive_end(self):
        seed(self.store, memory("calendar",event_date="2026-11-24"),
             memory("before",event_date="2026-11-23T16:59:59.999999Z"),
             memory("start",event_date="2026-11-23T17:00:00Z"),
             memory("end",event_date="2026-11-24T02:00:00+08:00"))
        spec = {"time_window":{"from_inclusive":"2026-11-24T01:00:00+08:00",
                               "to_exclusive":"2026-11-24T02:00:00+08:00"}}
        candidates = self.store.active_candidates(CTX,spec,AT)
        self.assertEqual({"calendar","start"},{row["memory"]["memory_id"] for row in candidates})

    def test_archived_rescore_only_for_committed_pending_policy_worker(self):
        seed(self.store,memory(storage="archived"), memory("old",storage="archived",valid_to="2026-10-02"))
        worker = {**CTX, "origin":"worker"}
        self.store.commit(worker,tx("p",1,[item("policies","pending",{"status":"pending","policy_version":"v4"})]))
        sql = []
        self.store._db.set_trace_callback(sql.append)
        for ctx, version in [(CTX,"v4"),(worker,"v5"),({**worker,"role_id":"wrong"},"v4")]:
            with self.assertRaises(StoreError):
                self.store.for_rescore(ctx,version)
        self.assertFalse(any("archive_docs" in s for s in sql))
        self.assertEqual(["m0072"],[r["memory_id"] for r in self.store.for_rescore(worker,"v4")])
        self.store.commit(worker,tx("switch",2,[item("policies","pending",{"status":"superseded","policy_version":"v4"})]))
        with self.assertRaises(StoreError):
            self.store.for_rescore(worker,"v4")


class OnDiskTest(unittest.TestCase):
    def test_killed_owner_lease_recovers_without_timer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"state.db"
            with open_store(path) as store:
                receipt = seed(store, memory(), with_export=True)
            task = ("import os,sys; from persona_memory.store.api import open_store; "
                    "s=open_store(sys.argv[1]); assert s.lease_exports('role-a',1); os._exit(21)")
            child = subprocess.run([sys.executable, "-c",task,str(path)],capture_output=True)
            self.assertEqual(21,child.returncode,child.stderr)
            with open_store(path) as restarted:
                jobs = restarted.lease_exports("role-a",1)
                self.assertEqual(receipt["export_job_ids"],[j["job_id"] for j in jobs])

    def test_two_writers_and_durable_rpc_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            dbfile = Path(tmp) / "role.db"
            with open_store(dbfile) as a, open_store(dbfile) as b:
                barrier = threading.Barrier(2)
                def run(store, label):
                    barrier.wait()
                    try:
                        changes = tx(label, 0, [item("batches", label, {"position":3})])
                        changes.update(request_hash="h-"+label, rpc_result={"state": "done", "epoch": 1})
                        return store.commit(CTX, changes)
                    except StoreError as error:
                        return error.code
                with ThreadPoolExecutor(2) as pool:
                    results = list(pool.map(run, [a,b], ["s1","s2"]))
                self.assertIn("conflict", results)
                receipt = next(result for result in results if isinstance(result, dict))
            with open_store(dbfile) as reopened:
                op = receipt["op_id"]
                self.assertEqual(receipt, reopened.rpc_receipt(CTX, op, "h-"+op))
                self.assertEqual("done", receipt["rpc_result"]["state"])
                with self.assertRaises(StoreError):
                    reopened.rpc_receipt(CTX, op, "different")
                self.assertEqual({op}, set(reopened.records(CTX, "batches")))
                self.assertEqual(13, reopened._db.execute("pragma user_version").fetchone()[0])

    def test_outbox_fixed_versions_lease_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            dbfile = Path(tmp) / "role.db"
            with open_store(dbfile) as a:
                one = seed(a, memory(), with_export=True)
                abandoned = a.lease_exports("role-a", 1)[0]
                self.assertEqual(one["export_job_ids"], [abandoned["job_id"]])
                self.assertEqual(FIXTURE["export_example"]["new_relative_path"], abandoned["new_relative_path"])
                self.assertEqual(1, a.snapshot_for_export(abandoned)["current_revision"])
            with open_store(dbfile) as a, open_store(dbfile) as b:
                leased = b.lease_exports("role-a", 1)[0]
                self.assertEqual(abandoned["job_id"], leased["job_id"])
                self.assertEqual([], a.lease_exports("role-a", 10))
                moved = memory(storage="archived", archived_at=DAY45)
                a.commit(CTX, tx("archive",1,[item("memories","m0072",moved)],exports=[export_key()]))
                self.assertTrue(b.snapshot_for_export(leased)["obsolete"])
                self.assertEqual("active", b.snapshot_for_export(leased)["value"]["storage"])
                proof = {"job_id": leased["job_id"], "revision": 1, "result": "obsolete",
                         "relative_path": None, "lease_token": leased["lease_token"]}
                with self.assertRaises(StoreError):
                    a.ack_export(dict(proof,lease_token=abandoned["lease_token"]))
                self.assertEqual(proof, b.ack_export(proof))
                self.assertEqual(proof, b.ack_export(proof))
                with patch("persona_memory.store.api.time.time",return_value=100):
                    move_job = a.lease_exports("role-a")[0]
                with patch("persona_memory.store.api.time.time",return_value=131):
                    retry = b.lease_exports("role-a")[0]
                self.assertNotEqual(move_job["lease_token"], retry["lease_token"])
                archive_path = "存封记忆/条目/2027-01/经历/m0072.md"
                self.assertEqual(archive_path, retry["new_relative_path"])
                self.assertIn(leased["new_relative_path"], b.snapshot_for_export(retry)["previous_paths"])
                b.ack_export({"job_id":retry["job_id"],"revision":2,"result":"written","relative_path":archive_path})
                self.assertFalse(a.lease_exports("role-a"))


if __name__ == "__main__":
    unittest.main()
