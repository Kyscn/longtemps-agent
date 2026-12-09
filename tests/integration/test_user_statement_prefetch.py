import tempfile
import unittest
from pathlib import Path

from persona_memory.app.common import change
from persona_memory.app.demo import Story, context
from persona_memory.retrieval.api import build_query, prefetchable, serialize_public_item


class UserStatementPrefetchTests(unittest.TestCase):
    question = "我跟你说过一艘旧渡船，同时我还提过另一辆车，那是什么，叫什么名字"
    text = "好，你记住，一艘旧渡船名叫「远帆」。还有一辆旧电车名叫「南星」。"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.story = Story(Path(temp.name))
        self.addCleanup(lambda: self.story.service.close())

    def test_literal_personal_clue_and_factual_question_required(self):
        for q in (self.question, "我告诉过你那盏纸灯，它叫什么名字？", "我还说起旧电车，那是什么？",
                  "我还提过旧电车，它叫什么？", "我和你说过的那台录音机叫什么名字"):
            with self.subTest(q=q):
                self.assertTrue(prefetchable(build_query(q)))
        for q in ("我跟你说过旧渡船。", "邻居跟你说过旧渡船，叫什么名字？", "如果我跟你说过旧渡船，那是什么？",
                  "我跟你说过旧渡船，天气是什么？", "我还提过另一件事，那是什么？", "今天天气不错",
                  "我跟你说过旧渡船，它是什么颜色？", "我跟你说过旧渡船，帮我给它起名叫什么？"):
            with self.subTest(q=q):
                self.assertFalse(prefetchable(build_query(q, {"user_statement": {"clue": "旧渡船"}})))

    def test_same_utterance_sibling_prefetched_once_with_grounded_basis(self):
        self.story.append(context("earlier"), "old", self.text, "收到。")
        self.story.restart()
        ctx, ref = context("new"), "now"
        out = self.story.prepare(ctx, ref, self.question)
        item, = out["public_items"]
        self.assertEqual(item["speaker"], "user")
        self.assertIn("旧电车名叫「南星」", item["text"])
        from persona_memory.retrieval.material import prepared_wire
        wire=prepared_wire(out,self.question,ctx["session_id"])
        self.assertIn("南星",wire)
        self.assertEqual(out["budget"]["used_tokens"],len(wire.encode()))
        self.assertLessEqual(out["budget"]["used_tokens"], 600)
        tool = self.story.rpc("memory.query", ctx, {"user_event_ref": ref, "query": {}})
        self.assertEqual(tool["public_items"], [])
        self.assertEqual(tool["budget"], out["budget"])
        self.story.rpc("turn.append", ctx, {"op_id": "done", "user_event_ref": ref,
                       "user_text": self.question, "assistant_event_ref": "reply", "assistant_message_id": "visible",
                       "assistant_text": "那辆旧电车叫南星。", "completed_at": self.story.at.isoformat()})
        basis = self.story.rpc("reply.basis", self.story.worker, {"session": "new", "message": "visible"})
        entry, = basis["items"]
        self.assertEqual(entry["ref"], "old")
        self.story.rpc("reply.basis", self.story.worker, {"session":"new", "message":"visible",
                       "target":entry["target"], "action":"mute"})
        self.assertEqual(self.story.prepare(context("after-mute"), "later", self.question)["public_items"], [])

    def test_ambiguous_or_unrelated_origins_never_supply_the_companion(self):
        self.story.append(context("first"), "one", "你记住，一艘旧渡船名叫「远帆」。", "收到。")
        self.story.append(context("second"), "two", "你记住，一辆旧电车名叫「南星」。", "收到。")
        self.assertEqual(self.story.prepare(context("separate"), "separate", self.question)["public_items"], [])
        self.story.append(context("three"), "three", "你记住，一台彩灯名叫「琉璃」。还有一盏壁灯名叫「鸢尾」。"
                          "还有一盏顶灯名叫「晚潮」。", "收到。")
        q = "我跟你说过彩灯，还提过另一个，那是什么，叫什么？"
        self.assertEqual(self.story.prepare(context("ambiguous"), "ask", q)["public_items"], [])
        foreign = {**context("another-owner"), "user_id": "visitor"}
        self.assertEqual(self.story.prepare(foreign, "visitor", "我告诉过你旧渡船，它叫什么？")["public_items"], [])

    def test_assistant_memory_cannot_substitute_for_a_user_fact(self):
        self.story.append(context("source"), "old", self.text, "收到。")
        service = self.story.service
        row = next(r for r in service.store.records(self.story.worker, "memories").values() if "南星" in r["body"])
        worker = service.context(self.story.worker, "maintenance.run")
        worker["request_hash"] = "relabel-speaker"
        row["source"]["speaker"] = "assistant"
        service.commit(worker, "relabel-speaker", service.snapshot(worker), [change("memories", row["memory_id"], row)])
        self.assertEqual(self.story.prepare(context("speaker"), "current", self.question)["public_items"], [])

    def test_speaker_filter_applies_before_quota_only_for_questions_about_users_words(self):
        self.story.append(context("source"), "old", self.text, "收到了。")
        service = self.story.service
        ctx = service.context(context("later"), "turn.prepare")
        rows = list(service.store.records(ctx, "memories").values())
        trusted = next(m for m in rows if "远帆" in m["body"])
        other = next(m for m in rows if "南星" in m["body"])
        other["source"]["speaker"] = "assistant"
        worker = service.context(self.story.worker, "maintenance.run")
        worker["request_hash"] = "speaker-check"
        service.commit(worker, "speaker-check", service.snapshot(worker), [change("memories", other["memory_id"], other)])
        entities = ["旧电车", "旧渡船"]
        for question in ("那次我本人提过什么？", "我通常喜欢哪一种？", "我告诉你的那个叫什么？",
                         "我的出行习惯是什么？", "你还记得我偏爱什么吗？"):
            own = build_query(question, {"entities": entities})
            result = service.store.active_candidates(ctx, own, ctx["at"], limit_per_tier=1)
            self.assertEqual([trusted["memory_id"]], [r["memory"]["memory_id"] for r in result], question)
        for text in ("是我说过还是你说过？", "你跟我说过什么？", "我喜欢杏色，那你最喜欢哪种？",
                     "请解释“我平时喜欢拖延”是什么意思？"):
            query = build_query(text, {"entities": entities})
            self.assertNotIn("requires_user_witness", query)
            retrieved = service.store.active_candidates(ctx, query, ctx["at"])
            self.assertEqual({trusted["memory_id"], other["memory_id"]},
                             {r["memory"]["memory_id"] for r in retrieved})

    def test_muted_evidence_cannot_use_a_generic_candidate_slot(self):
        self.story.append(context("history-a"), "earlier", "你记住，一艘旧渡船名叫「远帆」。", "收到。")
        self.story.append(context("history-b"), "later", "你记住，一艘旧渡船名叫「临波」。", "收到。")
        service = self.story.service
        ctx = service.context(context("lookup"), "turn.prepare")
        spec = build_query("渡船叫什么？", {"entities": ["旧渡船"]})
        candidates = service.store.active_candidates(ctx, spec, ctx["at"])
        self.assertEqual(2, len(candidates))
        first, second = [r["memory"] for r in candidates]
        worker = service.context(self.story.worker, "maintenance.run")
        worker["request_hash"] = "mute-first-source"
        service.commit(worker, "mute-first-source", service.snapshot(worker), [
            change("feedback", "mute-source", {"user_id": "local-user", "target": first["evidence_refs"][0], "mute": True})])
        eligible = service.store.active_candidates(ctx, spec, ctx["at"], limit_per_tier=1)
        self.assertEqual([second["memory_id"]], [r["memory"]["memory_id"] for r in eligible])
