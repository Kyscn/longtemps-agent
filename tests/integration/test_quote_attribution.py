from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from persona_memory.app.common import change
from persona_memory.app.demo import Story, context
from persona_memory.retrieval.query import build_query, prefetchable
from persona_memory.retrieval.material import serialize_public_item
from persona_memory.store.quote_recall import _passage, _quote_author


class QuoteAttributionTests(unittest.TestCase):
    literal = "我会用蓝丝带把空瓶系起来"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.story = Story(Path(temp.name))
        self.addCleanup(lambda: self.story.service.close())

    def record(self, sid, who, sentence, *, assistant_event=None, scope="栈桥营地"):
        ctx, ref = context(sid), sid + "/user"
        user, assistant = (sentence, "听到了。") if who == "user" else ("请说。", sentence)
        turn = self.story.append(ctx, ref, user, assistant)
        event = ref if who == "user" else assistant_event or ref + "-reply"
        source = {"speaker": who, "origin": "main", "user_id": "local-user", "session_id": sid,
                  "turn_ref": turn["turn_ref"], who + "_event_ref": event, "ref": event}
        witness = ref if who == "user" else turn["turn_ref"]
        memory = {"memory_id": sid, "role_id": "role-a", "status": "current", "storage": "active",
                  "kind": "event", "first_user_evidence_at": self.story.at.isoformat(), "event_date": None,
                  "importance": .6, "trait_matches": {}, "body": sentence, "source": source,
                  "evidence_refs": [witness], "attributes": [], "entities": [scope], "topics": []}
        service = self.story.service
        worker = service.context(self.story.worker, "maintenance.run")
        worker["request_hash"] = sid
        service.commit(worker, "seed-" + sid, service.snapshot(worker), [change("memories", sid, memory)])

    def ask(self, sid, text):
        return self.story.rpc("turn.prepare", context(sid), {"user_event_ref": sid+"/ask", "user_text": text,
                              "recent_public": [], "allow_direct_answer": True})

    def test_same_words_context_earliest_and_assistant_receipt(self):
        phrase = self.literal
        self.record("elsewhere", "user", f"在榆树林，我说：“{phrase}”。", scope="榆树林")
        self.story.at += timedelta(minutes=15)
        sentence = f"栈桥营地开会时，我提议：“{phrase}”。"
        self.record("author", "assistant", sentence)
        self.story.at += timedelta(minutes=10)
        self.record("repeat", "user", f"栈桥营地开会时，我也提议：“{phrase}”。")
        self.story.restart()
        q = f"在栈桥营地开会时，“{phrase}”是最早谁说的？"
        result = self.ask("new", q)
        item, = result["public_items"]
        self.assertIn(sentence, item["text"])
        self.assertEqual("assistant", item["speaker"])
        self.assertLessEqual(len(serialize_public_item(item).encode()), 600)
        self.story.rpc("turn.append", context("new"), {"user_event_ref": "new/ask", "user_text": q, "op_id":"finish",
            "completed_at":self.story.at.isoformat(), "assistant_event_ref":"new/reply", "assistant_message_id":"visible",
            "assistant_text":f"是我提议的，我当时说的是“{phrase}”。"})
        basis = self.story.rpc("reply.basis", self.story.worker, {"session":"new","message":"visible"})
        entry, = basis["items"]
        self.assertEqual(("author", "assistant", "author/user-reply"), (entry["target"],entry["speaker"],entry["ref"]))
        self.assertEqual(sentence, entry["quote"])
        self.assertEqual([], self.ask("ambiguous", f"在栈桥营地开会时，“{phrase}”是谁说的？")["public_items"])
        self.assertEqual([], self.ask("wrong-place", f"在盘山道旁开会时，“{phrase}”是谁说的？")["public_items"])

    def test_report_keeps_external_speaker_and_unknown_sources_stay_out(self):
        phrase = self.literal
        sentence = f"我听到修船师傅说：“{phrase}”。"
        self.record("reported", "user", sentence)
        query = f"谁最先说过「{phrase}」？"
        result = self.ask("ask", query)
        item, = result["public_items"]
        self.assertEqual("user", item["speaker"])
        self.assertIn(sentence, item["text"])
        missing = self.ask("missing", '谁最早说过"新芽长出三片叶子"？')
        self.assertEqual([], missing["public_items"])
        self.assertEqual([], self.ask("chat", f"我喜欢「{phrase}」这句话。")["public_items"])
        self.assertFalse(prefetchable(build_query("你给我编个故事，比如“停风了”最早是谁说的？")))
        self.assertFalse(prefetchable(build_query("我知道是谁说的“纸船靠岸”。")))

    def test_forgery_unverified_and_tied_first(self):
        quote = "侧门铜铃响了"
        q = f"“{quote}”这句话最早是谁写的？"
        self.record("forged", "assistant", f"我写过“{quote}”。", assistant_event="unrelated")
        self.record("fiction", "user", f"假设我写过“{quote}”。")
        self.assertEqual([], self.ask("unverified", q)["public_items"])
        self.record("tie1", "user", f"我先写下“{quote}”。")
        self.record("tie2", "assistant", f"我写过“{quote}”。")
        self.assertEqual([], self.ask("tie", q)["public_items"])

    def test_author_comes_from_speech_tag_not_pronoun_inside_quote(self):
        literal = self.literal
        cases = [
            ("assistant", f"过桥前，我给出的建议是「{literal}」。", "assistant"),
            ("assistant", f"轮到我发言，我会这样说：“{literal}”。", "assistant"),
            ("user", f"我作为队员亲口说的是「{literal}」。", "user"),
            ("assistant", f"你先前建议：「{literal}」。", "user"),
            ("user", f"我听见你亲口说「{literal}」。", "assistant"),
            ("user", f"我听到渡船上的乘客亲口说：「{literal}」。", "third_party"),
            ("assistant", f"「{literal}」，修伞师傅说。", "third_party"),
            ("user", f"管理员提醒，原话就是：「{literal}」。", "third_party"),
            ("user", literal + "。", "user"),
            ("assistant", f"我只是转述：「{literal}」。原作者不详。", None),
            ("user", f"墙上写着「{literal}」。", None),
            ("user", f"「{literal}」。", None),
        ]
        for speaker, text, expected in cases:
            with self.subTest(text=text):
                passage = _passage(text, literal)
                actual = _quote_author(text, passage, literal, speaker) if passage else None
                self.assertEqual(expected, actual)

    def test_later_identifiable_speaker_cannot_replace_an_unknown_first_author(self):
        phrase = self.literal
        self.record("old-note", "user", f"我转述：「{phrase}」。原作者不详。")
        self.story.at += timedelta(hours=1)
        self.record("later-reply", "assistant", f"我提议：「{phrase}」。")
        answer = self.ask("earliest", f"“{phrase}”最早是谁说的？")
        self.assertEqual([], answer["public_items"])
