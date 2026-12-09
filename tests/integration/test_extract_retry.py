import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.demo import Story, context, creation


class ExtractRetryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.story = Story(Path(temp.name))
        self.addCleanup(lambda: self.story.service.close())

    def source(self, n, text):
        ref = f"desk/{n}"
        self.story.append(context("desk", n), ref, text, "收到。")
        return ref

    def claim(self, **kwargs):
        return self.story.rpc("job.prepare", self.story.worker,
                              {"purpose":"extract", "reason":"auto", **kwargs})["job"]

    def fail(self, job, ordinal, **kwargs):
        p = {"op_id":f"report-{job['job_id']}-{ordinal}", "job_id":job["job_id"],
             "attempt":ordinal, "code":"INVALID_JSON", "diagnostic":"需要完整 JSON", **kwargs}
        return self.story.rpc("job.validation_failed", self.story.worker, p)

    def status(self):
        return self.story.rpc("job.status", self.story.worker, {})

    def test_split_quarantine_and_manual_retry_preserve_other_turn_across_restart(self):
        invalid = self.source(1, "我今天整理了许多手稿。")
        phrase = "我把柜子标号写成了0053。"
        valid = self.source(2, phrase)
        proposal = creation(valid, phrase, "fact", phrase, [])
        job = self.claim()
        self.assertEqual(job["source_refs"], [invalid, valid])
        # A non-array is a retryable wire-format failure even before any row can be checked.
        self.story.complete(job, {"proposals":None}, error="invalid_input")
        self.assertEqual(self.status()["long_term"], 0)
        self.assertEqual(self.fail(job, 1)["state"], "retry")
        self.assertEqual(self.fail(job, 1)["state"], "retry")  # operation receipt replay
        self.story.restart()
        retry = self.claim()
        self.assertEqual((retry["validation_attempts"],retry["retry_diagnostic"]), (1,"需要完整 JSON"))
        self.assertEqual(self.fail(retry, 2)["state"], "split")
        one = self.claim()
        self.assertEqual(one["source_refs"], [invalid])
        self.fail(one, 1)
        self.assertEqual(self.fail(one, 2)["state"], "quarantined")
        two = self.claim()
        self.assertEqual(two["source_refs"], [valid])
        self.story.complete(two, {"proposals":[proposal]})
        self.story.restart()
        self.assertIsNone(self.claim())
        status = self.status()
        self.assertEqual([status[k] for k in ("total","processed","pending","failed","quarantined","long_term",
                                               "validation_failures")], [2,1,0,1,1,1,4])
        histories = [r for r in self.story.service.store.records(self.story.worker, "batches").values()
                     if r.get("kind") == "extract_failure"]
        self.assertTrue(all(len(r["fingerprint"]) == 64 and r["diagnostic"] for r in histories))
        manual = self.claim(reason="manual", retry_run="button-1")
        self.assertEqual(manual["source_refs"], [invalid])
        self.fail(manual, 1)
        self.fail(manual, 2)
        self.assertIsNone(self.claim(reason="manual", retry_run="button-1"))
        second = self.claim(reason="manual", retry_run="button-2")
        self.story.complete(second, {"proposals":[]})
        self.assertEqual((self.status()["processed"], self.status()["quarantined"]), (2,0))

    def test_upgraded_protocol_releases_only_unfinished_source_and_resets_budget(self):
        ref = self.source(1, "我比较偏爱安静的书房。")
        first = self.claim()
        self.fail(first, 1)
        self.fail(first, 2)
        self.assertIsNone(self.claim())
        with patch("persona_memory.app.extract_retry.fingerprint", return_value="b"*64):
            self.assertEqual(self.status()["pending"], 1)
            after = self.claim()
            self.assertEqual(after["source_refs"], [ref])
            self.assertEqual(after.get("validation_attempts", 0), 0)
            self.assertEqual(self.fail(after, 1)["state"], "retry")

    def test_stale_or_foreign_worker_cannot_consume_a_validation_attempt(self):
        self.source(1, "我昨晚绘制了平面图。")
        job = self.claim()
        notice = {"op_id":"report-stale", "attempt":1, "code":"INVALID_JSON", "diagnostic":"JSON",
                  "job_id":job["job_id"]}
        self.story.rpc("job.validation_failed", context("other", origin="worker"), notice, error="denied")
        self.source(2, "我今天看了花展。")
        self.story.rpc("job.validation_failed", self.story.worker, notice, error="conflict")
        self.assertEqual(self.status()["validation_failures"], 0)
