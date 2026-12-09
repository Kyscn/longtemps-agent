import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from persona_memory.app.demo import Story, context, creation


class ShortFieldReplyTest(unittest.TestCase):
    def test_only_answers_one_grounded_identifier_and_preserves_leading_zero(self):
        with ExitStack() as stack:
            folder = stack.enter_context(tempfile.TemporaryDirectory())
            s = Story(Path(folder))
            stack.callback(s.service.close)
            owner = "薄云邮局插件验收"
            quote = owner + "的编号定为「0721」。"
            author = dict(context("author"), project_id="source")
            s.append(author, "author/1", quote, "收到。")
            s.extract("author", [creation("author/1", quote, "fact", quote,
                      [(owner, "acceptance_number", "0721")], entities=[owner])])
            for i, (text, expected) in enumerate([
                ("你还记得我给薄云邮局插件验收定的编号吗？只报编号，不用查文件。", "0721"),
                ("只报编号，薄云邮局的验收编号是什么？", "0721"),
                ("薄云邮局的验收编号是什么？", "薄云邮局的验收编号是「0721」。"),
                ("薄云邮局的订单编号是什么？", None),
                ("薄云邮局的验收编号是什么？还有票色呢？", None),
                ("薄云邮局的验收编号是什么？请写成英文。", None),
            ]):
                turn = dict(context("new"+str(i)), project_id="other")
                result = s.rpc("turn.prepare", turn, {"user_event_ref":turn["session_id"]+"/1",
                    "user_text":text, "recent_public":[], "allow_direct_answer":True})
                self.assertEqual(result.get("exact_answer"), expected, text)
                if expected is None:
                    self.assertNotIn("verified_answer", result)
                else:
                    facts = result["verified_answer"]
                    self.assertEqual((facts["kind"], facts["status"], facts["value"]), ("identifier", "found", "0721"))
                    self.assertEqual(facts["strict"], expected == "0721")
                    self.assertIn("薄云邮局", facts["subject"])
                    self.assertIn("编号", facts["field"])
