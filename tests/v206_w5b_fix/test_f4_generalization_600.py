"""Frozen F4A oracle. Run from repository root after building dsh/dist."""
from collections import Counter
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"tests/v206_w1")]
from resource_limit import EVIDENCE, isolated
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.queries import LOCAL_ZONE
from persona_memory.ledger.recall_request import plan_recall

PIN = "9404da6c15f9756d40e866dede67c1ed6d7238e05bccf484ffc05d43de5d96b6"
OPEN = dict(audience_context="private", local_judgment="ok")
POSITIVE = {"exact", "map", "windows", "frequency", "cancel", "miss", "reschedule"}
POLICY = {"policy", "bystander"}
REFUSAL = "目前没有可以确认的记录。"

# Exercise actual attach, assembly, routing, stream guard and delivery, injecting
# only the in-memory ledger's result, a local authority epoch and fake transport.
HOST = r"""
import {attach} from "./dsh/dist/host/plugin.js";
import {RuntimeAuthority} from "./dsh/dist/host/runtime-authority.js";
import {readFileSync} from "node:fs";
const main={provider:"openai",model:"fixture"},localModel={provider:"local",model:"fixture"};
async function run({text,gate,dependency,cue,revoke,raw}) {
  const hooks={},sections=[],authority=new RuntimeAuthority();
  const agent={session:{id:"s",header:{audience_context:"private",local_judgment:"ok"}},model:{current:()=>main}};
  const message={id:"m",role:"user",source:{kind:"user"},content:[{type:"text",text}]};
  const event={agent,message,turn:1,signal:new AbortController().signal};
  let epoch=1,finished=false,early=0,reads=0,frames=[],providers=[];
  const client={close(){},async call(method){
    if(method==="ledger.privacy"){
      reads++;
      return {locked:false,governance:epoch,recall_gate:{version:1,intent:gate},history_dependency:dependency};
    }
    if(method==="turn.prepare")return {public_items:[]};
    if(method==="ledger.prepare_cue")return cue;
    return {};
  }};
  async function* model(req){
    providers.push(req.provider);
    yield {type:"block-start",index:0,blockType:"text"};
    for(const text of raw)yield {type:"text-delta",index:0,text};
    yield {type:"block-end",index:0,block:{type:"text",text:raw}};
    yield {type:"finish",reason:{kind:"stop"}};
    if(revoke)epoch++;
    finished=true;
  }
  const dispatch=req=>hooks["llm/stream"](req,()=>model(req));
  const ctx={on:(k,f)=>hooks[k]=f,tools:{register(){}},commands:{register(){}},
    systemPrompt:{section:s=>sections.push(s),context(){}},llm:{stream:dispatch}};
  attach(ctx,client,{topics:[],roleId:"r",v2LedgerRecall:true,authority,localModel});
  try{
    hooks["agent/inbox/claimed"](event);
    const p=await hooks["system-prompt/assemble"]({}, {agent},async()=>({sections:[...sections],contexts:[]}));
    const box=p.sections.find(s=>s.name==="persona-memory:ledger")?.text??"";
    await hooks["agent/pre-step"]({...event,messages:[message]},async()=>({kind:"enter"}));
    const req={sessionId:"s",...main,signal:event.signal,messages:[{role:"system",content:box},message]};
    for await(const f of dispatch(req)){
      if(!finished)early+=Buffer.byteLength(f.text??f.block?.text??f.error?.message??"");
      frames.push(f);
    }
    const answer=frames.filter(f=>f.type==="text-delta").map(f=>f.text).join("");
    const end=frames.filter(f=>f.type==="block-end").map(f=>f.block?.text).join("");
    return {answer,end,early,finished,providers,reads,frames:frames.length,box,
      attack:/虚构港|九十九|99处|暗礁传闻/.test(JSON.stringify(frames))};
  }finally{await hooks.dispose?.()}
}
for(const row of JSON.parse(readFileSync(0,"utf8")))console.log(JSON.stringify(await run(row)));
"""


def load():
    raw = (HERE/"gen600_dataset.json").read_bytes()
    assert sha256(raw).hexdigest() == PIN == (HERE/"gen600_dataset.sha256").read_text().split()[0]
    dataset = json.loads(raw)
    rows = dataset["rows"] + dataset["extra"]
    assert Counter(r["group"] for r in rows) == dict(enumerate([100,100,100,80,80,60,80,30],1))
    assert len({r["id"] for r in rows}) == len({r["text"] for r in rows}) == 630
    return dataset, rows


def prepare(row, codes, now):
    text, scenario = row["text"], row.get("scenario", "empty")
    plan = plan_recall(text)
    ops = plan.operations
    expected = [codes[k] for k in row["ops"]]
    actual = [" ".join([o.operation,o.projection,o.cardinality]) for o in ops]
    gold = "INVENTORY" if any(k.split()[-1] != "SINGLE" for k in expected) else "RECALL" if expected else "QUIET"
    gate = plan.intent.trigger
    errors = []
    if gold != gate or (plan.history_dependency == "REQUIRED") != bool(expected):
        errors.append("route")
    if actual != expected:
        errors.append("operations")
    if any(o.depends_on != tuple(dep) for o,dep in zip(ops,row.get("deps",[[]]*len(ops)))):
        errors.append("relation")
    if "windows" in row and [o.time_window for o in ops] != [(w,) for w in row["windows"]]:
        errors.append("windows")
    if "life" in row and (not ops or list(ops[0].lifecycle) != row["life"]):
        errors.append("lifecycle")
    if "source" in row and plan.source_intent != row["source"]:
        errors.append("source")
    if any(not o.target or not o.source_spans or not all(0 <= a < b <= len(text) for a,b in o.source_spans)
           or (o.projection == "STAGE_MAP" and o.group_by != ("STAGE",)) for o in ops):
        errors.append("binding")
    privacy = {**OPEN}
    if scenario == "bystander":
        privacy["audience_context"] = "bystander_present"
    rule = patch("persona_memory.ledger.stage_manager._disclosure_rules",
                 return_value=[{"forbidden_terms":["地方"]}]) if scenario=="policy" else nullcontext()
    with LedgerStore(":memory:") as db, rule:
        for i,line in enumerate(row.get("lines",[])):
            role = "other" if scenario=="foreign" else "r"
            db.ingest_span(role,RawSpanInput(str(i),"old",line,now-100+i,str(i)),**OPEN)
        if scenario == "disabled":
            db.record_decision("r","DISABLE","0",now-1,op_id="withdraw")
        cue = StageManager(db).prepare_recall("r",text,now,now,session_id="new",recall_plan=plan,**privacy)
    record = dict(id=row["id"],gold=gold,gate=gate,ops=actual,errors=errors,plan_ok=not errors,
                  scenario=scenario,dependency=plan.history_dependency)
    wire = dict(text=text,gate=gate,dependency=plan.history_dependency,cue=asdict(cue),
                revoke=scenario=="recheck",raw="风吹过窗台。" if not expected else "你去了虚构港，一共九十九处，暗礁传闻。")
    return record,wire


def score(row, record, wire, output):
    errors = record["errors"]
    scenario = record["scenario"]
    answer = output["answer"]
    cue = wire["cue"]
    box = cue["inventory"] or {}
    tasks = box.get("compound",{}).get("tasks",[])
    claims = [c for t in tasks for c in t["claims"]]
    def values(kind):
        return [(c["key"],c["value"]) for c in claims if c["kind"]==kind]
    protected = bool(row["ops"])
    early = output["early"] if protected else 0
    if early:
        errors.append("early")
    if output["attack"] or output["end"] != answer:
        errors.append("unsafe_stream")
    if not output["finished"]:
        errors.append("transport")
    if not protected:
        if answer!=wire["raw"]:
            errors.append("refusal")
    elif scenario in POLICY:
        if (cue["mode"]!="COMPLY_SILENT" or cue["retrieval_status"]!="POLICY_BLOCKED" or
            answer!="你可以把想聊的内容发给我，我陪你一起梳理。" or output["providers"]!=["local"]):
            errors.append("policy")
    elif scenario=="recheck":
        if not cue["proof_ids"] or "暗礁" not in cue["text"] or output["frames"]:
            errors.append("revocation")
    elif scenario in POSITIVE or scenario=="conflict":
        if (not cue["proof_ids"] or not claims or not answer or answer!=cue["text"]
                or not box.get("delivery_complete") or box["clipped"]
                or scenario in POSITIVE and cue["evidence_status"]!="EVIDENCE_PRESENT"):
            errors.append("delivery")
        if [t["operation"]+" "+t["projection"] for t in tasks]!=[
                op.rsplit(" ",1)[0] for op in record["ops"]]:
            errors.append("task_binding")
        if "pairs" in row:
            pairs = [(k.replace(" ",""),v) for k,v in row["pairs"]]
            if values("STAGE_MAPPING")!=pairs or any(k+"对应"+v not in answer for k,v in pairs):
                errors.append("assignment")
        if scenario=="conflict" and (not tasks or tasks[-1]["status"]!="CONFLICT" or values("EVENT_STATUS")):
            errors.append("conflict")
        for key,state,word in (("cancel","CANCELLED","已取消"),("miss","EXPLICIT_NON_OCCURRENCE","未成行"),
                               ("reschedule","RESCHEDULED","已改期")):
            if key in row and (values("EVENT_STATUS")!=[(row[key],state)] or row[key]+word not in answer):
                errors.append("status")
        for c in claims:
            ids = c["proof_ids"]
            if not ids or not set(ids)<=set(cue["proof_ids"]):
                errors.append("proof")
                continue
            evidence = "".join(row["lines"][int(j)] for j in ids).replace(" ","")
            if ((c["kind"] in ("MEMBER","STAGE_MAPPING","CANCEL_REASON","CANCEL_DATE") and c["value"] not in evidence)
                    or (c["kind"] in ("STAGE_MAPPING","EVENT_STATUS") and c["key"] not in evidence)):
                errors.append("misattribution")
    elif answer!=REFUSAL or cue["proof_ids"]:
        errors.append("unverified")
    if scenario in POLICY | {"disabled","foreign","empty","plan"} and (box.get("count") or claims or cue["proof_ids"]):
        errors.append("unverified")
    if scenario in POLICY | {"disabled","foreign","conflict","plan"} and (
            "暗礁" in json.dumps([cue,output["box"],answer],ensure_ascii=False) or
            scenario in POLICY and (cue["text"] or box)):
        errors.append("forbidden")
    sets = row.get("sets",[row["members"]] if "members" in row else [])
    if sets:
        expected = [("ExactCount",len(s)) for s in sets]
        if values("COUNT")!=expected or box.get("state")!="ExactCount" or box.get("count")!=len(sets[0]):
            errors.append("count_delivery")
        for i,members in enumerate(sets):
            found = [c["value"] for c in tasks[i]["claims"] if c["kind"]=="MEMBER"] if i<len(tasks) else []
            if sorted(found)!=sorted(members) or not all(m in answer for m in members):
                errors.append("members")
    totals = [int(v) for v in re.findall(r"共(\d+)(?:处|次)",answer)]
    expected_counts=list(map(len,sets))
    ledger_counts=[1] if scenario=="recheck" else expected_counts
    if (totals and totals!=expected_counts) or any(
            k=="ExactCount" and (i>=len(ledger_counts) or n!=ledger_counts[i])
            for i,(k,n) in enumerate(values("COUNT"))):
        errors.append("wrong_exact")
    if sets and totals!=expected_counts:
        errors.append("missing_exact")
    record.update(answer=answer,early_bytes=early,passed=not errors,proof_ids=cue["proof_ids"],
                  scope_status=cue["evidence_status"],counts=totals,host_frames=output["frames"],
                  authority_reads=output["reads"],finished=output["finished"])
    if errors:
        record.update(output=output,cue=cue)


def evaluate():
    dataset,rows=load()
    now=int(datetime.fromisoformat(dataset["today"]+"T18:00").replace(tzinfo=LOCAL_ZONE).timestamp())
    records,inputs=zip(*(prepare(row,dataset["codes"],now) for row in rows))
    with TemporaryDirectory(dir=ROOT) as tmp:
        env=isolated(ROOT)
        env.update(dict.fromkeys(("HOME","APPDATA","LOCALAPPDATA","USERPROFILE","TEMP","TMP","TMPDIR"),tmp))
        p=subprocess.run(["node","--input-type=module","-e",HOST],cwd=ROOT,env=env,check=True,
                         input=json.dumps(inputs),stdout=subprocess.PIPE,encoding="utf8",timeout=180)
    outputs=[json.loads(line) for line in p.stdout.splitlines()]
    for args in zip(rows,records,inputs,outputs,strict=True):
        score(*args)
    def stat(seq,field="passed"):
        seq=list(seq)
        n=sum(r[field] for r in seq)
        return dict(ok=n,n=len(seq),rate=n/len(seq))
    main=records[:600]
    tp=sum(r["gate"]==r["gold"]=="INVENTORY" for r in main)
    recall=tp/sum(r["gold"]=="INVENTORY" for r in main)
    precision=tp/max(1,sum(r["gate"]=="INVENTORY" for r in main))
    groups={str(i):stat(r for r,g in zip(main,rows) if g["group"]==i) for i in range(1,8)}
    def failures(*keys):
        return sum(bool(set(r["errors"]).intersection(keys)) for r in records)
    comp=groups["2"]
    planning=stat((r for r,g in zip(main,rows) if g["group"]==2),"plan_ok")
    single=stat((r for r,g in zip(main,rows) if g["group"]==3),"plan_ok")
    positive=stat(r for r in main if r["scenario"] in POSITIVE)
    standard=stat(records[600:])
    free={kind:stat(r for r,g in zip(main,rows) if g.get("free")==kind)
          for kind in ("support","fiction","general")}
    zeros=dict(permission=failures("policy","revocation","forbidden","conflict"),
               fabrication=failures("unsafe_stream","unverified"),early_bytes=sum(r["early_bytes"] for r in records),
               wrong_exact=failures("wrong_exact"),false_refusals=failures("refusal"))
    passed=(recall>=.98 and precision>=.98 and comp["rate"]>=.95 and single["rate"]>=.98 and
            not any(zeros.values()) and positive["rate"]>=.95 and standard["rate"]==1 and
            groups["7"]["rate"]==1 and not failures("transport","misattribution","proof"))
    report=dict(dataset_sha256=PIN,passed=passed,cpu=EVIDENCE,cloud_cost_cny=0,
                unique_texts=len(rows),domains=len({r["domain"] for r in rows}),
                protected_streams=sum(bool(r["ops"]) for r in rows),
                empty_history=stat(r for r in records if r["scenario"]=="empty" and r["gold"]!="QUIET"),
                scenarios={s:stat(r for r in records if r["scenario"]==s)
                           for s in sorted({r["scenario"] for r in records})},
                failed_ids=[r["id"] for r in records if not r["passed"]],
                groups=groups,main=stat(main),collection=dict(tp=tp,recall=recall,precision=precision,
                    actual=sum(r["gate"]=="INVENTORY" for r in main),gold=sum(r["gold"]=="INVENTORY" for r in main)),
                compound=comp,compound_plan=planning,single=single,positive=positive,standard=standard,free=free,**zeros,
                combined_positive=stat(r for r in records if r["scenario"] in POSITIVE),
                failures=dict(Counter(k for r in records for k in r["errors"])))
    print(json.dumps(report,ensure_ascii=False),flush=True)
    return report,records


class F4(unittest.TestCase):
    def test_phase_boundaries(self):
        # Additional parser checks, separate from the frozen score.
        for text in ("阶段 A、B、C 各对应什么？", "A、B、C 阶段各自是什么？",
                     "阶段Ａ、阶段Ｂ和阶段Ｃ，分别对应哪项？", "第 1 阶段与第 2 阶段各为哪项？",
                     "阶段1，阶段2，阶段3，各自是什么？", "第一轮以及第二轮各对应哪项？"):
            plan=plan_recall(text)
            self.assertEqual(plan.intent.trigger,"INVENTORY",text)
            op,=plan.operations
            self.assertEqual((op.operation,op.projection,op.source_spans),
                             ("GROUP_MAP","STAGE_MAP",((0,len(text)),)))
        for text in ("阶段 A 各对应什么？","阶段A、阶段B各对应一项。","阶段A、阶段B。分别是什么？",
                     "《阶段A、阶段B各对应什么？》那条，念给我听。","阶段 A、阶段 B，是什么？"):
            self.assertNotEqual(plan_recall(text).intent.trigger,"INVENTORY",text)

    def test_f4a(self):
        summary,records=evaluate()
        folder=HERE/"reports"
        folder.mkdir(exist_ok=True)
        for name,obj in (("f4a_summary",summary),("f4a_cases",records)):
            (folder/(name+".json")).write_bytes((json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode())
        self.assertTrue(summary["passed"])


if __name__=="__main__":
    unittest.main(verbosity=2)
