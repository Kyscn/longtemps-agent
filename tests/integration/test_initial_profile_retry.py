"""Exercise initial manuscript edits and pending tasks through the normal worker RPC."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.demo import Story
from persona_memory.persona.growth import TASKS


class InitialProfileRetryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.story = Story(Path(folder.name))
        self.addCleanup(lambda: self.story.service.close())
        self.story.rpc("job.prepare", self.story.worker, {"purpose": "profile"})
        self.manuscript = self.story.role_dir / "人设/初始设定/初始人设.md"
        self.short = self.story.role_dir / "人设/当前版本/短人设.md"
        self.first = "我叫夏枝。经常留心路边的野花。"
        self.second = "我叫紫槐。喜欢比较树叶的形状。"
        self.manuscript.write_text(self.first, encoding="utf-8")

    def publish(self, job, content):
        self.story.complete(job, {"fields": {"text": content, "directions": []},
                                  "evidence_refs": job["source_refs"]})
        self.story.maintain()
        self.assertIn(content, self.short.read_text(encoding="utf-8"))

    def test_retry_reissues_registered_task_with_new_instructions(self):
        with patch.dict(TASKS, initial="旧提示，仅用于虚构回归。"):
            old = self.story.job("profile")
        self.story.restart()
        retried = self.story.job("profile")
        self.assertEqual(old["job_id"], retried["job_id"])
        self.assertNotEqual(old["messages"][0], retried["messages"][0])
        self.story.complete(retried, {"fields": {}, "evidence_refs": []}, error="invalid_input")
        self.publish(retried, self.first)

    def test_completed_legacy_abstention_is_recovered_and_pending_policy_is_not_reissued(self):
        job = self.story.job("profile")
        # The previous version recorded an empty proposal as complete without publishing any policy.
        empty = {"changes": [], "export_keys": [], "preconditions": [], "evidence_refs": []}
        with patch("persona_memory.persona.api.publish_profile", return_value=empty):
            self.story.complete(job, {"fields": {}, "evidence_refs": []})
        self.story.restart()
        self.publish(self.story.job("profile"), self.first)
        self.manuscript.write_text(self.second, encoding="utf-8")
        edited = self.story.job("profile")
        self.story.complete(edited, {"fields": {"text": self.second, "directions": []},
                                     "evidence_refs": edited["source_refs"]})
        self.assertIsNone(self.story.rpc("job.prepare", self.story.worker, {"purpose":"profile"})["job"])
        self.story.maintain()
        self.assertIn(self.second, self.short.read_text(encoding="utf-8"))

    def test_edit_while_prepared_supersedes_job_and_previous_text_can_be_restored(self):
        original = self.story.job("profile")
        self.manuscript.write_text(self.second, encoding="utf-8")
        fresh = self.story.job("profile")
        self.assertNotEqual(original["job_id"], fresh["job_id"])
        self.assertNotIn(self.first, fresh["messages"][1]["content"])
        self.story.complete(original, {"fields":{"text":self.first, "directions":[]},
                                       "evidence_refs":original["source_refs"]}, error="conflict")
        self.publish(fresh, self.second)
        for text in (self.first, self.second):
            self.manuscript.write_text(text, encoding="utf-8")
            self.publish(self.story.job("profile"), text)
        self.assertIsNone(self.story.rpc("job.prepare", self.story.worker, {"purpose":"profile"})["job"])
