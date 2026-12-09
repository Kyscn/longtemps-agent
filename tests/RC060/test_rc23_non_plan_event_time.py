"""Regression tests for surplus timestamps on ordinary cards."""
import json
import tempfile
import unittest
from pathlib import Path

from persona_memory.app.demo import Story, context, creation
from persona_memory.consolidation.api import ProposalError, interpret
from persona_memory.consolidation.fields import validate_fields
from persona_memory.consolidation.projection import SchemaError


class NonPlanEventTime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.story = Story(Path(tmp.name))
        self.addCleanup(self.story.service.close)
        self.at = self.story.at.isoformat()
        self.day = self.story.at.date().isoformat()

    def proposal(self, words, **fields):
        session = context("daily")
        self.story.prepare(session, "utterance", words)
        self.story.append(session, "utterance", words, "知道了。")
        job = self.story.job("extract", source_session_id="daily")
        fields.setdefault("event_time", self.at)
        row = creation("utterance", words, "event", words, [], **fields)
        return job, row

    def commit(self, job, row, expected_notes):
        db = self.story.service.store._db
        def counter():
            item = db.execute("SELECT count FROM runtime_telemetry WHERE role=? AND metric_key='validator_downgrades'",
                              (self.story.worker["role_id"],)).fetchone()
            return item[0] if item else 0
        before = counter()
        reply = {"proposals": [row]}
        result = self.story.complete(job, reply)
        self.assertEqual(0, result["rejected_proposals"])
        self.assertEqual(len(expected_notes), result["validator_downgrades"])
        self.assertEqual(before + len(expected_notes), counter())
        self.assertEqual(result, self.story.complete(job, reply))
        self.assertEqual(before + len(expected_notes), counter())
        audit = self.story.service.store.records(self.story.worker, "batches")["audit-" + job["job_id"]]["validated"]
        self.assertEqual(expected_notes, {(n["field"], n["reason"]) for n in audit["downgrades"]})
        card, = self.story.service.store.records(self.story.worker, "memories").values()
        self.assertNotIn("event_time", audit["proposals"][0]["fields"])
        self.assertIsNone(card.get("event_time"))
        return card

    def test_dated_event_committed_once(self):
        job, row = self.proposal("我今天收到了新书。", event_date=self.day)
        card = self.commit(job, row, {("event_time", "non_plan_event_time_dropped")})
        self.assertEqual(self.day, card["event_date"])

    def test_unsupported_date_and_clock_both_audited(self):
        job, row = self.proposal("我收到了新书。", event_date=self.day)
        card = self.commit(job, row, {("event_time", "non_plan_event_time_dropped"),
                                      ("plan_or_date", "time_not_established")})
        self.assertIsNone(card["event_date"])

    def test_unfaithful_body_does_not_get_date_recovery(self):
        job, row = self.proposal("我收到了新书。", event_date=self.day)
        row["fields"]["body"] = "我在邮局领了三本新书。"
        result = interpret(job, {"proposals": [row]}, independent_creates=True)
        self.assertFalse(result["proposals"])
        self.assertEqual("semantic_rejected", result["rejected_proposals"][0]["category"])

    def test_attribute_without_quote_still_rejected(self):
        job, row = self.proposal("我喜欢淡淡的柠檬香。")
        row["fields"]["attributes"] = [dict(subject="user", key="preference", value="喝柠檬水",
                                            polarity="affirmed", evidence="utterance")]
        result = interpret(job, {"proposals": [row]}, independent_creates=True)
        self.assertFalse(result["proposals"])
        self.assertEqual("unverified_quote", result["rejected_proposals"][0]["detail"])

    def test_other_owners_can_record_event_but_not_plan(self):
        job, row = self.proposal("我同事明天早上八点去出差。", owner_role="third_party", owner_name="同事")
        for role in ("third_party", "uncertain"):
            fields = {**row["fields"], "owner_role": role, "owner_name": "同事" if role=="third_party" else None}
            parsed = interpret(job, {"proposals": [{**row, "fields": fields}]})
            item, = parsed["proposals"]
            self.assertEqual(role, item["fields"]["owner_role"])
            self.assertNotIn("event_time", item["fields"])
            self.assertNotEqual("plan", item["fields"].get("entry_role"))
            for illegal in ({"entry_role": "plan"}, {"plan_state": "active"}):
                with self.subTest(role=role, illegal=illegal), self.assertRaisesRegex(ProposalError, "owner_role"):
                    interpret(job, {"proposals": [{**row, "fields": {**fields, **illegal}}]})

    def test_true_plan_requires_complete_fields(self):
        words = "我今天上午十点去取书。"
        job, row = self.proposal(words, entry_role="plan", plan_state="active", canonical_text=words, event_date=self.day)
        self.assertEqual("plan", interpret(job, {"proposals": [row]})["proposals"][0]["fields"]["entry_role"])
        for key in ("canonical_text", "plan_state", "event_time"):
            partial = {k:v for k,v in row["fields"].items() if k!=key}
            with self.subTest(key=key), self.assertRaisesRegex(ProposalError, "timed plan needs"):
                interpret(job, {"proposals": [{**row, "fields": partial}]})

    def test_updates_and_superseding_creates_cannot_strip_plan(self):
        job, row = self.proposal("我把今天上午九点取书改到今天上午十点取书。", event_date=self.day)
        old = {**row["fields"], "body":"今天上午九点取书", "canonical_text":"取书", "entry_role":"plan",
               "plan_state":"active", "event_time":self.day+"T09:00+08:00", "memory_id":"old", "revision":1}
        inp = json.loads(job["messages"][1]["content"])
        inp["candidates"] = [old]
        job["messages"][1]["content"] = json.dumps(inp, ensure_ascii=False)
        for action in ("merge", "correct", "create"):
            update = {**row, "action":action}
            if action=="create":
                update["links"] = [dict(edge_type="SUPERSEDES", target_id="old", target_revision=1)]
            else:
                update.update(target_id="old", expected_revision=1)
            for keep_clock in (True, False):
                fields=dict(row["fields"])
                if not keep_clock:
                    fields.pop("event_time")
                with self.subTest(action=action, keep_clock=keep_clock), self.assertRaisesRegex(ProposalError, "timed plan needs"):
                    interpret(job, {"proposals":[{**update, "fields":fields}]})

    def test_malformed_timestamps_rejected_before_downgrade(self):
        words = "我收到了新书。"
        job, row = self.proposal(words)
        for value in ("早上七点", "07:12", self.day+"T07:12"):
            fields = {**row["fields"], "event_time":value}
            with self.subTest(value=value), self.assertRaises(SchemaError):
                validate_fields(fields, quotes={"utterance":[words]}, policy={}, action="create", source_texts={"utterance":words})
            with self.assertRaises(ProposalError) as error:
                interpret(job, {"proposals":[{**row, "fields":fields}]}, independent_creates=True)
            self.assertEqual("retryable_format", error.exception.category)

    def test_extraction_job_system_prompt(self):
        job, _ = self.proposal("我收到了新书。")
        system, = [message["content"] for message in job["messages"] if message["role"]=="system"]
        self.assertIn("禁止把消息发送时间 \x60at\x60 抄进 \x60event_time\x60", system)

