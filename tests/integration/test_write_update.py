import json
from pathlib import Path
import tempfile
import unittest

from persona_memory.app.demo import Story, context, creation


class AmendmentTest(unittest.TestCase):
    def test_two_claims_in_previous_turn_sharing_field_cannot_be_silently_replaced(self):
        first = "甲店的交货日期定在九月一日。乙店的交货日期定在九月三日。"
        amendment = "刚才的交货日期改成九月五日。"
        with tempfile.TemporaryDirectory() as tmp:
            story = Story(Path(tmp))
            try:
                story.append(context("order",1),"order/1",first,"收到。")
                old = [creation("order/1",quote,"event",quote,[(owner,"delivery_date",value)])
                       for quote,owner,value in [("甲店的交货日期定在九月一日。","甲店","九月一日"),
                                                  ("乙店的交货日期定在九月三日。","乙店","九月三日")]]
                story.complete(story.job("extract"),{"proposals":old})
                story.append(context("order",2),"order/2",amendment,"收到。")
                job = story.job("extract")
                prior = json.loads(job["messages"][1]["content"])["candidates"]
                self.assertEqual([r["update_field"] for r in prior],["交货日期","交货日期"])
                invalid=[]
                for target in prior:
                    row = creation("order/2",amendment,"event",amendment,[("甲店","delivery_date","九月五日")])
                    row.update(action="correct",target_id=target["memory_id"],expected_revision=target["revision"])
                    invalid.append(row)
                receipt=story.complete(job,{"proposals":invalid})
                self.assertEqual((2,"semantic_rejected"),(receipt["rejected_proposals"],receipt["validation_kind"]))
                stored=story.service.store.records(story.worker,"memories")
                self.assertEqual({r["attributes"][0]["value"] for r in stored.values()},{"九月一日","九月三日"})
            finally:
                story.service.close()

    def test_update_after_prior_commit_uses_one_versioned_authorized_target(self):
        initial = "银杉站的开课日期定在七月三日。"
        amended = "刚才的开课日期改成七月六日。"
        with tempfile.TemporaryDirectory() as tmp:
            story = Story(Path(tmp))
            try:
                story.append(context("class",1),"class/1",initial,"收到。")
                story.append(context("class",2),"class/2",amended,"收到。")
                first = story.job("extract")
                self.assertEqual(first["source_refs"],["class/1"])
                old = creation("class/1",initial,"event",initial,[("银杉站","date","七月三日")])
                story.complete(first,{"proposals":[old]})
                job = story.job("extract")
                self.assertEqual(job["source_refs"],["class/2"])
                candidate, = json.loads(job["messages"][1]["content"])["candidates"]
                self.assertEqual(candidate["update_field"],"开课日期")
                new = creation("class/2",amended,"event",amended,[("银杉站","date","七月六日")])
                correction=dict(new,action="correct",target_id=candidate["memory_id"],expected_revision=candidate["revision"])
                receipt=story.complete(job,{"proposals":[new,correction]})
                self.assertEqual(1,receipt["rejected_proposals"])
                rows = [r for r in story.service.store.records(story.worker,"memories").values()
                        if r.get("status") == "current"]
                self.assertEqual([(r["memory_id"],r["attributes"][0]["value"]) for r in rows],
                                 [(candidate["memory_id"],"七月六日")])
                self.assertGreater(rows[0]["revision"],candidate["revision"])
            finally:
                story.service.close()
