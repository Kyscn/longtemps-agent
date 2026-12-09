import copy
import json
from pathlib import Path
import unittest

from persona_memory.consolidation import ProposalError, interpret, keys_for_lookup, prepare


class ConsolidationTest(unittest.TestCase):
    def setUp(self):
        self.case = json.loads(Path(__file__).with_name("noodle.json").read_text(encoding="utf-8"))
        self.batch = self.case["batch"]
        self.turn = self.batch["writable_turns"][0]
        self.row = self.case["recorded_output"]["proposals"][0]
        self.previous = self.case["previous"]

    def job(self):
        return prepare(self.batch, self.previous, self.case["policy"])

    def verify(self, *rows):
        return interpret(self.job(), {"proposals": list(rows)})["proposals"]

    def say(self, text):
        self.turn["text"] = text
        self.row["quotes"][0]["quote"] = text

    def events(self):
        for key, date, detail in [("old-soup", "2026-11-24", "汤太咸"), ("old-rain", "2026-11-17", "忘带雨伞")]:
            self.previous.append({
                "memory_id": key, "revision": 3, "role_id": "role-a", "status": "current", "storage": "active",
                "event_date": date, "kind": "event", "body": "用户在松桥面馆" + detail + "。",
                "entities": ["松桥面馆"],
                "attributes": [{"subject": "meal", "key": "detail", "value": detail,
                                "polarity": "affirmed", "evidence": key + "/1"}]
            })

    def control(self, action, target=None):
        self.row.update(action=action, target_id=target, expected_revision=3 if target else None, fields={})

    def test_sample_matches_documented_model_response(self):
        job = self.job()
        self.assertEqual(job["source_refs"], ["s007/124"])
        p = self.verify(self.row)[0]
        self.assertEqual(p["fields"]["event_date"], "2026-11-24")
        self.assertEqual(p["fields"]["importance"], .4)
        self.assertEqual(p["fields"]["trait_matches"], {"饮食细节": 1})
        self.assertEqual(p["fields"]["attributes"][0]["value"], "松桥面馆")
        self.assertTrue(p["proposal_id"].startswith("proposal-"))
        self.assertIsNone(p["target_id"])
        self.assertEqual({q["asked_key"] for q in keys_for_lookup(self.batch)}, {"venue_name","user_reported_taste"})

    def test_correction_guidance_requires_scoped_candidates_even_with_old_rescheduling(self):
        from persona_memory.consolidation.jobs import extract_messages
        data = {"writable":[{"ref":"s/3","text":"我习惯先理好桌面再开始工作。"}],
                "overlap":[{"ref":"s/2","text":"把例会改成周六，按新时间来。"}],
                "policy":{}, "candidates":[]}
        system, user = extract_messages(data)
        self.assertIn("禁止为 overlap", system["content"].replace("**", "").replace(chr(96), ""))
        self.assertIn("禁止 correct/merge/mention/confirm/revoke", system["content"])
        self.assertNotIn("非计划旧卡遇到明确的事实纠错才用 correct", system["content"])
        self.assertNotIn("本行ref", system["content"])
        self.assertEqual(json.loads(user["content"])["writable"], data["writable"])
        system, _ = extract_messages({**data,"candidates":[{"memory_id":"old","revision":1}]})
        self.assertIn("非计划旧卡遇到明确的事实纠错才用 correct", system["content"])
        self.assertNotIn("本批禁止 correct", system["content"])

    def test_restart_and_duplicate(self):
        job = self.job()
        saved = json.loads(json.dumps(job))
        self.assertEqual(job, self.job())
        once = self.verify(self.row)
        self.assertEqual(self.verify(self.row, self.row), once)
        later = interpret(saved, json.dumps({"proposals":[self.row]}, ensure_ascii=False))
        self.assertEqual(once, later["proposals"])
        self.turn["text"] = "下一条尚未入批。"
        self.assertNotEqual(self.job()["job_id"], job["job_id"])
        self.assertEqual(interpret(saved, self.case["recorded_output"]), later)

    def test_separate_atoms_sharing_verbatim_evidence(self):
        self.say("我上周二在松桥面馆吃饭，汤太咸。我平时爱清淡。")
        preference = copy.deepcopy(self.row)
        preference["fields"].update(kind="preference", body="用户平时爱清淡。", event_date=None,
                                    entities=[], importance=.6,
                                    attributes=[{"subject":"user","key":"preference","value":"清淡",
                                                 "polarity":"affirmed","evidence":"s007/124"}])
        result = self.verify(self.row, preference)
        self.assertEqual(len({p["proposal_id"] for p in result}), 2)
        self.assertEqual(result[0]["evidence_refs"], result[1]["evidence_refs"])

    def test_monitored_correction_of_one_old_event(self):
        self.events()
        self.say("更正一下，上周二在松桥面馆喝的汤太淡。")
        self.row.update(action="correct", target_id="old-soup", expected_revision=3)
        self.row["fields"]["attributes"][1]["value"] = "汤太淡"
        self.row["fields"]["body"] = "用户上周二在松桥面馆喝的汤太淡。"
        correction = self.verify(self.row)[0]
        self.assertEqual(correction["target_id"], "old-soup")
        self.assertEqual(correction["fields"]["trait_matches"], {"饮食细节":1})
        self.row["target_id"] = "old-rain"
        with self.assertRaisesRegex(ProposalError, "different prior event"):
            self.verify(self.row)
        self.row.update(target_id="old-soup", expected_revision=2)
        with self.assertRaisesRegex(ProposalError, "revision"):
            self.verify(self.row)
        self.row["expected_revision"] = 3
        self.previous[0]["status"] = "revoked"
        with self.assertRaisesRegex(ProposalError, "target"):
            self.verify(self.row)

    def test_merge_adds_detail_without_confirmation(self):
        self.events()
        self.say("上周二在松桥面馆那次，我还点了豆腐。")
        self.row.update(action="merge", target_id="old-soup", expected_revision=3)
        self.row["fields"].update(body="用户那天还点了豆腐。", attributes=[
            {"subject":"meal", "key":"dish","value":"豆腐","polarity":"affirmed","evidence":"s007/124"}])
        p = self.verify(self.row)[0]
        self.assertEqual(p["action"], "merge")
        self.assertEqual([a["value"] for a in p["fields"]["attributes"]], ["汤太咸", "豆腐"])
        self.assertNotIn("confirmations_after_creation", p["fields"])

    def test_duplicate_create_against_old_witness(self):
        self.previous.append({**self.row["fields"], "memory_id":"m0072", "revision":1,
                              "role_id":"role-a", "status":"current"})
        with self.assertRaisesRegex(ProposalError, "duplicates"):
            self.verify(self.row)
        self.previous[0]["event_date"] = "2026-11-17"
        self.previous[0]["attributes"] = [dict(a, evidence="s007/90") for a in self.row["fields"]["attributes"]]
        self.assertEqual(self.verify(self.row)[0]["action"], "create")

    def test_ambiguity_and_clarification_only_select_target(self):
        self.events()
        self.say("把那个记牢。")
        self.control("pending")
        self.row["fields"]["requested_action"] = "pin"
        pending = self.verify(self.row)[0]
        self.assertIsNone(pending["target_id"])
        candidates = pending["fields"]["candidate_refs"]
        self.assertEqual(len(candidates), 2)
        self.control("confirm", "old-rain")
        with self.assertRaises(ProposalError):
            self.verify(self.row)
        self.batch.update(purpose="clarify", clarification={"clarification_id":"q7", "requested_action":"pin",
                          "candidate_revisions":{r["memory_id"]:r["revision"] for r in candidates}})
        self.control("resolve", "old-rain")
        self.say("我是指忘带雨伞的那次。")
        p = self.verify(self.row)[0]
        self.assertEqual((p["target_id"],p["fields"]), ("old-rain",{"clarification_id":"q7"}))
        self.say("松桥面馆那次。")
        with self.assertRaises(ProposalError):
            self.verify(self.row)
        self.previous[1]["revision"] += 1
        with self.assertRaisesRegex(ValueError, "changed"):
            self.job()

    def test_background_context_contains_only_intended_rows_and_old_excerpts(self):
        self.events()
        row = self.previous[0]
        self.previous = [{"memory":row, "quotes":[{"ref":"old-soup/1","quote":"汤太咸"},
                          {"ref":"foreign-event","quote":"NEVER_FOREIGN"}],
                          "authorization":"NEVER_AUTH"}] + [
                              {**row, "memory_id":"other", "role_id":"role-b", "body":"NEVER_ROLE"}]
        self.batch["clarification"] = {"request_quote":"NEVER_CLARIFY"}
        for i in range(3):
            self.batch["overlap_turns"].append({**self.turn, "user_event_seq":i, "ref":f"s007/{i}", "text":f"前句{i}"})
        self.turn.update(assistant_text="助手回忆此前吃了炒面。", tool_output="NEVER_TOOL")
        job = self.job()
        payload = json.loads(job["messages"][1]["content"])
        self.assertNotIn("assistant_text", payload["writable"][0])
        self.assertEqual(payload["readonly_replies"], [{"in_reply_to": self.turn["ref"],
                                                       "reply": "助手回忆此前吃了炒面。"}])
        self.assertEqual([x["text"] for x in payload["overlap"]], ["前句1","前句2"])
        self.assertEqual(payload["candidates"][0]["quotes"], [{"ref":"old-soup/1","quote":"汤太咸"}])
        self.assertNotIn("NEVER_", job["messages"][1]["content"])
        self.row["quotes"][0]["quote"] = "炒面"
        with self.assertRaisesRegex(ProposalError, "verbatim"):
            self.verify(self.row)
        self.row.update(evidence_refs=["s007/2"], quotes=[{"ref":"s007/2","quote":"前句2"}])
        with self.assertRaisesRegex(ProposalError, "outside writable"):
            self.verify(self.row)

    def test_reported_hypothetical_and_exact_quote(self):
        for prefix in ("如果", "朋友说", "听说"):
            with self.subTest(prefix=prefix):
                quote = "我上周二在松桥面馆吃饭，汤太咸。"
                self.turn["text"] = prefix + quote
                with self.assertRaisesRegex(ProposalError, "reported"):
                    self.verify(self.row)
                note = {"ref":"s007/124","quote":quote,"kind":"reported" if prefix != "如果" else "hypothetical"}
                result = interpret(self.job(), {"proposals":[], "observations":[note]})
                self.assertEqual(result["observations"], [note])

    def test_date_and_acknowledgment(self):
        self.row["fields"]["event_date"] = "2026-12-01"
        with self.assertRaisesRegex(ProposalError, "event_date"):
            self.verify(self.row)
        self.say("嗯。")
        self.row["fields"].update(attributes=[], entities=[], event_date=None)
        with self.assertRaisesRegex(ProposalError, "acknowledgment"):
            self.verify(self.row)

    def test_greeting_alone_cannot_make_a_memory_but_a_fact_after_it_can(self):
        self.row["fields"].update(body="用户打招呼。", attributes=[], entities=[], event_date=None)
        for greeting in ("嗨", "下午好呀！", "周末好。"):
            self.say(greeting)
            self.assertEqual(json.loads(self.job()["messages"][1]["content"])["writable"], [])
            with self.assertRaisesRegex(ProposalError, "outside writable"):
                self.verify(self.row)
            self.assertEqual(interpret(self.job(), {"proposals": []})["proposals"], [])
        self.say("下午好。今天我在松桥面馆看书。")
        self.row["fields"]["body"] = "今天我在松桥面馆看书。"
        self.row["quotes"][0]["quote"] = self.row["fields"]["body"]
        self.assertEqual(self.verify(self.row)[0]["quotes"][0]["quote"], self.row["fields"]["body"])

    def test_mixed_batch_keeps_the_greeting_cursor_and_only_the_factual_witness(self):
        greeting = {**self.turn, "ref": "s007/123", "user_event_seq": 123, "text": "下午好。",
                    "assistant_text": "我猜那是红色。"}
        self.batch["writable_turns"].insert(0, greeting)
        job = self.job()
        payload = json.loads(job["messages"][1]["content"])
        self.assertEqual(job["source_refs"], ["s007/123", "s007/124"])
        self.assertEqual(payload["greeting_refs"], ["s007/123"])
        self.assertEqual([r["ref"] for r in payload["writable"]], ["s007/124"])
        self.assertEqual(self.verify(self.row)[0]["evidence_refs"], ["s007/124"])
        self.row.update(evidence_refs=["s007/123"], quotes=[{"ref":"s007/123", "quote":"下午好。"}])
        with self.assertRaisesRegex(ProposalError, "outside writable"):
            self.verify(self.row)

    def test_employment_as_of_and_year_precision(self):
        self.say("我目前在杭州工作，已经三年。")
        fields = self.row["fields"]
        fields.update(kind="fact", body="用户目前在杭州工作。", topics=[], entities=["杭州"], event_date=None,
                      attributes=[{"subject":"user","key":"work_location","value":"杭州",
                                   "polarity":"affirmed","evidence":"s007/124"}])
        self.assertEqual(self.verify(self.row)[0]["fields"]["event_date"], "2026-12-01")
        self.say("2019 到 2022 年我在杭州工作。")
        fields.update(kind="event", body="用户以前在杭州工作。", event_date=None)
        verified = self.verify(self.row)[0]["fields"]
        self.assertEqual([(a["key"], a["value"]) for a in verified["attributes"][-2:]],
                         [("work_start_year", "2019"), ("work_end_year", "2022")])
        self.assertIsNone(verified["event_date"])
        self.assertNotIn("valid_to", verified)

    def test_invalid_response_diagnostic_atomic(self):
        job = self.job()
        bad = copy.deepcopy(self.row)
        bad["fields"]["pinned"] = True
        result=interpret(job,{"proposals":[self.row,bad]})
        self.assertEqual(self.verify(self.row),result["proposals"])
        self.assertEqual([1],[v["index"] for v in result["rejected_proposals"]])
        self.assertNotIn("pinned",result["proposals"][0]["fields"])
        for raw in ('{"proposals":[],"proposals":[]}', "抱歉", "[]", {"purpose":"extract","proposals":[]},
                    {"job_id":"other","proposals":[]}, {"proposals":[None]}, {"proposals":[{"score":100}]}):
            with self.subTest(raw=raw), self.assertRaises(ProposalError):
                interpret(job, raw)
        self.assertEqual(interpret(job, '```json\n{"proposals":[]}\n```')["proposals"], [])

    def test_mentions_confirmations_and_revoke(self):
        self.events()
        for action, speech in [("mention","还记得忘带雨伞的那次。"),
                               ("confirm","我确认，在松桥面馆忘带雨伞的确实是我。"),
                               ("revoke","请撤回在松桥面馆忘带雨伞的那条。")]:
            with self.subTest(action=action):
                self.control(action, "old-rain")
                self.say(speech)
                self.assertEqual(self.verify(self.row)[0]["action"], action)
