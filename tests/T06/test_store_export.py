"""Integration of the real T01 score, T02 disk queue, and T06 publisher."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.policy.api import score
from persona_memory.store.api import open_store
from persona_memory.workspaces.api import publish
from t06_cases import ARCHIVED, CANDIDATE, ITEM, REGULAR, ROLE, SAMPLE, bodies, memory_case, migration_case


class StoreExportTest(unittest.TestCase):
    def test_committed_move_released_lease_and_skipped_job(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            db = root / "程序数据" / ROLE / "记忆.sqlite3"
            ctx = {"role_id": ROLE, "origin": "worker"}
            role = root / "角色资料" / ROLE

            def commit(store, revision):
                row = memory_case(revision)[1]["value"]
                row["score"] = score(row, SAMPLE["policy"], row["score_as_of"])
                changes = [{"collection": "memories", "key": ITEM, "operation": "upsert", "value": row}]
                exports = [{"object_kind": "memory", "object_id": ITEM}]
                refs = []
                if revision in (1, 4):
                    evidence = (SAMPLE["evidence"][0] if revision == 1 else
                                {"ref": "s008/501", "speaker": "user",
                                 "text": "就是松桥面馆，那次汤真的太咸。", "at": row["score_as_of"]})
                    changes.append({"collection": "evidence", "key": evidence["ref"],
                                    "operation": "upsert", "value": evidence})
                    refs.append(evidence["ref"])
                if revision in (3, 4):
                    migration, snapshot = migration_case(restored=revision == 4)
                    mid = migration["object_id"]
                    changes.append({"collection": "migrations", "key": mid,
                                    "operation": "upsert", "value": snapshot["value"]})
                    exports.append({"object_kind": "migration", "object_id": mid})
                store.commit(ctx, {
                    "op_id": f"turn-{revision}", "expected_epoch": revision - 1,
                    "preconditions": [{"collection": "memories", "key": ITEM,
                                       "revision": revision - 1 or None}],
                    "changes": changes, "evidence_refs": refs, "export_keys": exports,
                })

            with open_store(db) as store:
                commit(store, 1)
                first, = store.lease_exports(ROLE)
                self.assertEqual(first["new_relative_path"], REGULAR)
                first_snap = store.snapshot_for_export(first)
                self.assertEqual(first_snap["value"]["score"]["raw"], 47)
                written = publish(first, first_snap, root)
                self.assertEqual(store.ack_export(written), written)
                commit(store, 2)
                old, = store.lease_exports(ROLE)
                self.assertEqual(old["new_relative_path"], CANDIDATE)
                snap = store.snapshot_for_export(old)
                self.assertEqual(snap["value"]["score"]["raw"], 23.5)

                def stop_after_write(stage):
                    if stage == "after_replace":
                        raise InterruptedError("模拟文件已替换、回执尚未提交")

                with patch("persona_memory.workspaces.api._checkpoint", stop_after_write):
                    with self.assertRaises(InterruptedError):
                        publish(old, snap, root)
                self.assertCountEqual(bodies(role), [REGULAR, CANDIDATE])
                commit(store, 3)

            with open_store(db) as reopened:
                stale, latest, move = reopened.lease_exports(ROLE)
                self.assertEqual(stale["job_id"], old["job_id"])
                self.assertNotEqual(stale["lease_token"], old["lease_token"])
                last = reopened.snapshot_for_export(latest)
                self.assertCountEqual(last["previous_paths"], [REGULAR, CANDIDATE])
                self.assertEqual(latest["new_relative_path"], ARCHIVED)
                written = publish(latest, last, root)
                self.assertEqual(written["result"], "written")
                reopened.ack_export(written)
                reopened.ack_export(publish(move, reopened.snapshot_for_export(move), root))
                stale_receipt = publish(stale, reopened.snapshot_for_export(stale), root)
                self.assertEqual(stale_receipt["result"], "obsolete")
                reopened.ack_export(stale_receipt)
                self.assertEqual(bodies(role), [ARCHIVED])
                self.assertEqual(reopened.lease_exports(ROLE), [])
                self.assertEqual(reopened.scan_active(ctx, None, 10)["rows"], [])
                self.assertIn("2026-11-24", (role / ARCHIVED).read_text(encoding="utf-8"))
                # Preserve an editor's bytes at the old archive path while
                # restoring the committed body, then acknowledge its conflict.
                (role / ARCHIVED).write_text("虚构的手工校注", encoding="utf-8")
                commit(reopened, 4)
                restored, logged = reopened.lease_exports(ROLE)
                snap = reopened.snapshot_for_export(restored)
                self.assertEqual(snap["value"]["score"]["raw"], 47)
                result = publish(restored, snap, root)
                self.assertEqual(reopened.ack_export(result)["result"], "conflict")
                self.assertTrue((root / result["conflict_dir"]).is_dir())
                reopened.ack_export(publish(logged, reopened.snapshot_for_export(logged), root))
                log = json.loads((role / logged["new_relative_path"]).read_bytes())
                self.assertEqual((log["old_relative_path"], log["new_relative_path"]), (ARCHIVED, REGULAR))
                self.assertEqual(bodies(role), [REGULAR])
                self.assertEqual(reopened.scan_active(ctx, None, 10)["rows"][0]["confirmations_after_creation"], 1)
                self.assertEqual(reopened.lease_exports(ROLE), [])
