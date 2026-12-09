import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.common import change
from persona_memory.app.demo import Story, context
from persona_memory.app.explicit_memory import names


class ExplicitMemoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.story = Story(Path(temp.name))
        self.addCleanup(lambda: self.story.service.close())
        self.ctx = context("spring")
        self.text = "好，你记住，有一只可爱的小猫咪，叫做“咕噜”。还有一只可爱的小狗狗，叫做“呼呼”"
        self.ref = "spring/1"

    def prepare(self, ctx, ref, text):
        return self.story.rpc("turn.prepare", ctx, {"user_event_ref":ref,"user_text":text,
                                                    "recent_public":[],"allow_direct_answer":True})

    def status(self):
        return self.story.rpc("job.status", self.story.worker, {})

    def test_completed_request_writes_both_items_once_and_reports_only_committed_facts(self):
        before = self.prepare(self.ctx,self.ref,self.text)
        self.assertIn("还没确认", before["verified_answer"]["content"])
        self.assertEqual(0, self.status()["long_term"])
        self.story.append(self.ctx,self.ref,self.text,"后台还在整理。")
        repeated = self.story.append(self.ctx,self.ref,self.text,"后台还在整理。")
        self.assertTrue(repeated["duplicate"])
        self.story.restart()
        self.story.maintain()
        self.assertEqual((2,1,0), tuple(self.status()[k] for k in ("long_term","linked_rounds","pending")))
        rows = self.story.service.store.records(self.story.worker, "memories")
        self.assertEqual({("小猫咪","咕噜"),("小狗狗","呼呼")}, {
            (a["subject"],a["value"]) for row in rows.values() for a in row["attributes"]
            if a["evidence"]==self.ref and a["key"]=="name" and row["body"] in self.text})
        check = self.prepare(context("spring",2),"spring/2","你记下没有")
        self.assertIn("小猫咪叫咕噜，小狗狗叫呼呼",check["verified_answer"]["content"])
        other = self.prepare(context("different"),"different/1","你记下没有")
        self.assertNotIn("咕噜",other["verified_answer"]["content"])

    def test_old_pending_request_is_recovered_even_behind_an_unaccepted_batch(self):
        self.story.append(self.ctx,self.ref,"我喜欢慢慢读书。","嗯。")
        stale = self.story.job("extract")
        text = "请帮我记住：一艘小船名叫「晴川」，还有一辆电车叫做夜航。"
        with patch("persona_memory.app.explicit_memory.settle"):
            self.story.append(context("spring",2),"spring/2",text,"收到。")
        self.assertEqual(2,self.status()["pending"])
        self.story.restart()
        picked = self.story.job("extract")
        self.assertEqual([self.ref],picked["source_refs"])
        self.story.complete(stale,{"proposals":[]},error="conflict")
        self.story.complete(picked,{"proposals":[]})
        self.assertEqual(2,self.status()["long_term"])
        self.assertEqual(0,self.status()["pending"])
        self.assertIsNone(self.story.rpc("job.prepare",self.story.worker,{"purpose":"extract"})["job"])

    def test_no_receipt_for_an_ordinary_question_and_no_write_from_incomplete_or_reported_statements(self):
        for text in ("它叫做松枝。", "记住，如果小船叫做晴川，谁来掌舵？", "请记住，他说小船叫做远帆。",
                     "记住，小船不叫石榴。", "记住，猫叫的时候要关门。", "记住，彩灯名叫初雪。请你把灯关上。",
                     "不要记住小船叫做春潮。","记住，谁名叫南星？", "记住，猫名叫青杏和鹦鹉名叫山姜。",
                     "记住，据传妈妈的猫名叫跳跳。","记住，台本里猫名叫跳跳。","记住，虚构的小猫名叫跳跳。",
                     "记住，建议小猫叫做跳跳。","记住，妈妈转告小猫名叫跳跳。"):
            self.assertFalse(names(text),text)
        self.assertEqual([("妈妈的猫","雨燕","妈妈的猫名叫雨燕")],names("记住，妈妈的猫名叫雨燕。"))
        result = self.prepare(self.ctx,self.ref,"请你讲个故事。")
        self.assertNotIn("verified_answer",result)
        self.story.append(self.ctx,self.ref,"请你讲个故事。","小船名叫松枝。")
        self.assertEqual(0,self.status()["long_term"])
        other = self.prepare(context("spring",2),"spring/2","你记住了吗？")
        self.assertNotIn("松枝",other["verified_answer"]["content"])
        mixed = self.prepare(context("new"),"new/1","记住，我喜欢暖色。同时请给我画一盏灯。")
        self.assertNotIn("verified_answer",mixed)
        self.assertIn("尚无",mixed["memory_write_status"])

    def test_a_muted_item_is_not_read_back_in_a_confirmation(self):
        self.story.append(self.ctx,self.ref,self.text,"收到。")
        rows = self.story.service.store.records(self.story.worker, "memories")
        mid = next(m["memory_id"] for m in rows.values() if m["attributes"][0]["value"]=="咕噜")
        c = self.story.service.context(self.story.worker,"maintenance.run")
        c["request_hash"] = "feedback-test"
        self.story.service.commit(c,"mute-test",self.story.service.snapshot(c),[
            change("feedback","mute-test",{"user_id":"local-user","target":mid,"mute":True})])
        result = self.prepare(context("spring",2),"spring/2","你记下没有")["verified_answer"]["content"]
        self.assertNotIn("咕噜",result)
        self.assertNotIn("都已经",result)
