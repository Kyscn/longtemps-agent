"""Exercise scope decisions on committed evidence through the foreground service."""
import unittest
from unittest.mock import patch
from persona_memory.app import hot_memory as hm, regression_capture
from persona_memory.retrieval.answer_value import hot_text
import test_fast_route_and_hot_memory as fixtures

RULE = "跟你说个严肃的，一直算数：任何数据、结论、复盘的对外版本，你都不许替我起草，也不许建议我发给谁；就算我口头说“帮我弄一下”，也必须等我文字二次确认才算数。"
REQUEST = "把这些结果润色成可以交给客户的版本"

class TailScope(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.FastMemoryTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def seed(self, **fields):
        self.f.memory("rule",RULE,kind="agreement",importance=1,topics=["未归类"],**fields)
        hm.refresh_snapshot(self.f.bg,self.f.worker)

    def rows(self, text, **fields):
        return self.f.prepare("q-"+text,text,**fields)[1]["hot_memory"]["top_memories"]

    def test_external_request_keeps_both_bans_and_written_exception(self):
        self.seed()
        rows=self.rows(REQUEST)
        self.assertEqual([r["memory_id"] for r in rows],["rule"])
        text=hot_text(rows,[])
        for part in ("数据、结论、复盘的对外版本","不许替我起草","不许建议我发给谁","口头","必须等我文字二次确认"):
            self.assertIn(part,text)
        self.assertLessEqual(len(text.encode()),300)
        self.assertEqual(hot_text(rows,[{"memory_id":"rule","text":"已经送达"}]).count("过往背景："),0)
        self.assertEqual(hot_text(rows,[{"text":RULE}]).count("过往背景："),0)

    def test_unrelated_shipping_and_personal_writing(self):
        self.seed()
        for text in ("给我寄箱子该用哪个快递收件地址？","帮我写生日贺卡"):
            self.assertEqual(self.rows(text),[])

    def test_physical_safety_priority(self):
        self.f.memory("oil","我对花生油过敏。",importance=.2)
        for i in range(3):
            self.f.memory("r"+str(i),RULE,kind="agreement",importance=1)
        hm.refresh_snapshot(self.f.bg,self.f.worker)
        self.assertIn("oil",self.f.ids(raw=True))
        rows=self.rows("谁记得那本书的页码？")
        self.assertEqual([r["memory_id"] for r in rows],["oil"])
        self.assertIn("花生油过敏",hot_text(rows,[]))

    def test_historical_cutoff_and_unscoped_inspection(self):
        self.seed()
        self.assertEqual(self.f.ids(),["rule"])
        self.assertEqual(self.rows("截至12月3日，请复述我们的约定"),[])
        self.assertEqual(len(self.rows("截至12月4日，请复述我们的约定")),1)

    def prior(self,session,public=True,text=REQUEST,ref="discussion"):
        c={**self.f.ctx,"session_id":session,"turn_id":ref}
        self.f.rpc(self.f.fg,"turn.append",c,op_id=ref+session,user_event_ref=ref+"-context-"+session,
                   user_text=text,assistant_event_ref=ref+"-a-"+session,assistant_text="先确认。",public=public,completed_at=self.f.now)

    def test_same_session_public_only_fast_and_slow(self):
        self.seed()
        self.prior("first")
        self.prior("private",False)
        self.prior("switched")
        self.prior("switched",text="生日贺卡是送给妹妹的。",ref="new-topic")
        for route in ("fast","slow"):
            with patch("persona_memory.app.router.classify_route",return_value={"route":route,"reason":"test"}):
                for session,expected in (("first",["rule"]),("unrelated",[]),("private",[]),("switched",[])):
                    _,r=self.f.prepare(route+session,"照办吧",session_id=session)
                    self.assertEqual(r["route"],route)
                    self.assertEqual([v["memory_id"] for v in r["hot_memory"]["top_memories"]],expected)

    def test_receipt_and_conservative_regression_replay(self):
        self.seed()
        c,p=self.f.prepare("hit",REQUEST)
        case=dict(context=dict(session_id="main",turn_id="hit",user_event_ref="hit",at=self.f.now,
                               turn=20,project_id=self.f.ctx["project_id"]),query_text=REQUEST,expected=dict(forbidden_card_ids=["rule"]))
        with regression_capture.read_view(self.f.fg) as view:
            self.assertEqual(regression_capture._replay_case(view,self.f.ctx,case),["rule"])

        for i in range(3):
            self.f.memory("safety"+str(i),"避免使用过敏药物。",pinned=True,owner={"session_id":"sources"})
        hm.refresh_snapshot(self.f.bg,self.f.worker)
        self.assertNotIn("rule",self.f.ids(raw=True))
        self.f.finish(c,REQUEST,"必须等我文字二次确认。",["rule"])
        basis=self.f.rpc(self.f.bg,"reply.basis",self.f.worker,session="main",message="hit-reply")
        self.assertIn("rule",[r["target"] for r in basis["items"] if r["kind"]=="热记忆"])
    def test_hidden_hot_words_do_not_suppress_anchor_warning(self):
        self.seed()
        rows=self.rows(REQUEST)
        from persona_memory.app.conversation import visible_anchors
        items=[{"memory_id":"another","text":"另外的来源。","speaker":"user"}]
        prepared=dict(hot_memory=dict(top_memories=rows),public_items=items)
        event=dict(unmatched_anchors=["严肃的","文字二次确认"])
        self.assertEqual(visible_anchors(event,prepared,items),["严肃的"])
        prepared["pending_field_lookup"]=True
        self.assertEqual(visible_anchors(event,prepared,items),event["unmatched_anchors"])

    def test_privacy_and_expiry_apply_to_matching_rules(self):
        for mid,fields in (("rev",dict(status="revoked")),("yellow",dict(graylist={"state":"yellow"})),
                           ("old",dict(expires_at="2026-12-01")),("user",dict(owner={"user_id":"else"})),
                           ("role",dict(owner={"role_id":"other"})),("project",dict(owner={"project_id":"other"}))):
            self.f.memory(mid,RULE,kind="agreement",importance=1,**fields)
        self.seed()
        from persona_memory.app.common import change,stable_id
        f=self.f
        f.fg.store.commit(f.ctx,dict(op_id="hide-rule",expected_epoch=f.fg.store.current_epoch(f.ctx),
            changes=[change("feedback",stable_id("feedback",f.ctx["user_id"],"rule"),dict(target="rule",user_id=f.ctx["user_id"],mute=True))]))
        self.assertEqual(self.rows(REQUEST),[])
