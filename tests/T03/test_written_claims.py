import tempfile
import unittest
from pathlib import Path

from persona_memory.app.demo import Story, context, creation
from persona_memory.consolidation.api import ProposalError, interpret


class WrittenClaimTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.story = Story(Path(folder.name))
        self.addCleanup(lambda: self.story.service.close())
        self.ref = "archive/1"

    def register(self, text):
        self.story.append(context("archive"), self.ref, text, "收到。")
        return self.story.job("extract")

    def proposal(self, quote, body, value=None, polarity="affirmed", subject="user"):
        attributes = [(subject, "detail", value)] if value else []
        row = creation(self.ref, quote, "fact", body, attributes)
        if attributes:
            row["fields"]["attributes"][0]["polarity"] = polarity
        return {"proposals": [row]}

    def test_keep_exact_identifier_and_reject_cropped_quotes_or_rebound_values(self):
        line = "西柜的编号是0083，东柜的编号是Q-19。"
        job = self.register(line)
        for quote, body, value in ((line, "西柜编号是83。", None), (line, "西柜编号是0083。", "83"),
                                   ("83", "西柜编号是83。", "83"), (line, "西柜编号是Q-19。", "Q-19"),
                                   (line, "西柜编号是0093。", None), (line, "东柜的编号是R-19。", None)):
            with self.subTest(quote=quote, body=body, value=value), self.assertRaises(ProposalError):
                interpret(job, self.proposal(quote, body, value, subject="西柜"))
        valid = self.proposal(line, "西柜使用的编号为0083。", "0083", subject="西柜")
        self.story.complete(job, valid)
        record, = self.story.service.store.records(self.story.worker, "memories").values()
        self.assertEqual(record["attributes"][0]["value"], "0083")

    def test_polarity_is_checked_per_clause_even_when_quote_omits_the_negation(self):
        line = "我不喜欢薄荷，但是我特别喜欢桂花。"
        job = self.register(line)
        for quote, body, value, sign in (
                ("喜欢薄荷", "用户喜欢薄荷。", None, "affirmed"),
                (line, "用户偏爱薄荷。", "薄荷", "denied"),
                (line, "用户偏爱桂花。", "桂花", "denied"),
                (line, "用户不喜欢桂花。", None, "affirmed"),
                (line, "用户不喜欢薄荷。", "薄荷", "affirmed")):
            with self.subTest(quote=quote, body=body, value=value), self.assertRaises(ProposalError):
                interpret(job, self.proposal(quote, body, value, sign))
        for body, value, sign in (("用户讨厌薄荷。", "薄荷", "denied"), ("用户偏爱桂花。", "桂花", "affirmed")):
            self.assertTrue(interpret(job, self.proposal(line, body, value, sign))["proposals"])

    def test_only_verified_sibling_survives_sqlite_restart(self):
        line = "标记在第三排，门牌号是075。"
        job = self.register(line)
        good = self.proposal(line, "标记位于第三排。")
        bad = self.proposal(line, "门牌号是75。")
        mixed = {"proposals": good["proposals"] + bad["proposals"]}
        receipt=self.story.complete(job,mixed)
        self.assertEqual(1,receipt["rejected_proposals"])
        self.story.restart()
        self.assertEqual(["标记位于第三排。"],[m["body"] for m in self.story.service.store.records(self.story.worker,"memories").values()])
        with self.assertRaises(ProposalError):
            interpret(job, self.proposal(line, "标记位于第五排。"))

    def test_alphabetic_identifier_is_bound_even_without_extracted_attributes(self):
        line = "这批柜门的代号是 LARCH。"
        job = self.register(line)
        for body in ("这批柜门的代号是 MAPLE。", "MAPLE 用作代号。"):
            with self.subTest(body=body), self.assertRaises(ProposalError):
                interpret(job, self.proposal(line, body))
        with self.assertRaises(ProposalError):
            interpret(job, self.proposal(line, line, "LAR"))
        self.story.complete(job, self.proposal(line, "柜门代号为 LARCH。"))
        saved, = self.story.service.store.records(self.story.worker, "memories").values()
        self.assertIn("LARCH", saved["body"])

    def test_two_independent_negated_actions_cannot_be_summarized_as_positive(self):
        line = "我不喝红茶也不吃花生。"
        job = self.register(line)
        for body in ("用户喝红茶。", "用户吃花生。"):
            with self.subTest(body=body), self.assertRaises(ProposalError):
                interpret(job, self.proposal(line, body))
        self.assertTrue(interpret(job, self.proposal(line, "用户不吃花生。"))["proposals"])
