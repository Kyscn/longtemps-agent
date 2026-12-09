"""Run the reproduced desktop turns through public RPC, committed storage and the host's actual renderer."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import os
import subprocess
import tempfile
import unittest

from persona_memory.app.demo import Story, context, creation
from persona_memory.consolidation.grounding import _dated_clues, _value_signs, verify_memory
from persona_memory.consolidation.api import interpret, ProposalError
from persona_memory.consolidation.lexicon import DEFAULT, load_override
from persona_memory.consolidation.sources import _time_window

PLAN="我这周六下午三点约了去东门那家青柠咖啡馆看论文"
MOVE="周六临时改期啦，挪到周日上午十点，地点还是青柠咖啡馆"
PLAN_Q="我这周末去咖啡馆改成几点了？"
FIRST="对了，我最近戒冰美式了，改喝热燕麦拿铁。"
SECOND="我不喝燕麦拿铁了，还是无糖可乐好喝"
DRINK_Q=["我想喝点饮料，有什么推荐的吗","你应该是知道我喜欢喝什么"]
AT="2026-12-08T03:23:11.588Z"
SUN="2026-12-13T10:00+08:00"
SAT="2026-12-12T15:00+08:00"
PACK="""import {expressionContext,expressionQuery,hasRecall} from './dist/host/expression.js';
let s='';for await(const c of process.stdin)s+=c; const {c,text,prepared,query}=JSON.parse(s);
const state={c,text,prepared};const main=expressionContext(state,false);state.auditQueries=[query];
const more=(!hasRecall(prepared)||hasRecall(query))?expressionQuery(state,query):'';
console.log(JSON.stringify([main,more].filter(Boolean).join('\\n')));"""
LOG={}

def plan(ref,text,body,when):
    return creation(ref,text,"event",body,[],canonical_text=body,event_time=when,event_date=when[:10],
                    entities=["青柠咖啡馆"],entry_role="plan",plan_state="active")

def preference(ref,text,denied,affirmed):
    row=creation(ref,text,"preference",text,[("user","preference",denied),("user","preference",affirmed)])
    row["fields"]["attributes"][0]["polarity"]="denied"
    return row

class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.story=Story(Path(tmp.name));self.story.at=datetime.fromisoformat(AT)
        self.addCleanup(self.story.service.close);self.turn=0
    def utter(self,text):
        self.turn+=1;self.story.at+=timedelta(minutes=1)
        c=context("main-session",self.turn);ref="said-"+str(self.turn)
        self.story.prepare(c,ref,text)
        self.story.rpc("turn.append",c,dict(op_id="add-"+ref,user_event_ref=ref,user_text=text,assistant_event_ref=ref+"-reply",
                                         assistant_text="收到。",completed_at=self.story.at.isoformat(),public=True))
        return ref
    def commit(self,proposal):
        job=self.story.job("extract",source_session_id="main-session")
        self.story.complete(job,{"proposals":[proposal]})
        return job
    def cards(self):
        return self.story.service.store.records(context("inspect"),"memories")
    def material(self,text,label):
        story=self.story;svc=story.service
        if os.environ.get("RC20_EVIDENCE"):
            self.assertTrue(svc.embedding.prewarm()["ready"])
            ctx=svc.context(story.worker,"embedding.backfill")
            self.assertEqual(0,svc.embedding.backfill(svc.store,ctx,batch_size=8)["remaining"])
        cosines=[]
        similarities=svc.embedding.similarities
        def measured(*args,**kwargs):
            scores,details=similarities(*args,**kwargs)
            cosines.append(dict(scores=scores,provider=details["provider"]))
            return scores,details
        from unittest.mock import patch
        monitor=patch.object(svc.embedding,"similarities",measured)
        monitor.start()
        c=context("fresh-"+label);ref="ask-"+label
        prepared=story.rpc("turn.prepare",c,dict(user_event_ref=ref,user_text=text,recent_public=[],with_inner_state=True,defer_emotion=True,allow_direct_answer=True))
        traces=[svc.last_trace]
        query=story.rpc("memory.query",c,dict(user_event_ref=ref,query={}))
        monitor.stop()
        if svc.last_trace is not traces[0]:traces.append(svc.last_trace)
        fields=("memory_id","selected","grade","reasons","rrf","vector_similarity","provider","decision","relevance_tier")
        candidates=[[{k:m[k] for k in fields if k in m} for m in trace.get("candidates",[])] for trace in traces if isinstance(trace,dict)]
        args=dict(c=c,text=text,prepared=prepared,query=query)
        cp=subprocess.run(["node","--input-type=module","-e",PACK],input=json.dumps(args,ensure_ascii=False),capture_output=True,
                          encoding="utf8",cwd=Path(__file__).resolve().parents[2]/"dsh",check=True)
        box=json.loads(cp.stdout);self.assertLessEqual(len(box.encode()),600)
        LOG[label]=dict(question=text,material=box,candidates=candidates,cosines=cosines,
                        cards={k:dict(body=v.get("body"),event_date=v.get("event_date"),kind=v.get("kind"),status=v.get("status")) for k,v in self.cards().items()})
        return box
    def test_plan_update(self):
        ref=self.utter(PLAN);self.commit(plan(ref,PLAN,PLAN,SAT))
        prior=next(v for v in self.cards().values() if v.get("entry_role")=="plan")
        ref=self.utter(MOVE);job=self.story.job("extract",source_session_id="main-session")
        row=plan(ref,MOVE,"周日上午十点去青柠咖啡馆看论文",SUN)
        row["links"]=[dict(edge_type="SUPERSEDES",target_id=prior["memory_id"],target_revision=prior["revision"])]
        for change in (dict(event_time=SUN.replace("10:00","11:00")),dict(event_time=SAT[:10]+SUN[10:],event_date=SAT[:10]),dict(body="周日上午十点去红杉书店看论文"),dict(body="周日上午十点去青柠咖啡馆看论文编号007"),dict(body="周六上午十点去青柠咖啡馆看论文")):
            with self.subTest(change=change),self.assertRaises(ProposalError):
                interpret(job,{"proposals":[{**row,"fields":{**row["fields"],**change}}]})
        with self.assertRaisesRegex(ProposalError,"entities"):
            interpret(job,{"proposals":[{**row,"fields":{**row["fields"],"entities":["新编地点"]}}]})
        self.story.complete(job,{"proposals":[row]})
        active=[m for m in self.cards().values() if m.get("entry_role")=="plan" and m["status"]=="current"]
        self.assertEqual([SUN],[m["event_time"] for m in active])
        box=self.material(PLAN_Q,"plan-updated");self.assertRegex(box,"周日上午十点|10:00");self.assertNotIn("周六下午三点",box)
    def direct_reschedule(self, action):
        ref=self.utter(PLAN);self.commit(plan(ref,PLAN,PLAN,SAT))
        prior=next(m for m in self.cards().values() if m.get("entry_role")=="plan")
        ref=self.utter(MOVE);body="周日上午十点去青柠咖啡馆看论文"
        row=plan(ref,MOVE,body,SUN)
        row.update(action=action,target_id=prior["memory_id"],expected_revision=prior["revision"])
        self.commit(row)
        active=[m for m in self.cards().values() if m.get("entry_role")=="plan" and m["status"]=="current"]
        self.assertEqual([(SUN,SUN[:10],body)],[(m["event_time"],m["event_date"],m["body"]) for m in active])
    def test_plan_correction_commit(self):
        self.direct_reschedule("correct")
    def test_plan_merge_commit(self):
        self.direct_reschedule("merge")
    def test_plan_before_refinement(self):
        ref=self.utter(PLAN);self.commit(plan(ref,PLAN,PLAN,SAT))
        self.utter(MOVE);box=self.material(PLAN_Q,"plan-fallback")
        self.assertIn("挪到周日上午十点",box)
        self.assertTrue(any(m.get("user_record") and m["event_date"] is None and m["body"]==MOVE for m in self.cards().values()))
    def test_preferences(self):
        ref=self.utter(FIRST);self.commit(preference(ref,FIRST,"冰美式","热燕麦拿铁"))
        ref=self.utter(SECOND);self.commit(preference(ref,SECOND,"不喝燕麦拿铁","无糖可乐"))
        self.assertEqual(2,sum(v.get("kind")=="preference" for v in self.cards().values()))
        for i,q in enumerate(DRINK_Q):
            box=self.material(q,"pref-"+str(i))
            self.assertIn("无糖可乐",box)
            if "热燕麦拿铁" in box:self.assertLess(box.index("无糖可乐"),box.index("热燕麦拿铁"))
    def test_preferences_before_refinement(self):
        self.utter(FIRST);self.utter(SECOND)
        for i,q in enumerate(DRINK_Q):
            box=self.material(q,"pref-fallback-"+str(i))
            self.assertIn("无糖可乐",box)
    def test_weekday_boundaries(self):
        at=datetime.fromisoformat(AT)
        for text,day in (("周日","13"),("周六","12"),("星期天","13"),("礼拜三","09"),("上星期三","02"),("下星期一","14"),("本星期二","08")):
            self.assertEqual(day,_time_window(text,at)["from_inclusive"][8:10])
        for x in ("周年","周末","周期","周围","周到","周全"):self.assertIsNone(_time_window(x,at))
        self.assertEqual({"2026-12-07","2026-12-14"},_dated_clues({"r":["周一"]},{"r":{"at":AT}}))
        utc="2026-12-06T17:30Z";q="这周六上午十点去看展"
        fields=plan("r",q,q,"2026-12-12T10:00+08:00")["fields"]
        verify_memory("create",fields,{"r":[q]},{"r":{"text":q,"at":utc}},None,[])
    def test_polarity_and_override(self):
        for q,value in (("买戒指了","戒指"),("我戒备他","他"),("保持警戒","警戒"),("换了新工作很喜欢","新工作"),("买了断码鞋","断码鞋"),("车停东门","东门"),("停车去了","停车")):
            self.assertEqual({False},_value_signs(q,value))
        for text in ("我最近戒冰美式了","我终于戒冰美式了"):
            self.assertEqual({True},_value_signs(text,"冰美式"))
        compact="我不喝燕麦拿铁改无糖可乐"
        row=preference("r",compact,"燕麦拿铁","无糖可乐")
        verify_memory("create",row["fields"],{"r":[compact]},{"r":{"at":AT,"text":compact}},None,[])
        for q,val,polarity in (("我很喜欢燕麦拿铁","燕麦拿铁","denied"),("我不喝燕麦拿铁","燕麦拿铁","affirmed")):
            fields=creation("r",q,"preference",q,[("user","preference",val)])["fields"];fields["attributes"][0]["polarity"]=polarity
            notes=[]
            verify_memory("create",fields,{"r":[q]},{"r":{"at":AT,"text":q}},None,[],downgrades=notes)
            self.assertEqual((q,[],"attributes"),(fields["body"],fields["attributes"],notes[0]["field"]))
        directory=self.story.workspace;path=directory/"lexicon.override.json"
        self.assertIs(DEFAULT,load_override(directory))
        path.write_text(json.dumps({"schema_version":1,"add":{"negations":["停选"]},"remove":{"negations":["弃用"]}}),encoding="utf8")
        custom=load_override(directory)
        self.assertEqual({True},_value_signs("我停选奶茶","奶茶",custom))
        self.assertEqual({False},_value_signs("我弃用旧菜单","旧菜单",custom))
        self.assertEqual({True},_value_signs("我弃用旧菜单","旧菜单"))
        custom_text="我停选奶茶，改喝果汁。"
        ref=self.utter(custom_text)
        self.commit(preference(ref,custom_text,"奶茶","果汁"))
        for bad in ("{",json.dumps({"add":{"negation_patterns":["["]}})):
            path.write_text(bad,encoding="utf8")
            with self.assertLogs("persona_memory.consolidation.lexicon",level="WARNING"):
                self.assertIs(DEFAULT,load_override(directory))

    def test_tentative_weekday_is_not_a_confirmed_plan(self):
        for note in ("我可能周日上午十点去咖啡馆","我周六还是周日去咖啡馆还没定"):
            self.utter(note)
        box=self.material(PLAN_Q,"plan-uncertain")
        self.assertNotIn("周日上午十点去咖啡馆",box)
        self.assertNotIn("周六还是周日",box)

    def test_agenda_authority_and_date_conflicts(self):
        from persona_memory.retrieval.agenda_utterance import agenda_witness
        from persona_memory.retrieval.query import build_query
        query=build_query(PLAN_Q,{"at":AT},[])
        origin=dict(user_record=True,owner_role="user",event_date=None,source={"at":AT})
        for q in ("我下周三上午十点去咖啡馆","我在2026-12-20上午十点去咖啡馆","我同事周日去咖啡馆","他周日上午十点去咖啡馆","如果我周日能去咖啡馆就好了","我周日去咖啡馆吗？"):
            self.assertFalse(agenda_witness(query,{**origin,"body":q},q),q)
        for owner in ("third_party","uncertain"):
            self.assertFalse(agenda_witness(query,{**origin,"owner_role":owner,"body":MOVE},MOVE))
        self.assertFalse(agenda_witness(query,{**origin,"event_date":"2026-12-20","body":MOVE},MOVE))

if __name__=="__main__":
    try: unittest.main()
    finally:
        if os.environ.get("RC20_EVIDENCE"):
            Path(os.environ["RC20_EVIDENCE"]).write_text(json.dumps(LOG,ensure_ascii=False,indent=2),encoding="utf8")

