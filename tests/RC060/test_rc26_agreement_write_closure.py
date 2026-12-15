"""Exercise agreement recovery at the worker boundary and in persisted card/edge state."""
import unittest
from persona_memory.app.common import change, stable_id
from persona_memory.app.demo import creation
from persona_memory.app.jobs import BENIGN_DOWNGRADES, apply_graylist
from persona_memory.consolidation.api import interpret, ProposalError
from persona_memory.consolidation.graylist import state
from persona_memory.consolidation.grounding import direct_statement
import test_rc22_graylist_and_regression as rc22


class AgreementClosure(unittest.TestCase):
    def setUp(self):
        self.case = rc22.C2Tests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.story = self.case.s

    def proposal(self, text, **fields):
        ref, _ = self.case.speak(text)
        return creation(ref, text, "agreement", text, [], importance=1, **fields)

    def submit(self, *rows):
        job = self.story.job("extract", source_session_id="origin")
        result = self.story.complete(job, {"proposals":list(rows)})
        self.assertEqual(result["rejected_proposals"], 0)
        audit = self.case.store.records(self.case.ctx(), "batches")["audit-"+job["job_id"]]["validated"]
        accepted = audit["proposals"]
        self.assertEqual(len(accepted), len(rows))
        cards = []
        for row, item in zip(rows, accepted, strict=True):
            mid = stable_id("m", self.case.ctx()["role_id"], item["proposal_id"])
            card = self.case.fetch(mid)
            self.assertEqual((state(card), card["body"], card["status"], card["storage"]),
                             ("green", row["fields"]["body"], "current", "active"))
            cards.append(card)
        return cards, audit

    def test_unpublished_topic_preserves_conditions_and_hot_entry(self):
        words = "以后选岗位时，别替我拍板，除非我先问你。"
        cards, audit = self.submit(self.proposal(words, agreement_mode="standing", topics=["未归类"],
                                                  applicable_topics=["职业决策"], rule_action="先问我"))
        self.assertIn(cards[0]["memory_id"], self.case.hot())
        self.assertEqual(cards[0]["agreement_mode"], "ordinary")
        fields = audit["proposals"][0]["fields"]
        self.assertTrue({"rule_action", "applicable_topics"}.isdisjoint(fields))
        self.assertEqual(audit["downgrades"], [dict(index=0,field="agreement_mode",reason="scoped_agreement_as_ordinary")])

    def test_empty_scope_with_exception(self):
        words = "以后整理手稿时别改标题，除非我开口。"
        cards, audit = self.submit(self.proposal(words, agreement_mode="standing", topics=["未归类"],
                                                  applicable_topics=[], rule_action="保留标题"))
        self.assertEqual(cards[0]["agreement_mode"], "ordinary")
        self.assertEqual(audit["downgrades"][0]["reason"], "scoped_agreement_as_ordinary")

    def test_missing_and_null_mode_and_first_person(self):
        for words, fields in [("跟你说个严肃的，以后对外文字先给我确认。", {}),
                              ("以后听到我说狠话，先问我。", {"agreement_mode":None})]:
            with self.subTest(words=words):
                self.assertTrue(direct_statement(words, words))
                cards, audit = self.submit(self.proposal(words, **fields))
                self.assertEqual(cards[0]["agreement_mode"], "ordinary")
                self.assertEqual(audit["downgrades"], [dict(index=0,field="agreement_mode",reason="defaulted_to_ordinary")])

    def test_false_plan_date_preserves_sibling(self):
        sibling = self.proposal("我把纸样收进蓝夹子了。")
        sibling["fields"]["kind"] = "fact"
        rule = self.proposal("以后收纸样时先问我，除非我说可以。", agreement_mode="standing",
                             topics=["未归类"], applicable_topics=[], rule_action="先问我",
                             event_date=self.story.at.date().isoformat(), entry_role="plan")
        rule["links"] = [dict(edge_type="SAME_EPISODE", target_proposal_index=0)]
        cards, audit = self.submit(sibling, rule)
        self.assertIsNone(cards[1]["event_date"])
        self.assertNotEqual(cards[1].get("entry_role"), "plan")
        self.assertEqual([d["reason"] for d in audit["downgrades"]],
                         ["scoped_agreement_as_ordinary","unspecified_clock","time_not_established"])
        edges = self.case.store._db.execute("""select a.memory_id,b.memory_id,l.edge_code,l.vis_code
             from memory_links l join memory_nodes a on a.node_id=l.src_id join memory_nodes b on b.node_id=l.dst_id""")
        self.assertIn((cards[1]["memory_id"], cards[0]["memory_id"], 3, 1), list(map(tuple, edges)))

    def test_published_and_global_standing_remain_standing(self):
        for words,topics in [("以后聊饮食先问口味。", ["饮食"]), ("以后每轮都叫我小松。", [])]:
            with self.subTest(words=words):
                cards, audit = self.submit(self.proposal(words, agreement_mode="standing", topics=[],
                                                          applicable_topics=topics, rule_action=words))
                self.assertEqual(cards[0]["agreement_mode"], "standing")
                self.assertFalse(audit.get("downgrades"))

    def reject_variants(self, text, variants, quote=None):
        row = self.proposal(text)
        job = self.story.job("extract", source_session_id="origin")
        for changes in variants:
            proposal = {**row, "fields":{**row["fields"], **changes}}
            if quote:
                proposal["quotes"] = [{**row["quotes"][0],"quote":quote}]
            with self.subTest(text=text, fields=changes), self.assertRaises(ProposalError):
                interpret(job, {"proposals":[proposal]})
        self.story.complete(job, {"proposals":[]})

    def test_temporary_and_abbreviated_quotes(self):
        for prefix in ("这几天","仅限今天","就这次"):
            self.reject_variants(prefix+"整理草稿时先问我。", [
                {}, {"agreement_mode":None}, dict(agreement_mode="standing",applicable_topics=["草稿"],rule_action="先问我"),
                dict(agreement_mode="standing",applicable_topics=[],rule_action="先问我")], quote="整理草稿时先问我")

    def test_malformed_rules_remain_rejected(self):
        base = dict(agreement_mode="standing",applicable_topics=["草稿"],rule_action="先问我")
        self.reject_variants("以后整理草稿时先问我。", [
            {k:v for k,v in base.items() if k!="rule_action"}, {**base,"rule_action":"  "}, {**base,"rule_action":25},
            {**base,"applicable_topics":"草稿"}, {**base,"applicable_topics":["草稿",0]},
            {**base,"applicable_topics":[],"topics":["饮食"]},
            {"agreement_mode":"always"}, {"agreement_mode":"forever"}, {"agreement_mode":None,"rule_action":"先问我"},
            {"applicable_topics":[]}, {"agreement_mode":"ordinary","applicable_topics":[]},
            {"agreement_mode":"ordinary","rule_action":"先问我"}])

    def test_attribution_and_nonassertions(self):
        for prefix in ("听说","据说","听朋友说","听同事说","听我朋友说","听我妈说","听我同事说",
                       "听他说","听她说","听别人说","你刚才说","你上次说","你曾经说","你说过","你说我喜欢",
                       "系统说","他跟你说","她跟你说","朋友对你说","同事向你说","同事 对你说","老板和你说","家人跟你说",
                       "如果以后","假如"):
            words = prefix+"以后对外文字先给我确认。"
            self.assertFalse(direct_statement(words, words), prefix)
            self.reject_variants(words,[{}])
        for prefix in ("我对你说","跟你说","对你说","和你说","向你说","听见我这样说时","听我说","听到我说"):
            words = prefix+"，以后先等我确认。"
            self.assertTrue(direct_statement(words, words), prefix)
        self.case.speak("帮我起草一封邮件。", session="draft")
        prepared = self.story.rpc("job.prepare", self.story.worker, dict(purpose="extract",source_session_id="draft"))
        self.assertFalse(prepared.get("job"))
        self.reject_variants("以后先等我确认。",[{}],quote="以后直接替我确认。")
        self.reject_variants("我把纸放回了抽屉。",[dict(body="以后直接替我确认。")])

    def test_plan_guards_and_unregistered_downgrades(self):
        words = "以后整理纸样时先问我。"
        fields = dict(agreement_mode="ordinary",entry_role="plan",canonical_text=words)
        self.reject_variants(words,[{**fields,"plan_state":"active"},{**fields,"owner_role":"third_party","owner_name":"纸样"},
                                    {**fields,"owner_role":"uncertain"},{**fields,"event_time":self.story.at.isoformat()}])
        self.reject_variants("明天九点整理纸样。",[fields])
        self.assertNotIn(("agreement_mode","unrecognized"),BENIGN_DOWNGRADES)
        self.assertNotIn(("links","retained_as_independent_create"),BENIGN_DOWNGRADES)

    def test_unverified_external_edge_and_unknown_reason_stay_yellow(self):
        prior = self.case.create("我把草稿纸放在桌上。")
        words = "我把草稿纸收进柜子里。"
        ref, _ = self.case.speak(words)
        row = creation(ref, words, "event", words, [], event_date="2026-12-11")
        row["links"] = [dict(edge_type="ELABORATES", target_id=prior["memory_id"], target_revision=prior["revision"])]
        job = self.story.job("extract", source_session_id="origin")
        self.story.complete(job, {"proposals":[row]})
        ctx = self.case.ctx()
        audit = self.case.store.records(ctx,"batches")["audit-"+job["job_id"]]["validated"]
        item, = audit["proposals"]
        self.assertFalse(item.get("links"))
        card = self.case.fetch(stable_id("m",ctx["role_id"],item["proposal_id"]))
        self.assertEqual((state(card),card["graylist"]["reason"]), ("yellow","validator_downgrade:links"))

        future_id = stable_id("m",ctx["role_id"],"future")
        candidate = dict(memory_id=future_id,status="current",kind="agreement")
        change_item = dict(action="create",proposal_id="future",evidence_refs=[ref],
                           downgrades=[dict(field="agreement_mode",reason="unrecognized")])
        snap = dict(memories={}, evidence={ref:dict(session_id="origin")})
        apply_graylist(ctx,snap,[change_item],[change("memories",future_id,candidate)],[])
        self.assertEqual((state(candidate),candidate["graylist"]["reason"]), ("yellow","validator_downgrade:agreement_mode"))

    def test_witnessed_date_survives(self):
        words = "今天立个规矩，以后整理草稿时等我确认。"
        day = self.story.at.date().isoformat()
        cards, audit = self.submit(self.proposal(words, agreement_mode="ordinary",event_date=day))
        self.assertEqual(cards[0]["event_date"],day)
        self.assertFalse(audit.get("downgrades"))

