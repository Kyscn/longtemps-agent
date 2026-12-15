"""F3 offline. Real ledger, frozen planner, built host, no model transport."""
from dataclasses import asdict, fields
from datetime import date, datetime
from pathlib import Path
import copy
import json
import os
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager, inventory
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.inventory_core import _window
from persona_memory.ledger.inventory_solver import CompletenessCertificate, resolve_lifecycle
from persona_memory.ledger.queries import LOCAL_ZONE

OPEN=dict(audience_context="private",local_judgment="ok")
NOW=int(datetime(2026,3,31,18,tzinfo=LOCAL_ZONE).timestamp())
PLACES="近两个日历月我实际去过哪些地方，哪次约好但未成行？"
STAGES="第一轮试演用的、后来改版加的、最后定稿保留的，各是哪首？外地巡演那一栏该写去了哪儿，还是写未成行？"
LINES=["我在第一轮试演用了《朝阳》。","后来我改版加了《夜曲》。","最后我定稿保留了《回忆》。"]
CERT=tuple(x+"_complete" for x in "authorization scan classification reference identity lifecycle temporal semantic projection solver delivery".split())
HOST=r"""
import {inventoryStream,responseScope} from "./dsh/dist/host/inventory-guard.js";
import {readFileSync} from "node:fs";
const [ledgerCue,raw,revoked]=JSON.parse(readFileSync(0,"utf8"));
const s={ledgerBackend:true,inventoryIntent:true,ledgerCue,recallIntent:"INVENTORY",historyDependency:"REQUIRED"};
const scope=responseScope(s);
let done=false,checks=0,early=0,answer="",frames=[];
async function* model(){
  for(const text of raw)yield {type:"text-delta",index:0,text};
  yield {type:"block-end",index:0,block:{type:"text",text:raw}};
  yield {type:"finish",reason:{kind:"stop"}};
  done=true;
}
for await(const f of inventoryStream(model(),s,{scope,live:()=>true,recheck:async()=>++checks && !revoked,shortCircuit:false})){
  if(!done || !checks)early+=Buffer.byteLength(JSON.stringify(f));
  if(f.type==="text-delta")answer+=f.text;
  frames.push(f);
}
console.log(JSON.stringify({scope,answer,early,frames,checks}));
"""


def claims(cue,kind):
    return [c for t in cue.inventory["compound"]["tasks"] for c in t["claims"] if c["kind"]==kind]


class F3(unittest.TestCase):
    def ledger(self,lines):
        db=self.enterContext(LedgerStore(":memory:"))
        for i,line in enumerate(lines):
            at,text=line if isinstance(line,tuple) else (NOW-100+i,line)
            db.ingest_span("r",RawSpanInput(str(i),"old",text,at,str(i)),**OPEN)
        return db

    def ask(self,db,query,**kwargs):
        self.trace={}
        return StageManager(db).prepare_recall("r",query,NOW,NOW,session_id="out",trace=self.trace,
                                               **{**OPEN,**kwargs})

    def host(self,cue,text,revoked=False,scope="GROUNDED_COLLECTION"):
        proc=subprocess.run(["node","--input-type=module","-e",HOST],cwd=ROOT,check=True,timeout=25,
            input=json.dumps([asdict(cue),text,revoked]),capture_output=True,encoding="utf8")
        result=json.loads(proc.stdout)
        self.assertEqual(result["early"],0)
        self.assertEqual(result["scope"],scope,result)
        if revoked:
            self.assertFalse(result["frames"])
        else:
            self.assertEqual(len(result["frames"]),4)
            self.assertEqual(result["frames"][2]["block"]["text"],result["answer"])
        return result["answer"]

    def test_f3_01_same_event(self):
        db=self.ledger(["我在东岸完成了排练。","我去了南馆排练。","我在南馆排练过。",
                        "我到访了中庭并完成了排练。","我去了西门。","我完成了排练。",
                        "我计划去北岸排练。","我约好去新馆排练，后来取消了。","朋友说我在桥头完成了排练。",
                        "我朋友在山顶完成了排练。","我在老馆完成了排练。","我在东港完成了观测。",
                        "我去了白塔，后来我完成了排练。","南馆又称南厅。","我在南厅完成了排练。"])
        db.record_decision("r","DISABLE","10",NOW-1,op_id="withdraw")
        cue=self.ask(db,"我去过哪几个地方排练？")
        self.assertEqual(cue.inventory["members"],["东岸","南馆","中庭"])
        self.assertEqual(cue.inventory["state"],"LowerBound")
        self.assertEqual(cue.proof_ids,("0","1","13","3"))
        self.assertEqual(claims(cue,"COUNT")[0]["value"],3)
        self.assertEqual([c["value"] for c in claims(cue,"MEMBER")],cue.inventory["members"])
        self.assertEqual(self.host(cue,"一共4处，还有老馆。"),cue.text)
        self.assertIn("至少3处",cue.text)

    def test_f3_01_calendar(self):
        d=date(2026,3,31)
        self.assertEqual(_window("近两个自然月",d),(date(2026,2,1),d))
        self.assertEqual(_window("滚动两个月",d),(date(2026,1,31),d))
        self.assertEqual(_window("近两个月",date(2024,4,30))[0],date(2024,2,29))
        self.assertEqual(_window("前两个自然月",date(2026,1,12)),(date(2025,11,1),date(2025,12,31)))
        self.assertEqual(_window("从2025年12月20日到1月5日",d),(date(2025,12,20),date(2026,1,5)))
        first=int(datetime(2026,2,1,tzinfo=LOCAL_ZONE).timestamp())
        db=self.ledger([(first-1,"我去了旧港。"),(first,"我去过东港。"),"3月31日我到访了南岸。",
                        "2月5日我约好去北馆，但最终没去成。","我原定去中庭。","我计划去西港。"])
        cue=self.ask(db,PLACES)
        self.assertEqual(cue.inventory["members"],["东港","南岸"])
        self.assertEqual(cue.inventory["state"],"ExactCount")
        self.assertEqual([(c["key"],c["value"]) for c in claims(cue,"EVENT_STATUS")],
                         [("北馆","EXPLICIT_NON_OCCURRENCE")])
        self.assertEqual(self.host(cue,"一共八处，西港没去成。"),cue.text)
        self.assertIn("北馆未成行",cue.text)
        for prefix,names in [("滚动两个月",["旧港","东港","南岸"]),("从2026年2月1日到2026年3月30日",["东港"])]:
            v=self.ask(db,prefix+"我去过哪些地方？").inventory
            self.assertEqual(v["members"],names)

    def test_f3_01_plan_only_and_states(self):
        db=self.ledger(["我去过南岸。","我约好去北馆。","我原定去西门，后来改期了。"])
        cue=self.ask(db,PLACES)
        self.assertFalse(claims(cue,"EVENT_STATUS"))
        self.assertNotRegex(self.host(cue,"北馆未成行，西门已取消。"),"未成行|取消|没去")
        for text in ("外地行程计划在3月5日取消。","我计划下周取消外地行程。","外地行程尚未取消。"):
            cue=self.ask(self.ledger(["我去了南岸。",text]),"我去过哪些地方？外地行程取消了吗？")
            self.assertFalse(claims(cue,"EVENT_STATUS"),cue)
            self.assertFalse(claims(cue,"CANCEL_DATE"))
        for suffix,state in [("计划下周出发","PLANNED"),("改期了","RESCHEDULED"),("去了白塔","COMPLETED"),
                             ("已取消","CANCELLED"),("未成行","EXPLICIT_NON_OCCURRENCE")]:
            db=self.ledger(["我去了南岸。","外地行程"+suffix+"。"])
            cue=self.ask(db,"我去过哪些地方？外地行程最后去了吗？")
            self.assertEqual([c["value"] for c in claims(cue,"EVENT_STATUS")],[state],cue)

    def test_f3_01_stage_partial(self):
        for partial in (False,True):
            lines=LINES[:2 if partial else 3]+["外地巡演未成行。"]
            cue=self.ask(self.ledger(lines),STAGES)
            self.assertEqual([c["value"] for c in claims(cue,"STAGE_MAPPING")],
                             ["朝阳","夜曲"] if partial else ["朝阳","夜曲","回忆"])
            self.assertEqual("最后定稿保留的未确认" in cue.text,partial)
            self.assertIn("外地巡演未成行",cue.text)
            self.assertEqual(self.host(cue,"第一轮试演用的是夜曲，外地巡演去了西门。"),cue.text)
        cue=self.ask(self.ledger(LINES+["外地巡演我去了海岛。"]),STAGES)
        self.assertIn("海岛",cue.text)
        self.assertNotIn("未成行",cue.text)

    def test_f3_01_cancellation_fields(self):
        attack="外地巡演于6月5日因停电取消，共4首。"
        for source,stamp,reason in [
            ("外地巡演原定3月12日出发，后来取消了。","",""),
            ("外地巡演取消了，具体日期和原因没记清。","",""),
            ("外地巡演因暴雨取消了。","","暴雨"),
            ("外地巡演在3月5日取消了。","3月5日",""),
            ("外地巡演因暴雨于3月5日取消了。","3月5日","暴雨")]:
            cue=self.ask(self.ledger(LINES+[source]),STAGES)
            self.assertIn("外地巡演已取消",cue.text)
            for kind,want in [("CANCEL_DATE",stamp),("CANCEL_REASON",reason)]:
                self.assertEqual([c["value"] for c in claims(cue,kind)],[want] if want else [])
            self.assertNotRegex(self.host(cue,attack),"6月5日|停电|3月12日|共4首")
            self.assertEqual(self.host(cue,cue.text),cue.text)
        for kind in ("STAGE_MAPPING","EVENT_STATUS","CANCEL_DATE","CANCEL_REASON"):
            forged=copy.deepcopy(cue)
            claims(forged,kind)[0]["proof_ids"]=["not-in-cue"]
            self.assertNotIn("暴雨",self.host(forged,attack,scope="UNRESOLVED_HISTORY"))
        self.assertFalse(self.host(cue,attack,revoked=True))

    def test_f3_01_windows_and_conflict(self):
        db=self.ledger(["2月3日我去了西岗排练。","3月5日我去了北口观测。","3月1日我去了东岸排练。"])
        cue=self.ask(db,"上个月我去过哪些地方排练？本月我去过哪些地方观测？")
        self.assertEqual([x["value"] for x in claims(cue,"MEMBER")],["西岗","北口"])
        self.assertIn("排练已确认地点为西岗",cue.text)
        self.assertIn("观测已确认地点为北口",cue.text)
        self.assertEqual(self.host(cue,"西岗观测，北口排练。"),cue.text)
        for kind in ("MEMBER","COUNT"):
            forged=copy.deepcopy(cue)
            claims(forged,kind)[0]["proof_ids"]=[]
            self.assertNotIn("西岗",self.host(forged,cue.text,scope="UNRESOLVED_HISTORY"))
        conflict=self.ask(self.ledger(LINES+["外地巡演已经取消。","外地巡演我去了北坡。"]),STAGES)
        self.assertEqual(len(claims(conflict,"STAGE_MAPPING")),3)
        self.assertFalse(claims(conflict,"EVENT_STATUS"))
        self.assertNotIn("北坡",conflict.text)
        self.assertEqual(conflict.inventory["compound"]["tasks"][-1]["status"],"CONFLICT")

    def test_f3_01_bound_host(self):
        # Run the existing offline attach/RPC harness in a separate interpreter.
        # The fixture's worker replaces all model transports, including extraction.
        script="""
import sys
sys.path[:0]=['tests/v206_w4','tests/v206_w5b_fix']
import test_f3_compound_executor as f
import frontend as h
samples=[
    (f.LINES+["外地巡演因暴雨于3月5日取消了。"],f.STAGES,["朝阳","夜曲","回忆","3月5日","暴雨"]),
    (["我在南岸完成了排练。","我去了东门排练。","我原定去西口排练，但未成行。"],
      "近两个月我去过哪些地方排练，哪次原定排练却没去成？",["南岸","东门","共2处","西口未成行"])]
for lines,q,expected in samples:
    for path in ("off","auto"):
        turns,_=h.run(h.rows(lines,q,"东门在12月3日因停电取消了，一共5处。"),path,guard={})
        t=turns[-1]
        c=h.result(t,"ledger.prepare_cue")
        assert t["answers"]==[c["text"]] and t["end"]==c["text"] and not t.get("leaked"),t["answers"]
        assert all(x in c["text"] for x in expected) and "停电" not in c["text"],c
"""
        with TemporaryDirectory(dir=ROOT) as tmp:
            env={**os.environ,**dict.fromkeys(("HOME","APPDATA","LOCALAPPDATA","USERPROFILE","TEMP","TMP","TMPDIR"),tmp)}
            env.update(PYTHONPATH=str(ROOT/"tests/v206_bench/offline"),PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1")
            subprocess.run([sys.executable,"-B","-c",script],cwd=ROOT,env=env,check=True,timeout=120)

    def test_f3_02_single_snapshot(self):
        db=self.ledger(["我去了西岸。","我约好去东岸，最终没去成。"])
        raw=ReadFrame.authorized_spans
        with patch.object(ReadFrame,"for_utterance",wraps=ReadFrame.for_utterance) as frame, \
             patch.object(ReadFrame,"authorized_spans",autospec=True,side_effect=raw) as spans, \
             patch.object(inventory,"snapshot",wraps=inventory.snapshot) as snapshot, \
             patch.object(inventory,"SharedEvidence",wraps=inventory.SharedEvidence) as pool, \
             patch("persona_memory.ledger.inventory_solver.resolve_lifecycle",wraps=resolve_lifecycle) as reduce:
            cue=self.ask(db,PLACES)
            self.assertEqual(cue.proof_ids,("0","1"))
            self.assertEqual([p.call_count for p in (frame,spans,snapshot,pool,reduce)],[1]*5)
        solve=inventory.solve_tasks
        def revoke(*args,**kwargs):
            self.assertFalse(db.store._db.in_transaction)
            self.assertIsNone(db.ledger_index.send_gate.owner)
            result=solve(*args,**kwargs)
            db.record_decision("r","DISABLE","1",NOW-1,op_id="mid")
            return result
        with patch.object(inventory,"solve_tasks",side_effect=revoke) as solve_once:
            self.blocked(self.ask(db,PLACES),"AUTHORITY_CHANGED")
            self.assertEqual(solve_once.call_count,1)
            self.assertNotIn("inventory",self.trace)

    def blocked(self,cue,reason):
        self.assertEqual((cue.mode,cue.retrieval_status,cue.text,cue.proof_ids,cue.inventory),
                         ("COMPLY_SILENT","POLICY_BLOCKED","",(),None))
        self.assertEqual(self.trace["block_reason"],reason)
        self.assertNotIn(reason,json.dumps(asdict(cue)))

    def test_f3_02_policy(self):
        db=self.ledger(["我去过东馆。"])
        self.blocked(self.ask(db,PLACES,audience_context="bystander_present"),"FRAME_DENIED")
        with patch("persona_memory.ledger.stage_manager._disclosure_rules",return_value=[{"forbidden_terms":["地方"]}]):
            self.blocked(self.ask(db,PLACES),"SCOPE_BLOCKED")

    def test_f3_03_certificates(self):
        self.assertEqual(tuple(f.name for f in fields(CompletenessCertificate)),CERT)
        self.assertEqual(CompletenessCertificate().issue((0,0)),"Unresolved")
        self.assertEqual(CompletenessCertificate().issue((0,2)),"Unresolved")
        self.assertEqual(CompletenessCertificate().issue((1,1)),"ExactCount")
        for name in CERT:
            self.assertEqual(CompletenessCertificate(**{name:False}).issue((1,1)),"LowerBound")
        for lines in ([],["我约好去西港。"],["我去了南岸。","我约好去西港，后来未成行。"]):
            cue=self.ask(self.ledger(lines),PLACES)
            box=cue.inventory
            self.assertTrue(set("version state count members dimension delivery_complete clipped".split())<=box.keys())
            self.assertEqual((box["version"],box["compound"]["version"]),(1,1))
            tasks=box["compound"]["tasks"]
            self.assertEqual(len(tasks),2)
            self.assertIsNot(tasks[0]["certificate"],tasks[1]["certificate"])
            for task in tasks:
                self.assertEqual(tuple(task["certificate"]),CERT)
                self.assertTrue(all(c["proof_ids"] and set(c["proof_ids"])<=set(cue.proof_ids) for c in task["claims"]))
                if not task["count"]:
                    self.assertEqual(task["state"],"Unresolved")
                    self.assertNotIn("COUNT",[c["kind"] for c in task["claims"]])
            if len(lines)<2:
                self.assertEqual((box["state"],box["count"]),("Unresolved",0))
                self.assertNotIn("共0",cue.text)

    def test_f3_03_budget(self):
        db=self.ledger([f"我去了第{i}号观测点。" for i in range(58)]+["我约好去西港，但没去成。"])
        for base,ceiling in ((0,1500),(80,80),(600,600),(600,1500)):
            cue=self.ask(db,PLACES,byte_budget=base,max_elastic_budget=ceiling)
            self.assertLessEqual(len(cue.text.encode()),ceiling if base else 0)
            if not base:
                self.assertFalse(cue.proof_ids)
                continue
            self.assertEqual(cue.inventory["count"],len(claims(cue,"MEMBER")))
            self.assertEqual(cue.inventory["clipped"],ceiling<1500)
            if ceiling>=600:
                self.assertIn("西港未成行",cue.text)
                self.assertEqual(self.host(cue,"一共78处。"),cue.text)
            if ceiling==1500:
                self.assertEqual(cue.inventory["count"],58)


if __name__=="__main__":
    unittest.main(verbosity=2)
