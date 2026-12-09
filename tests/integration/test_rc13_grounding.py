from contextlib import ExitStack, closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from persona_memory.app.demo import Story, context, creation
from persona_memory.consolidation import ProposalError, interpret, prepare
from persona_memory.consolidation.sources import _time_window
from persona_memory.retrieval.material import render, serialize_public_item


class ProjectionAndWrites(unittest.TestCase):
    def test_attribute_only_projection_keeps_its_owner_and_polarity(self):
        for key, value, polarity, expected in [
                ("drink", "燕麦奶", "affirmed", "阿遥"),
                ("preference", "咸茶", "denied", "阿遥的偏好不是"),
                ("flavor", "甜", "affirmed", "阿遥的口味是")]:
            a = dict(subject="阿遥", key=key, value=value, polarity=polarity, evidence="story/1")
            m = {"body": value+"。", "attributes": [a], "source": {"speaker": "user"}}
            for keys in ([key], ["body"], ["body", key]):
                item, covered = render(m, {"grade": 1, "field_keys": keys, "public_attributes": [a]}, {}, [])
                self.assertIn(expected, item["text"])
                self.assertIn(value, item["text"])
                self.assertIn(key, covered)
                self.assertLessEqual(len(serialize_public_item(item).encode()), 600)
            self.assertEqual(render(m, {"grade": 1, "field_keys": ["body"], "public_attributes": []}, {}, []), (None, []))
        for placeholder in ("user", "我", "meal", "dish:current"):
            item, _ = render({"attributes": [dict(a, subject=placeholder)]}, {"grade": 1, "field_keys": ["flavor"]}, {}, [])
            self.assertNotIn(placeholder+"的", item["text"])

    def test_relative_dates_are_grounded_and_never_come_from_the_clock_alone(self):
        at = datetime.fromisoformat("2026-12-02T22:15:00+08:00")
        for offset, words in ((0, ("今晚", "今早", "今晨", "今日", "今儿")),
                              (-1, ("昨晚", "昨夜", "昨儿")), (1, ("明早", "明晚", "明儿"))):
            for word in words:
                expected = (at.date() + timedelta(days=offset)).isoformat()
                self.assertEqual(_time_window(word+"出门。", at)["from_inclusive"][:10], expected)
        case = json.loads((Path(__file__).parents[1] / "T03/noodle.json").read_bytes())
        source = case["batch"]["writable_turns"][0]
        for text in ("晚饭吃得好饱。", "如果今晚晚饭吃得好饱。", "今晚晚饭吃得好饱吗？"):
            source.update(text=text, at=at.isoformat())
            job = prepare(case["batch"], [], case["policy"])
            row = creation(source["ref"], text, "event", text, [], event_date=at.date().isoformat())
            with self.subTest(text=text):
                parsed=interpret(job, {"proposals": [row]}, independent_creates=True)
                if text=="晚饭吃得好饱。":
                    self.assertIsNone(parsed["proposals"][0]["fields"]["event_date"])
                    self.assertEqual(text,parsed["proposals"][0]["fields"]["body"])
                    self.assertTrue(parsed["downgrades"])
                else:
                    self.assertEqual([],parsed["proposals"])
                    self.assertEqual("semantic_rejected",parsed["rejected_proposals"][0]["category"])

    def test_service_commits_one_grounded_statement_and_audits_two_rejected_siblings(self):
        with ExitStack() as stack:
            story = Story(Path(stack.enter_context(TemporaryDirectory())))
            stack.callback(story.service.close)
            story.at = datetime.fromisoformat("2026-12-02T22:15:00+08:00")
            c, ref = context("evening"), "evening/1"
            text = "我要睡觉了，今晚晚饭吃得好饱"
            story.append(c, ref, text, "好。")
            good = creation(ref, text, "event", "今晚晚饭吃得好饱", [])
            foreign = creation("elsewhere/2", "未授权", "fact", "未授权", [])
            candidate = creation("candidates[0]", "另一物品", "fact", "另一物品", [])
            job = story.job("extract", source_session_id=c["session_id"])
            output = {"proposals": [foreign, good, candidate]}
            self.assertEqual(story.complete(job, output)["state"], "complete")
            self.assertEqual(story.complete(job, output)["state"], "complete")
            with closing(sqlite3.connect(story.database)) as db:
                def values(coll):
                    return [json.loads(r[0]) for r in db.execute("select v.value from heads h join versions v "
                        "using(role,collection,key,revision) where h.collection=? and not h.retired", (coll,))]
                memories = values("memories")
                self.assertEqual([(m["body"], m["event_date"]) for m in memories], [("今晚晚饭吃得好饱", "2026-12-02")])
                validated = next(b["validated"] for b in values("batches") if b.get("kind") == "proposal_audit")
                self.assertEqual([v["index"] for v in validated["rejected_proposals"]], [0, 2])
                self.assertEqual(len(validated["proposals"]), 1)
