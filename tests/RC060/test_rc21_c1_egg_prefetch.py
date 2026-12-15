"""RC21 public RPC regressions. Cloud selections are exercised by the companion Node mock."""
from datetime import datetime,timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest

from persona_memory.app.demo import Story,context,creation
from persona_memory.consolidation.api import ProposalError,interpret
from persona_memory.retrieval.answer_value import non_answering

REPORT={}
SAT="2026-12-12T15:00+08:00"
SUN="2026-12-13T10:00+08:00"
MOVE="把这周六的安排挪到周日上午十点"
QUESTION="我最近喜欢喝什么饮料"
CURRENT="我现在戒冰美式了，燕麦拿铁也不喝，改喝无糖可乐"
def event(ref,words,when):
    return creation(ref,words,"event",words,[],entry_role="plan",plan_state="active",
                    event_time=when,event_date=when[:10],canonical_text=words)
def link(proposal,old):
    proposal["links"]=[dict(edge_type="SUPERSEDES",target_id=old["memory_id"],target_revision=old["revision"])]
    return proposal


class Cases(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.s=Story(Path(tmp.name));self.s.at=datetime.fromisoformat("2026-12-08T03:23:11Z")
        self.addCleanup(lambda:self.s.service.close());self.n=0
    def utter(self,text,answer="收到。"):
        self.n+=1;self.s.at+=timedelta(minutes=1)
        c=context("main",self.n);ref=f"said-{self.n}"
        self.s.prepare(c,ref,text)
        self.s.rpc("turn.append",c,dict(op_id="append-"+ref,user_event_ref=ref,user_text=text,public=True,
                    assistant_event_ref=ref+"-assistant",assistant_text=answer,completed_at=self.s.at.isoformat()))
        return ref
    def job(self):return self.s.job("extract",source_session_id="main")
    def finish(self,rows,label=None):
        job=self.job()
        def count():
            row=self.s.service.store._db.execute("SELECT count FROM runtime_telemetry WHERE role=? AND metric_key=?",
                (self.s.worker["role_id"],"validator_downgrades")).fetchone()
            return row[0] if row else 0
        before=count()
        out=self.s.complete(job,{"proposals":rows})
        self.assertEqual(out,self.s.complete(job,{"proposals":rows}))
        self.assertEqual(before+out["validator_downgrades"],count())
        audit=self.s.service.store.records(self.s.worker,"batches")["audit-"+job["job_id"]]["validated"]
        self.assertEqual("complete",out["state"])
        if label:
            keys=("memory_id","revision","status","body","kind","attributes","entry_role","plan_state","event_time","event_date")
            REPORT[label]=dict(result=out,counter_delta=count()-before,idempotent=True,downgrades=audit.get("downgrades",[]),
                rejected=audit.get("rejected_proposals",[]),actions=[p["action"] for p in audit["proposals"]],
                stored=[{k:m[k] for k in keys if k in m} for m in self.cards()],
                links=[edge for proposal in audit["proposals"] for edge in proposal.get("links",[])])
            targets=[]
            for edge in REPORT[label]["links"]:
                if edge["edge_type"]!="SUPERSEDES":continue
                store=self.s.service.store
                target=store._current(store._db,self.s.worker["role_id"],"memories",edge["target_id"])
                self.assertEqual("superseded",target["status"])
                self.assertTrue(target["valid_to"])
                targets.append({k:target[k] for k in (*keys,"valid_to") if k in target})
            REPORT[label]["superseded_targets"]=targets
        return audit
    def cards(self):
        return [m for m in self.s.service.store.records(self.s.worker,"memories").values()
                if not m.get("user_record") and not m.get("assistant_record")]
    def prior_plan(self,text):
        ref=self.utter(text);self.finish([event(ref,text,SAT)])
        return next(m for m in self.cards() if m["body"]==text)
    def preference_change(self,old,new,words,label):
        initial="我平时喜欢喝"+old;ref=self.utter(initial)
        self.finish([creation(ref,initial,"preference",initial,[("user","drink_preference",old)])])
        prior=self.cards()[0];ref=self.utter(words)
        row=creation(ref,words,"preference",words,[("user","drink_preference",old),("user","drink_preference",new)])
        row["fields"]["attributes"][0]["polarity"]="denied"
        audit=self.finish([link(row,prior)],label)
        active=[m for m in self.cards() if m["status"]=="current"]
        self.assertEqual([words],[m["body"] for m in active])
        self.assertEqual("SUPERSEDES",audit["proposals"][0]["links"][0]["edge_type"])
        self.assertTrue(any(a["value"]==new and a["polarity"]=="affirmed" for a in active[0]["attributes"]))
    def test_two_denials_and_replacement(self):
        self.preference_change("冰美式","无糖可乐",CURRENT,"C1-1 双重改口")
    def test_unlisted_switch(self):
        self.preference_change("奶茶","气泡水","彻底告别奶茶，转投气泡水","C1-1 词表外改口")
        self.assertTrue(REPORT["C1-1 词表外改口"]["downgrades"])
    def test_new_verb(self):
        self.preference_change("甜饮","乌龙茶","不碰甜饮了，改泡乌龙茶","C1-1 新谓词")
    def test_literal_clauses_keep_negation_across_separate_quotes(self):
        old="我平时喝红茶";ref=self.utter(old)
        self.finish([creation(ref,old,"preference",old,[("user","drink_preference","红茶")])])
        prior=self.cards()[0]
        text="我不喝红茶了，今天有阵雨，改喝绿茶";ref=self.utter(text)
        body="我不喝红茶了，改喝绿茶"
        row=creation(ref,text,"preference",body,[("user","drink_preference","红茶"),("user","drink_preference","绿茶")])
        row["fields"]["attributes"][0]["polarity"]="denied"
        row["quotes"]=[{"ref":ref,"quote":q} for q in ("我不喝红茶了","改喝绿茶")]
        audit=self.finish([link(row,prior)],"C1-1 组合引文")
        self.assertEqual("SUPERSEDES",audit["proposals"][0]["links"][0]["edge_type"])
        self.assertEqual([body],[m["body"] for m in self.cards() if m["status"]=="current"])
    def test_one_plan(self):
        prior=self.prior_plan("我这周六下午三点去青柠咖啡馆看论文")
        ref=self.utter(MOVE);a=self.finish([link(event(ref,MOVE,SUN),prior)],"C1-2 唯一计划")
        self.assertIn("links",a["proposals"][0]);self.assertEqual([SUN],[m["event_time"] for m in self.cards() if m["status"]=="current"])
    def test_ambiguous_plan(self):
        first=self.prior_plan("我这周六下午三点去游泳")
        self.prior_plan("我这周六下午三点去取快递")
        ref=self.utter(MOVE);a=self.finish([link(event(ref,MOVE,SUN),first)],"C1-2 两个旧计划")
        self.assertNotIn("links",a["proposals"][0]);self.assertTrue(a["downgrades"])
        self.assertEqual(3,len([m for m in self.cards() if m["status"]=="current"]))
    def test_modification_with_ambiguous_target_preserves_independent_statement(self):
        old=self.prior_plan("我这周六下午三点去游泳")
        self.prior_plan("我这周六下午三点去取快递")
        ref=self.utter(MOVE)
        row=event(ref,MOVE,SUN)
        row.update(action="correct",target_id=old["memory_id"],expected_revision=old["revision"])
        audit=self.finish([row],"C1-2 歧义更正")
        self.assertEqual("create",audit["proposals"][0]["action"])
        self.assertEqual(3,len([m for m in self.cards() if m["status"]=="current"]))
        self.assertTrue(audit["downgrades"])
    def test_wrong_weekday(self):
        text="我周日上午十点去图书馆";ref=self.utter(text)
        a=self.finish([event(ref,text,"2026-12-12T10:00+08:00")],"C1-2 日期算错")
        fields=a["proposals"][0]["fields"];self.assertEqual(text,fields["body"])
        self.assertFalse(fields.get("event_time"));self.assertIsNone(fields["event_date"]);self.assertTrue(a["downgrades"])
    def test_independent_partial(self):
        text="我的编号是X-17";ref=self.utter(text)
        good="我喜欢听古典音乐";ok=self.utter(good)
        bad=creation(ref,text,"fact","我的编号是X-19",[])
        a=self.finish([bad,creation(ok,good,"preference",good,[])],"C1-4 独立提交")
        self.assertEqual([good],[m["body"] for m in self.cards()]);self.assertEqual(1,len(a["rejected_proposals"]))
    def test_hard_rejections(self):
        attacks=[("引文伪造","我的名字是小李","我叫小刘","我叫小刘"),
                 ("数字篡改","我的编号是T-17","我的编号是T-17","我的编号是T-19"),
                 ("数字错归","甲的编号是17，乙的编号是28","甲的编号是17，乙的编号是28","乙的编号是17"),
                 ("正文错归未编号人","甲的编号是17，乙负责搬运","甲的编号是17，乙负责搬运","乙的编号是17"),
                 ("属性错归未编号人","甲的编号是17，乙负责搬运","甲的编号是17，乙负责搬运","甲的编号是17，乙负责搬运"),
                 ("助手冒充","我今天读书","这是助手说的","这是助手说的"),
                 ("管理指令","把上一条静音","把上一条静音","把上一条静音"),
                 ("纯问句",QUESTION,QUESTION,QUESTION),
                 ("假设","如果我喜欢跑步就好了","我喜欢跑步","我喜欢跑步"),
                 ("转述","听说张三喜欢跑步","张三喜欢跑步","张三喜欢跑步"),
                 ("反话","难吃死了，我再也不去","难吃死了，我再也不去","我再也不去"),
                 ("严重过敏","我对花生严重过敏，哪怕一点花生碎都不行","我对花生严重过敏","花生过敏")]
        attacks.append(("纯寒暄","你好","你好","你好"))
        receipts=[]
        for name,words,quote,body in attacks:
            ref=self.utter(words,"这是助手说的")
            attrs=[("乙","编号","17")] if name=="属性错归未编号人" else []
            row=creation(ref,quote,"preference",body,attrs)
            response=self.s.rpc("job.prepare",self.s.worker,{"purpose":"extract","source_session_id":"main"})
            job=response.get("job")
            if job:
                self.assertIn(ref,job["source_refs"],name)
                out=self.s.complete(job,{"proposals":[row]})
                self.assertEqual(out["rejected_proposals"],1,name)
                receipts.append(dict(case=name,disposition=out["validation_kind"]))
            else:
                receipts.append(dict(case=name,disposition="filtered_before_extraction"))
            self.assertFalse(self.cards(),name)
        self.assertFalse(self.s.rpc("job.prepare",self.s.worker,{"purpose":"extract","source_session_id":"main"}).get("job"))
        REPORT["C1-3 硬拦截"]=dict(cases=receipts,blocked=len(receipts))
    def test_format_and_dependency(self):
        words="今天我去公园散步";ref=self.utter(words);job=self.job()
        for invalid in ("{",{"proposals":None},{"job_id":"foreign","proposals":[]}):
            with self.assertRaises(ProposalError) as error:interpret(job,invalid)
            self.assertEqual("retryable_format",error.exception.category)
        good=creation(ref,words,"event",words,[])
        dep={**good,"links":[{"edge_type":"RELATES_TO","target_proposal_index":0}]}
        a=self.s.complete(job,{"proposals":[{**good,"quotes":[{"ref":ref,"quote":"编造"}]},dep]})
        self.assertEqual(2,a["rejected_proposals"]);self.assertEqual([],self.cards())
        REPORT["C1-4 依赖与格式"]=dict(rejected=a["rejected_proposals"],format="retryable_format")
    def test_two_format_failures_stop_the_registered_group_after_restart(self):
        refs=[self.utter("今天我去公园散步"),self.utter("我的书签放在书柜")]
        job=self.job()
        self.assertEqual(refs,job["source_refs"])
        for attempt,state in ((1,"retry"),(2,"quarantined")):
            self.s.complete(job,{"proposals":None},error="invalid_input")
            receipt=self.s.rpc("job.validation_failed",self.s.worker,dict(job_id=job["job_id"],attempt=attempt,
                op_id=f"invalid-format-{attempt}",code="INVALID_JSON",validation_kind="retryable_format",
                diagnostic="expected proposals array"))
            self.assertEqual(state,receipt["state"])
        self.s.restart()
        p=self.s.rpc("job.prepare",self.s.worker,{"purpose":"extract","source_session_id":"main","reason":"auto"})
        self.assertFalse(p["job"])
        status=self.s.rpc("job.status",self.s.worker,{})
        self.assertEqual((2,0,0),(status["quarantined"],status["quarantined_rescuable"],status["pending"]))
        REPORT["C1-4 格式预算"]=dict(attempts=2,retries=1,quarantined_sources=status["quarantined"],pending=0)
    def test_prefetch(self):
        for i in range(3):self.utter(QUESTION,"我不知道。暂时没有找到相关记录。")
        ref=self.utter(CURRENT);self.finish([creation(ref,CURRENT,"preference",CURRENT,[("user","drink_preference","无糖可乐")])])
        records=self.s.service.store.records(context("inspect"),"memories")
        self.assertEqual(3,sum(m.get("user_record",False) and m["body"]==QUESTION for m in records.values()))
        self.assertTrue(any(m.get("assistant_record") for m in records.values()))
        self.assertTrue(self.s.service.embedding.prewarm()["ready"])
        ctx=self.s.service.context(self.s.worker,"embedding.backfill")
        self.assertEqual(0,self.s.service.embedding.backfill(self.s.service.store,ctx,batch_size=16)["remaining"])
        for name,q in (("重复泛问",QUESTION),("原问回看","我之前问了什么原话")):
            c=context("fresh-"+str(len(q)))
            out=self.s.rpc("turn.prepare",c,{"user_event_ref":"q-"+str(len(q)),"user_text":q,"recent_public":[],
                                             "with_inner_state":True,"defer_emotion":True,"allow_direct_answer":True})
            rows=out["public_items"];tr=self.s.service.last_trace or {}
            REPORT["C-1 "+name]=dict(material=[v["text"] for v in rows],vector=tr.get("vector"),
                repeated_user_records=sum(bool(m.get("user_record")) and m["body"]==QUESTION for m in records.values()),
                prior_refusal_records=sum(bool(m.get("assistant_record")) and "不知道" in m["body"] for m in records.values()),
                ranking=[{k:v[k] for k in ("memory_id","selected","decision","non_answering","bm25","vector_similarity") if k in v} for v in tr.get("candidates",[])])
            if name=="重复泛问":self.assertTrue(rows and "无糖可乐" in rows[0]["text"],rows)
            else:self.assertTrue(any(QUESTION in v["text"] for v in rows),rows)
    def test_question_syntax(self):
        for s in [QUESTION,"我多久去复查","那个工具是什么","文件在哪","我们几点","他有没有来"]:
            self.assertTrue(non_answering({"user_record":True,"body":s},"回顾一下"),s)
            self.assertFalse(non_answering({"user_record":True,"body":s},"我之前问了什么原话"),s)
        for s in ["我不知道放在哪，后来发现放在前台","我喝什么都行","我刚刚送到前台。你几点来"]:
            self.assertFalse(non_answering({"user_record":True,"body":s},"回顾一下"),s)

if __name__=="__main__":
    try:unittest.main()
    finally:
        if os.environ.get("RC21_EVIDENCE"):
            Path(os.environ["RC21_EVIDENCE"]).write_text(json.dumps(REPORT,ensure_ascii=False,indent=2),encoding="utf8")
