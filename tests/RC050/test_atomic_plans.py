import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from persona_memory.app.demo import Story,context,creation
from persona_memory.app.common import change
from persona_memory.consolidation.api import interpret,ProposalError
from persona_memory.consolidation.fields import validate_fields
from persona_memory.consolidation.grounding import verify_memory
from persona_memory.consolidation.atomic import clocks,options
from persona_memory.retrieval.query import build_query
from persona_memory.retrieval.lexical import recall_target
from persona_memory.retrieval.vector import embedding_text
from persona_memory.store.index import memory_terms

DAY="2026-12-04"
AT=DAY+"T07:45:00+08:00"
def plan(ref,quote,body,clock,day=DAY):
    return creation(ref,quote,"event",quote,[],canonical_text=body,event_time=day+"T"+clock+"+08:00",
                    event_date=day,entry_role="plan",plan_state="active",tags=[])

class GroundingTests(unittest.TestCase):
    def check_card(self,text,canonical,time=None,old=(),quote=None):
        q=quote or text
        f=creation("r",q,"event",q,[],canonical_text=canonical,event_time=time)["fields"]
        verify_memory("create",f,{"r":[q]},{"r":{"text":text,"at":AT}},None,[],old)

    def test_local_clock_and_minutes(self):
        for text,val in [("凌晨十二点半",(0,30)),("晚上九点一刻",(21,15)),("下午三点二十分",(15,20)),
                         ("早上八点",(8,0)),("中午一点",(13,0)),("19:46",(19,46)),("下午 3 点",(15,0)),("早上 7 点 45 分",(7,45))]:
            self.assertEqual({val},clocks(text))
        q="明天下午三点去修琴"
        self.check_card(q,"我15:00去修琴","2026-12-05T15:00+08:00")
        for bad in ("2026-12-04T15:00+08:00","2026-12-05T03:00+08:00","2026-12-05T15:00+00:00"):
            with self.subTest(time=bad),self.assertRaises(ValueError):self.check_card(q,"15:00去修琴",bad)
        with self.assertRaises(ValueError):self.check_card("过几天去修琴","去修琴",DAY+"T12:00+08:00")

    def test_evidence_for_entities_numbers_subject_and_polarity(self):
        q="我今天七点半去松桥修琴"
        self.check_card(q,"我07:30去松桥修琴")
        for canonical in ("我07:35去松桥修琴","我07:30去海岬修琴","我07:30不去松桥修琴","我07:30去松桥修琴，编号001"):
            with self.subTest(canonical=canonical),self.assertRaises(ValueError):self.check_card(q,canonical)
        with self.assertRaises(ValueError):self.check_card("他今天七点出发","我07:00出发")
        with self.assertRaises(ValueError):self.check_card("我不去松桥修琴","我去松桥修琴")
        with self.assertRaises(ValueError):self.check_card("我登记的编号是0027","我登记的编号是27")

    def test_do_not_swap_times_across_independent_clauses(self):
        q="我明早七点去排练，下午三点去换书"
        scope={"r":{"text":q,"at":AT}}
        self.assertEqual({"2026-12-05T15:00+08:00"},options("r","下午三点去换书",scope))
        with self.assertRaises(ValueError):self.check_card(q,"我07:00去换书","2026-12-05T07:00+08:00",quote="下午三点去换书")

    def test_full_quote_cannot_lend_another_plans_clock_or_body(self):
        text="我明早七点去排练，下午三点去换书"
        row=plan("r",text,"07:00去换书","07:00","2026-12-05")["fields"]
        row["body"]="下午三点去换书"
        with self.assertRaisesRegex(ValueError,"event_time"):
            verify_memory("create",row,{"r":[text]},{"r":{"text":text,"at":AT}},None,[])
        row["body"]="我已经去了图书馆"
        with self.assertRaisesRegex(ValueError,"body must be literal"):
            verify_memory("create",row,{"r":[text]},{"r":{"text":text,"at":AT}},None,[])

    def test_contrasting_clauses_do_not_allow_flipping_the_subjects_polarity(self):
        with self.assertRaises(ValueError):self.check_card("我不去排练，我去换书","我去排练")
        source="我妈妈明天参加演出"
        fields=creation("r",source,"event",source,[],owner_role="third_party",owner_name="妈妈",
                        canonical_text="我明天参加演出")["fields"]
        with self.assertRaisesRegex(ValueError,"owner_name"):
            verify_memory("create",fields,{"r":[source]},{"r":{"text":source,"at":AT}},None,[])

    def test_tags_validated_and_legacy_embedding_unchanged(self):
        base=creation("r","我计划去排练","event","我计划去排练",[])["fields"]
        self.assertEqual(base["body"],embedding_text(base))
        for bad in (["排练","排练"],[""],["甲"*21],["甲\n乙"],["甲","乙","丙","丁","戊"]):
            with self.assertRaises(ValueError):validate_fields({**base,"tags":bad},quotes={"r":[base["body"]]},policy={},action="create")
        with self.assertRaises(ValueError):
            validate_fields({**base,"tags":["演出"],"trait_matches":{"演出":1}},quotes={"r":[base["body"]]},policy={"directions":{"演出":1}},action="create")
        fresh={**base,"canonical_text":"我去剧场排练","tags":["演出"],"entry_role":"plan","plan_state":"active"}
        self.assertIn("演出",embedding_text(fresh))
        self.assertTrue({("tag","演出"),("plan_state","active")}<=set(memory_terms(fresh,{})))

    def test_recall_blacklist_and_new_colloquial_queries(self):
        for s in ("","好的","早安","我不喜欢你","我好开心","假如今晚有风","编个笑话"):
            self.assertFalse(recall_target(s),s)
        for q in ("我上班还要多久","下午两点是不是要去买菜","我今天有啥事","修琴是几点来着"):
            self.assertTrue(build_query(q).get("natural_recall") or build_query(q).get("working_plan_query"),q)

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.s=Story(Path(temp.name));self.s.at=datetime.fromisoformat(AT)
        self.addCleanup(self.s.service.close)

    def job(self,session,turn,utterance,user="local-user"):
        c={**context(session,turn),"user_id":user}
        ref=session+"-"+str(turn)
        self.s.prepare(c,ref,utterance);self.s.append(c,ref,utterance,"收到。")
        worker={**self.s.worker,"user_id":user}
        job=self.s.rpc("job.prepare",worker,{"purpose":"extract","source_session_id":session})["job"]
        self.assertIsNotNone(job)
        return job,ref

    def test_sibling_ids_versions_transaction_and_colloquial_followup(self):
        job,ref=self.job("s",1,"我明早七点去排练，下午三点去换书")
        day="2026-12-05"
        a=plan(ref,"我明早七点去排练","我07:00去排练","07:00",day)
        b=plan(ref,"下午三点去换书","我15:00去换书","15:00",day)
        for row,tag in ((a,"排练"),(b,"换书")):row["fields"]["tags"]=[tag]
        for partial in ([a], [b], [a, b]):
            self.assertEqual(len(partial), len(interpret(job, {"proposals":partial})["proposals"]))
        for idx in (0,2,-1,True):
            bad={**a,"links":[{"edge_type":"SAME_EPISODE","target_proposal_index":idx}]}
            result=interpret(job,{"proposals":[bad,b]})
            self.assertEqual([0],[v["index"] for v in result["rejected_proposals"]])
            self.assertEqual([b["fields"]["body"]],[v["fields"]["body"] for v in result["proposals"]])
        a["links"]=[{"edge_type":"SAME_EPISODE","target_proposal_index":1}]
        self.s.complete(job,{"proposals":[a,b]})
        def cards():return self.s.service.store.records(context("s"),"memories")
        initial=cards();old=next(m for m in initial.values() if "换书" in m["tags"])
        independent=next(m for m in initial.values() if m!=old)
        job,ref=self.job("s",2,"明天换书改到四点")
        update=plan(ref,"明天换书改到四点","我16:00去换书","16:00",day)
        update["links"]=[{"edge_type":"SUPERSEDES","target_id":old["memory_id"],"target_revision":old["revision"]}]
        bad=copy.deepcopy(update);bad["links"][0]["target_revision"]+=1
        with self.assertRaises(ProposalError):interpret(job,{"proposals":[bad]})
        self.s.complete(job,{"proposals":[update]})
        now=cards()
        self.assertEqual(now[independent["memory_id"]],independent)
        self.assertNotIn(old["memory_id"], now)
        self.assertEqual(self.s.service.store._current(self.s.service.store._db,"role-a","memories",old["memory_id"])["status"],"superseded")
        r=self.s.prepare(context("question"),"question-ref","换书是几点来着")
        self.assertIn("16:00",str(r["public_items"]));self.assertNotIn("15:00",str(r["public_items"]))
        timer=self.s.prepare(context("countdown"),"timer-ref","离换书还要多久")
        self.assertIn("32小时15分钟",str(timer["public_items"]))
        self.s.rpc("turn.append",context("question"),{"op_id":"append-question-ref","user_event_ref":"question-ref",
                   "user_text":"换书是几点来着","assistant_event_ref":"answer-ref","assistant_message_id":"answer-ref",
                   "assistant_text":"当地时间下午 4 点。","completed_at":self.s.at.isoformat()})
        turn=next(t for t in self.s.service.store.records(context("question"),"turns").values() if t["user_event_ref"]=="question-ref")
        self.assertEqual([m["target"] for m in turn["memory_basis"]],[next(k for k,m in now.items() if "16:00" in m.get("canonical_text",""))])
        history=self.s.prepare(context("history"),"history-ref","换书原本定在几点")
        self.assertIn("原定",str(history["public_items"]));self.assertIn("15:00",str(history["public_items"]))
        self.s.append(context("history"),"history-ref","换书原本定在几点","原定15:00去换书。")
        worker=self.s.service.context(self.s.worker,"job.prepare");worker["request_hash"]="mute-history"
        self.s.service.commit(worker,"mute-history",self.s.service.snapshot(worker),[change("feedback","history",{"user_id":"local-user","target":old["memory_id"],"mute":True})])
        hidden=self.s.prepare(context("hidden-history"),"no-old","换书原本定在几点")
        self.assertNotIn("15:00",str(hidden["public_items"]))

    def test_one_lookup_is_registered_owner_scoped_and_excludes_muted(self):
        for s,user,word in [("one","local-user","赤铜"),("two","local-user","青铜"),("three","other","白铜")]:
            q="我今天七点去鉴定"+word+"器"
            job,ref=self.job(s,1,q,user)
            output={"proposals":[plan(ref,q,"我07:00去鉴定"+word+"器","07:00")]}
            self.s.rpc("job.complete",{**self.s.worker,"user_id":user},{"op_id":"done-"+s,"job_id":job["job_id"],"output":output})
        svc=self.s.service;c=svc.context(self.s.worker,"job.prepare");c["request_hash"]="mute"
        svc.commit(c,"mute",svc.snapshot(c),[change("feedback","f",{"target":"two-1","mute":True,"user_id":"local-user"})])
        job,ref=self.job("four",1,"我想补充一件事")
        p={"job_id":job["job_id"],"query":"鉴定铜器"}
        self.s.rpc("job.memory_lookup",{**self.s.worker,"user_id":"other"},p,error="denied")
        result=self.s.rpc("job.memory_lookup",self.s.worker,p)
        self.assertIn("赤铜",str(result))
        self.assertNotIn("白铜",str(result));self.assertNotIn("青铜",str(result))
        self.s.rpc("job.memory_lookup",self.s.worker,p,error="invalid_input")
        reg=svc.snapshot(c)["batches"][job["job_id"]]
        self.assertTrue(reg["memory_lookup_used"])
        self.assertTrue(set(r["memory_id"] for r in result["cards"])<=set(
            r["memory_id"] for r in json.loads(reg["job"]["messages"][1]["content"])["candidates"]))
        self.s.complete(job,{"proposals":[]})

    def test_lookup_adds_new_revision_then_allows_a_grounded_link(self):
        original="我收藏了蓝釉陶盏"
        job,ref=self.job("shelf",1,original)
        self.s.complete(job,{"proposals":[creation(ref,original,"fact",original,[])]})
        text="我今天给它做了保养"
        job,ref=self.job("care",1,text)
        before=json.loads(job["messages"][1]["content"])
        self.assertFalse(before["candidates"])
        result=self.s.rpc("job.memory_lookup",self.s.worker,{"job_id":job["job_id"],"query":"蓝釉陶盏"})
        card,=result["cards"]
        p=creation(ref,text,"event",text,[],canonical_text="蓝釉陶盏，我今天给它做了保养")
        p["links"]=[{"edge_type":"ELABORATES","target_id":card["memory_id"],"target_revision":card["revision"]}]
        self.s.complete(job,{"proposals":[p]})
        db=self.s.service.store._db
        self.assertEqual((1,2),tuple(db.execute("SELECT vis_code,edge_code FROM memory_links").fetchone()))

    def test_no_signal_cross_session_cannot_supersede(self):
        job,ref=self.job("a",1,"我今天早上七点去排练")
        self.s.complete(job,{"proposals":[plan(ref,"我今天早上七点去排练","我07:00去排练","07:00")]})
        job,ref=self.job("b",1,"我今天八点去散步")
        old=json.loads(job["messages"][1]["content"])["candidates"][0]
        row=plan(ref,"我今天八点去散步","我08:00去散步","08:00")
        row["links"]=[{"edge_type":"SUPERSEDES","target_id":old["memory_id"],"target_revision":old["revision"]}]
        outcome=interpret(job,{"proposals":[row]})
        self.assertNotIn("links",outcome["proposals"][0])
        self.assertEqual("links.SUPERSEDES",outcome["downgrades"][0]["field"])
        self.s.complete(job,{"proposals":[row]})
        self.assertEqual("current",self.s.service.store.records(context("a"),"memories")[old["memory_id"]]["status"])

    def test_reschedule_cannot_overwrite_a_different_named_action(self):
        first="我今天早上七点去排练"
        job,ref=self.job("a",1,first)
        self.s.complete(job,{"proposals":[plan(ref,first,"我07:00去排练","07:00")]})
        text="我今天散步改到八点"
        job,ref=self.job("a",2,text)
        old=json.loads(job["messages"][1]["content"])["candidates"][0]
        update=plan(ref,text,"我08:00去散步","08:00")
        update["links"]=[{"edge_type":"SUPERSEDES","target_id":old["memory_id"],"target_revision":old["revision"]}]
        outcome=interpret(job,{"proposals":[update]})
        self.assertNotIn("links",outcome["proposals"][0])
        self.assertEqual("links.SUPERSEDES",outcome["downgrades"][0]["field"])
        self.s.complete(job,{"proposals":[update]})
        self.assertEqual("current",self.s.service.store.records(context("a"),"memories")[old["memory_id"]]["status"])
