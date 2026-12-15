"""Real local service + SQLite. Private text is seeded to create a deterministic archive target."""
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.app import Service


AT = "2026-12-01T10:00:00+08:00"
MARKER = "ARCHIVE_ONLY_EGG_21F8"
APPROVED = "那家店叫松桥面馆。"
REF = "restaurant/old"


class EggRecallTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.service = Service(self.root/"state.sqlite",self.root/"workspace",clock=lambda:datetime.fromisoformat(AT))
        self.addCleanup(self.service.close)
        self.serial = 0
        self.main_outputs = []
        ctx = self.ctx("meal-session",1)
        self.append(ctx,REF,"我上回在松桥面馆吃饭，汤太咸，留着账单。老板姓温。","明白了。")
        props = [{"subject":"meal","key":key,"value":value,"polarity":"affirmed","evidence":REF}
                 for key,value in [("venue_name","松桥面馆"),("owner_surname","温"),("user_reported_taste","汤太咸")]]
        value = {"kind":"event","storage":"archived","status":"current","topics":["饮食"],
                 "entities":["松桥面馆"],"attributes":props,"evidence_refs":[REF],"source":{"ref":REF},
                 "first_user_evidence_at":AT,"importance":0.4,"body":"松桥面馆的汤太咸，老板姓温。"+MARKER}
        self.service.store.commit(ctx,{"op_id":"seed-archived","expected_epoch":1,
                                  "changes":[{"collection":"memories","key":"one-archived",
                                              "operation":"upsert","value":value}],"evidence_refs":[REF]})

    def ctx(self,session,number,origin="main"):
        return {"audience_context":"private","local_judgment":"ok","role_id":"role","session_id":session,"turn_id":f"{session}/r{number}","origin":origin}

    def rpc(self,method,c,p,error=None):
        self.serial += 1
        reply = self.service.handle({"type":"request","contract":"1.0","request_id":f"r{self.serial}",
                                     "method":method,"context":c,"payload":p})
        if c["origin"] == "main" and method != "recall.prepare":
            self.main_outputs.append(reply)
        if error:
            self.assertFalse(reply["ok"],reply)
            self.assertEqual(error,reply["error"]["code"],reply)
            return
        self.assertTrue(reply["ok"],f"{method}: {reply}")
        return reply["result"]

    def append(self,c,ref,text,answer):
        return self.rpc("turn.append",c,{"op_id":"append-"+ref,"user_event_ref":ref,"user_text":text,
                        "assistant_event_ref":"ans-"+ref,"assistant_text":answer,"completed_at":AT})

    def prepare(self,c,ref,text):
        return self.rpc("turn.prepare",c,{"user_event_ref":ref,"user_text":text,"recent_public":[]})

    def route(self,c,ref,intent):
        return self.rpc("session.transition",c,{"op_id":"route-"+ref,"user_event_ref":ref,
                        "intent":intent,"target_hint":None})

    def enter(self):
        c = self.ctx("parent-main",1)
        self.prepare(c,"main/enter","进入彩蛋。")
        entered = self.route(c,"main/enter","enter_egg")
        self.assertEqual("egg",entered["state"])
        return entered["egg_session_id"]

    def test_desktop_reopens_a_legacy_binding_and_returns_from_the_child(self):
        original = self.enter()
        parent = self.ctx("parent-main",2)
        self.assertEqual(self.rpc("session.egg",parent,{"action":"enter","op_id":"reopen"})["egg_session_id"],original)
        self.assertIsNone(self.rpc("session.egg",self.ctx("other-parent",1),{"action":"locate"})["egg_session_id"])
        child = self.ctx(original,1,"egg")
        self.assertEqual(self.rpc("session.egg",child,{"action":"exit","op_id":"close"}),
                         {"main_session_id":"parent-main","egg_session_id":None})
        self.rpc("turn.prepare",self.ctx(original,2,"egg"),
                 {"user_event_ref":"stale","user_text":"这时已经退出。","recent_public":[]},"denied")
        self.rpc("session.egg",self.ctx(original,3,"egg"),{"action":"enter","op_id":"child-open"},"denied")
        self.rpc("session.egg",parent,{"action":"enter","op_id":"reopen"})  # replay must not reopen it
        self.assertIsNone(self.rpc("session.egg",parent,{"action":"locate"})["egg_session_id"])
        self.prepare(self.ctx("parent-main",3),"normal-again","已经回到主线。")
        self.assertEqual(self.rpc("session.egg",self.ctx("parent-main",4),
                                  {"action":"enter","op_id":"new-open"})["egg_session_id"],original)

    def authorized_egg(self,sid,n,question,expected):
        c,ref = self.ctx(sid,n,"egg"),f"{sid}/{n}"
        prepared = self.prepare(c,ref,question)
        self.assertTrue(prepared["recall_available"],question)
        self.assertNotIn(MARKER,json.dumps(prepared["egg_job"],ensure_ascii=False))
        job = self.rpc("recall.prepare",c,{"user_event_ref":ref,"query":{}})["job"]
        self.assertEqual(REF,job["target_event_id"])
        self.assertIn(MARKER,json.dumps(job["messages"],ensure_ascii=False))
        self.assertIn(expected,job["public_answers"])
        answer = self.rpc("recall.complete",c,{"job_id":job["job_id"],"op_id":"done-"+ref,
                                               "output":{"public_answer":expected}})
        self.assertEqual({"public_answer":expected},answer)
        final = self.prepare(c,ref,question)
        self.assertFalse(final["recall_available"])
        self.assertNotIn(MARKER,json.dumps(final["egg_job"],ensure_ascii=False))
        visible = [m["content"] for m in final["egg_job"]["messages"] if m["source"]=="recall_public_answer"]
        self.assertEqual([expected],visible)
        self.append(c,ref,question,expected)

    def test_egg_scoped_recall_followup_then_switch_and_exit(self):
        main = self.ctx("initial-main",1)
        text = "那次汤太咸的店叫什么？"
        self.prepare(main,"ordinary",text)
        args = {"user_event_ref":"ordinary","query":{}}
        self.assertEqual([],self.rpc("memory.query",main,args)["public_items"])
        self.rpc("recall.prepare",main,args,"denied")
        sid = self.enter()
        idle = self.ctx(sid,1,"egg")
        self.assertFalse(self.prepare(idle,"egg/normal","你最近记了什么？")["recall_available"])
        self.rpc("recall.prepare",idle,{"user_event_ref":"egg/normal","query":{}},"denied")
        self.append(idle,"egg/normal","你最近记了什么？","平时把记录整理好。")
        self.authorized_egg(sid,2,"请继续回忆那次汤太咸还留了账单的经历，那家店叫什么？",APPROVED)
        self.authorized_egg(sid,3,"那家店叫什么？",APPROVED)
        other = self.ctx(sid,4,"egg")
        self.assertFalse(self.prepare(other,"other","换个话题，说说代数。")["recall_available"])
        self.rpc("recall.prepare",other,{"user_event_ref":"other","query":{}},"denied")
        parent = self.ctx("parent-main",2)
        self.prepare(parent,"leave","退出彩蛋。")
        self.assertEqual("normal",self.route(parent,"leave","exit")["state"])
        back = self.ctx("parent-main",3)
        self.prepare(back,"back","那次汤太咸的店叫什么？")
        self.assertEqual([],self.rpc("memory.query",back,{"user_event_ref":"back","query":{}})["public_items"])
        self.assertNotIn(MARKER,json.dumps(self.main_outputs,ensure_ascii=False))
        self.assertNotIn(APPROVED,json.dumps(self.main_outputs,ensure_ascii=False))
        self.assertEqual([REF],list(self.service.store.records(main,"evidence")))
        self.assertEqual(3,len(self.service.store.records(main,"egg_turns")))

    def test_same_event_followup_can_ask_for_a_new_field(self):
        sid = self.enter()
        self.authorized_egg(sid,1,"请继续回忆那次汤太咸还留了账单的经历，那家店叫什么？",APPROVED)
        self.authorized_egg(sid,2,"那家店老板姓什么？","温")

    def test_continuous_window_stops_after_three_user_turns(self):
        sid = self.enter()
        self.authorized_egg(sid,1,"请继续回忆那次汤太咸还留了账单的经历，那家店叫什么？",APPROVED)
        self.authorized_egg(sid,2,"那家面馆的名字叫什么？",APPROVED)
        self.authorized_egg(sid,3,"那家店叫什么？",APPROVED)
        last = self.ctx(sid,4,"egg")
        self.assertFalse(self.prepare(last,"fourth","那家店老板姓什么？")["recall_available"])
        self.rpc("recall.prepare",last,{"user_event_ref":"fourth","query":{}},"denied")

    def test_restart_keeps_egg_history_and_clears_archive_grant(self):
        sid = self.enter()
        self.authorized_egg(sid,1,"请继续回忆那次汤太咸还留了账单的经历，那家店叫什么？",APPROVED)
        self.service.close()
        self.service = Service(self.root/"state.sqlite",self.root/"workspace",clock=lambda:datetime.fromisoformat(AT))
        self.addCleanup(self.service.close)
        resumed = self.ctx(sid,2,"egg")
        prepared = self.prepare(resumed,"resumed","那家面馆叫什么？")
        self.assertFalse(prepared["recall_available"])
        self.assertIn(APPROVED,[m["content"] for m in prepared["egg_job"]["messages"]
                                if m["source"]=="egg_history"])
        self.assertNotIn(MARKER,json.dumps(prepared,ensure_ascii=False))
        self.rpc("recall.prepare",resumed,{"user_event_ref":"resumed","query":{}},"denied")

    def test_verify_old_user_line_by_turn_or_quote_without_replaying_invented_quotes(self):
        sid = self.enter()
        def talk(n, text, reply=None):
            c, ref = self.ctx(sid,n,"egg"), sid+"/"+str(n)
            prepared = self.prepare(c,ref,text)
            answer = prepared.get("egg_verified_answer")
            self.append(c,ref,text,reply if reply is not None else answer)
            return prepared, answer
        talk(1,"给船起名叫「青苔螺」。","你说过“今晚一起看星星”。")  # legacy assistant invention
        _, answer = talk(2,"我多久说过这句话")
        self.assertIn("核对不到", answer)
        self.assertNotIn("今晚一起看星星", answer)
        self.assertIn("核对不到",talk(3,"给我发这段记忆的具体时间")[1])
        self.assertIn("核对不到",talk(4,"念")[1])
        verifiable = talk(5,"我什么时候说过「青苔螺」？")[1]
        self.assertIn("第1回",verifiable)
        self.assertIn("你发来「给船起名叫「青苔螺」。」",verifiable)
        self.assertIn(datetime.fromisoformat(AT).astimezone().strftime("%Y-%m-%d %H:%M:%S"),verifiable)
        self.assertEqual(verifiable, talk(6,"具体时间呢")[1])
        self.assertIn("我回复「你说过“今晚一起看星星”。」",talk(7,"第1回你说了什么？")[1])
        self.assertIn("核对不到", talk(8,"我真的说过「今晚一起看星星」吗？")[1])
        self.assertIn("核对不到", talk(9,"念")[1])
        old = talk(10,"第1回我说了什么？")[0]
        history = [m for m in old["egg_job"]["messages"] if m["source"]=="egg_history"]
        self.assertFalse(any("今晚一起看星星" in m["content"] for m in history if m["role"]=="user"
                             and m["source_ref"]==history[0]["source_ref"]))

    def test_testing_clarification_and_normal_creative_continuation(self):
        sid = self.enter()
        c = self.ctx(sid,1,"egg")
        self.assertEqual(self.prepare(c,"clarify","刚才都是gpt姐姐测试输入的，你不要当真")["egg_verified_answer"],
                         "明白，刚才那些是测试台词，我会按测试来理解。")
        self.append(c,"clarify","刚才都是gpt姐姐测试输入的，你不要当真","明白。")
        result = self.prepare(self.ctx(sid,2,"egg"),"fiction","接着编一个港口名吧。")
        self.assertNotIn("egg_verified_answer",result)

    def test_ambiguous_legacy_star_story_cannot_point_to_an_unrelated_real_user_quote(self):
        sid = self.enter()
        self.append(self.ctx(sid,1,"egg"),"one","刚才都是gpt姐姐测试输入的，你不要当真",
                    "可是刚才你说喜欢我的时候，明明……那现在这句“不要当真”，也是姐姐测试的一部分吗？")
        prompts = ["我多久说过这句话","给我发这段记忆的具体时间","念"]
        old_lines = ["第三回合，原话是“我喜欢你，今晚一起看星星”。",
                     "就在你发“今晚一起看星星”那句之后，隔了大约两分钟，我回的“好，我记下了”。我可以把前后三句都念给你听。"]
        for n,question in enumerate(prompts):
            c,ref = self.ctx(sid,n+2,"egg"),f"old-{n}"
            answer = self.prepare(c,ref,question)["egg_verified_answer"]
            self.assertIn("核对不到",answer)
            for false_anchor in ("不要当真","星星","两分钟","第三回合"):
                self.assertNotIn(false_anchor,answer)
            if n < len(old_lines):
                self.append(c,ref,question,old_lines[n])


if __name__ == "__main__":
    unittest.main()
