import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.app.demo import Story, context, creation, HABIT


class ReflectionTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.story = Story(Path(tmp.name))
        self.addCleanup(self.story.service.close)
        self.store = self.story.service.store
        self.parent = dict(context("panel"), project_id="harbor", project_name="港口笔记")
        self.story.prepare(self.parent, "panel/1", "进入彩蛋模式。")
        self.egg = self.story.rpc("session.transition", self.parent, {
            "op_id":"enter", "user_event_ref":"panel/1", "intent":"enter_egg", "target_hint":None,
        })["egg_session_id"]

    def extract(self):
        source = dict(context("source"), project_id="harbor", project_name="港口笔记")
        ref = "source/1"
        quote = "北岸展厅的编号是青瓦。"
        self.story.append(source, ref, quote, "只有助手说过的字串。")
        self.story.extract("source", [creation(ref, quote, "fact", quote,
                            [("北岸展厅","venue_code","青瓦")], entities=["北岸展厅"])])
        return next(iter(self.store.records(source, "memories").items()))

    def ask(self, sequence, question):
        ctx = context(self.egg, sequence, "egg")
        ref = self.egg + "/" + str(sequence)
        messages = self.story.prepare(ctx, ref, question)["egg_job"]["messages"]
        self.messages = messages
        return ctx, ref, [r["content"] for r in messages if r["source"] == "reflection_note"]

    def put(self, collection, key, value, op):
        ctx = self.story.worker
        self.store.commit(ctx, {"op_id":op, "expected_epoch":self.store.role_snapshot(ctx)["epoch"],
            "changes":[{"collection":collection,"key":key,"operation":"upsert","value":value}]})

    def test_observation_is_concrete_scoped_and_rechecked_after_withdrawal(self):
        mid, row = self.extract()
        notes = self.store.records(self.story.worker, "subconscious")
        note = next(n for n in notes.values() if n.get("kind") == "reflection")
        self.assertIn("北岸展厅的编号是青瓦", note["text"])
        self.assertEqual(note["observations"][0]["refs"], ["source/1"])
        worker = self.story.job("profile", profile_kind="subconscious")
        self.assertNotIn("青瓦", json.dumps(worker["messages"],ensure_ascii=False))
        self.assertEqual(self.ask(1, "给我编一个整理记忆时注意到了什么的故事。")[2], [])
        ctx, ref, materials = self.ask(2, "你最近整理记忆时注意到了什么？")
        self.assertEqual(len(materials), 1)
        self.assertIn("港口笔记", materials[0])
        self.assertIn("青瓦", materials[0])
        self.assertNotIn("只有助手说过", materials[0])
        self.assertIn("没有足够的重复反馈", materials[0])
        self.story.append(ctx, ref, "你最近整理记忆时注意到了什么？", "青瓦是展厅编号。")
        self.put("memories", mid, {**row, "status":"revoked"}, "revoke-test")
        _, _, again = self.ask(3, "为什么？")
        self.assertNotIn("青瓦", str(again))
        self.assertNotIn("青瓦", str(self.messages))
        self.assertIn("没有仍可由主线证据核实", str(again))

    def test_legacy_notes_use_current_active_evidence_and_habit_uses_two_real_feedback_turns(self):
        mid, row = self.extract()
        notes = self.store.records(self.story.worker, "subconscious")
        key,note = next((k,n) for k,n in notes.items() if n.get("kind")=="reflection")
        old = {k:v for k,v in note.items() if k not in ("observations","method_text")}
        old["text"] = "旧模板或自由编出的字句。"
        self.put("subconscious", key, old, "legacy-format")
        _, _, content = self.ask(1,"最近整理了什么？")
        self.assertIn("青瓦", str(content))
        self.assertNotIn("自由编出", str(content))
        self.put("memories", mid, {**row,"storage":"archived"}, "archive-test")
        self.assertNotIn("青瓦", str(self.ask(2,"最近整理了什么？")[2]))
        self.story.learn()
        statement, = self.ask(3,"看看你的整理记录。")[2]
        self.assertIn(HABIT, statement)
        self.assertIn("不同主线回合", statement)
        self.assertNotIn("青瓦", statement)
        public = self.story.prepare(context("new-chat"),"new-chat/1","你怎么讲比较好？")
        self.assertIn(HABIT, public["profile_text"])
        self.assertNotIn("整理依据", public["profile_text"])

    def test_unverified_addition_to_a_worker_summary_is_never_published_as_a_fact(self):
        quote = "我把北岸展厅的编号定为青瓦。"
        source = context("code")
        self.story.append(source, "code/1", quote, "助手提过秘密纸船。")
        self.story.extract("code", [creation("code/1", quote, "fact",
                           "用户和助手乘秘密纸船一起看过星星。", [("北岸展厅","venue_code","青瓦")],
                           entities=["北岸展厅"])])
        _, _, notes = self.ask(1, "最近整理了些什么？")
        self.assertIn("北岸展厅", str(notes))
        self.assertIn("编号是「青瓦」", str(notes))
        self.assertNotIn("秘密纸船", str(notes))
