import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.workspaces.api import publish
from t06_cases import ITEM, REGULAR, ROLE, memory_case, task


class IdentityTest(unittest.TestCase):
    def test_edit_between_receipt_and_ack_survives_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            def stop(stage):
                if stage == "before_receipt":
                    raise InterruptedError

            pair = memory_case(1)
            with patch("persona_memory.workspaces.api._checkpoint", stop):
                with self.assertRaises(InterruptedError):
                    publish(*pair, temp)
            target = Path(temp) / "角色资料" / ROLE / REGULAR
            target.write_text("虚构校注，编辑发生在回执前", encoding="utf-8")
            receipt = publish(*pair, temp)
            self.assertEqual(receipt["result"], "conflict")
            copies = list((Path(temp) / receipt["conflict_dir"]).rglob("外部改件"))
            self.assertEqual(copies[0].read_text("utf-8"), "虚构校注，编辑发生在回执前")
            self.assertIn("松桥面馆", target.read_text("utf-8"))
            self.assertEqual(receipt, publish(*pair, temp))

    def test_filename_aliases_and_unrelated_cleanup_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            role = Path(temp) / "角色资料" / ROLE
            publish(*memory_case(1), temp)
            original = (role / REGULAR).read_bytes()
            job, snap = memory_case(2)
            snap["previous_paths"] = [REGULAR.replace(ITEM, "another")]
            with self.assertRaises(ValueError):
                publish(job, snap, temp)
            alias_job, alias_snap = memory_case(1)
            alias_job.update(object_id=ITEM.upper(), new_relative_path=REGULAR.replace(ITEM, ITEM.upper()))
            alias_snap["value"]["memory_id"] = ITEM.upper()
            with self.assertRaises(ValueError):
                publish(alias_job, alias_snap, temp)
            self.assertEqual((role / REGULAR).read_bytes(), original)

    def test_two_turn_keys_cannot_overwrite_one_session_filename(self):
        with tempfile.TemporaryDirectory() as temp:
            relative = "临时记忆/回合记录/s007/2026-12/r000012.md"
            turn = {"session_id": "s007", "origin": "main", "turn": 12,
                    "completed_at": "2026-12-01T10:00:00+08:00",
                    "user_text": "虚构面馆叫什么？", "assistant_text": "松桥面馆。"}
            publish(*task("turn", "first", 1, relative, turn), temp)
            second = {**turn, "assistant_text": "另一条虚构回复。"}
            with self.assertRaises(ValueError):
                publish(*task("turn", "second", 1, relative, second, job_id="second"), temp)
            self.assertIn(turn["assistant_text"], (Path(temp) / "角色资料" / ROLE / relative).read_text("utf-8"))
