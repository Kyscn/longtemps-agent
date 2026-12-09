"""Authorized deep jobs, replay, and the two independent per-turn limits via JSON RPC."""

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from persona_memory.app.demo import Story, context, creation


GROUPS = ("甲组", "乙组", "丙组", "丁组", "戊组", "己组", "庚组", "辛组", "壬组", "癸组", "子组")
PRIVATE = "PRIVATE_ON_GOLD_TICKET"
UNRELATED = "PRIVATE_ON_COPPER_TICKET"


def materials(job):
    return [m for m in job["messages"] if m["source"] != "current_user"]


def counted_bytes(message):
    # The default service estimator counts UTF-8 bytes in the material's wire representation.
    if message["source"] == "scoped_archive":
        text = "[scoped_archive]\n" + message["content"]
    else:
        text = json.dumps({"text": message["content"], "speaker": "user"},
                          ensure_ascii=False, separators=(",", ":")) + "\n"
    return len(text.encode("utf-8"))


class DeepBudgetTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.story = Story(Path(directory.name))
        self.addCleanup(self.story.service.close)

    def populate(self, padding=0, one_extra_byte=False):
        story = self.story
        proposals = []
        # Two similarly tagged memories from different real user events. Only the gold ticket is authorized.
        for i, (ticket, badge, marker) in enumerate((
            ("金色票根", "海蓝", PRIVATE), ("铜色票根", "暗红", UNRELATED)), 1):
            ref = f"visits/{i}"
            quote = f"我留了{ticket}。甲组的旧徽章写着{badge}，票根编号是{marker}。"
            if i == 1:
                # This fixture targets serialized byte limits and remains an ordinary short utterance.
                triples,remainder=divmod(padding,3)
                quote += "字" * triples + "A" * remainder
            story.append(context("visits", i), ref, quote, "记下了。")
            proposals.append(creation(ref, quote, "event", quote, [("exhibit", "badge", badge)],
                                      entities=["甲组"], importance=.2))
        story.extract("visits", proposals)
        story.at += timedelta(days=90)
        ref = "new-exhibits/1"
        lines, atoms = [], []
        self.values = {}
        for i, group in enumerate(GROUPS):
            badge = group + "签" + ("X" if one_extra_byte and i == 1 else "")
            self.values[group] = badge
            line = f"{group}的新徽章写着{badge}。"
            lines.append(line)
            atoms.append(creation(ref, line, "fact", line, [("exhibit", "badge", badge)],
                                  entities=[group], importance=.2))
        story.append(context("new-exhibits"), ref, "".join(lines), "记下了。")
        story.extract("new-exhibits", atoms)
        self.assertEqual(story.maintain()["moved"], 2)

    def authorize(self, sid):
        c, ref = context(sid), sid + "/1"
        text = "请深度回忆那次金色票根的经历，当时记了什么？"
        self.story.prepare(c, ref, text)
        self.story.rpc("recall.prepare", c, {"user_event_ref": ref, "query": {}}, error="denied")
        state = self.story.rpc("session.transition", c, {"op_id": "bind-" + sid, "intent": "recall_once",
                               "user_event_ref": ref, "target_hint": "金色票根"})
        self.assertEqual(state["state"], "recall_once")
        return c, ref

    def query(self, binding, group):
        c, ref = binding
        job = self.story.rpc("recall.prepare", c, {"user_event_ref": ref,
                             "query": {"entities": [group], "intent": "exact", "asked_key": "badge"}})["job"]
        self.assertNotIn(UNRELATED, json.dumps(job, ensure_ascii=False))
        return job

    def test_retried_mixed_job_uses_two_slots_once_and_new_queries_share_six_slots(self):
        self.populate()
        bound = self.authorize("six-items")
        first = self.query(bound, "甲组")
        self.assertEqual({m["source"] for m in materials(first)}, {"approved_context", "scoped_archive"})
        self.assertEqual(set(first["public_answers"]), {"海蓝", "甲组签"})
        self.assertIn(PRIVATE, next(m["content"] for m in materials(first) if m["source"] == "scoped_archive"))
        self.assertEqual(first, self.query(bound, "甲组"))
        delivered = materials(first)
        for group in ("乙组", "丙组", "丁组", "戊组"):
            job = self.query(bound, group)
            self.assertEqual(job["public_answers"], [self.values[group]])
            delivered.extend(materials(job))
        self.assertEqual(len({m["source_ref"] for m in delivered}), 6)
        self.assertLess(sum(map(counted_bytes, delivered)), 900)
        self.assertEqual(materials(self.query(bound, "己组")), [])
        self.assertEqual(self.query(bound, "甲组"), first)
        fresh = self.authorize("fresh-items")
        self.assertEqual(self.query(fresh, "己组")["public_answers"], [self.values["己组"]])

    def test_queries_share_900_bytes_including_full_archive_and_retry_has_no_second_charge(self):
        # The first mixed job costs 859. The next two independently eligible replies cost 42 and 41.
        self.populate(padding=704, one_extra_byte=True)
        bound = self.authorize("token-limit")
        first = self.query(bound, "甲组")
        first_cost = sum(map(counted_bytes, materials(first)))
        self.assertEqual(len(materials(first)), 2)
        self.assertEqual(first_cost, 859)
        self.assertEqual(self.query(bound, "甲组"), first)
        self.assertEqual(materials(self.query(bound, "乙组")), [])
        short = self.query(bound, "丙组")
        self.assertEqual(short["public_answers"], [self.values["丙组"]])
        self.assertEqual(first_cost + sum(map(counted_bytes, materials(short))), 900)
        self.assertEqual(materials(self.query(bound, "丁组")), [])
        fresh = self.authorize("fresh-tokens")
        large = self.query(fresh, "乙组")
        self.assertEqual(large["public_answers"], [self.values["乙组"]])
        self.assertEqual(first_cost + sum(map(counted_bytes, materials(large))), 901)


if __name__ == "__main__":
    unittest.main()
