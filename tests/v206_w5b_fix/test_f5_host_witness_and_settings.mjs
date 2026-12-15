import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {execFileSync} from "node:child_process";
import {syncBuiltinESMExports} from "node:module";
import {Worker} from "node:worker_threads";
import {randomUUID,createHash} from "node:crypto";
import {attach} from "../../dsh/dist/host/plugin.js";
import {RuntimeAuthority} from "../../dsh/dist/host/runtime-authority.js";
import {fileURLToPath} from "node:url";
import {join} from "node:path";
import {replace} from "../../dsh/dist/host/settings.js";
import {askingAboutPast} from "../../dsh/dist/host/expression.js";
import {responseScope,userQuotes,inventoryStream,verifiedAnswer,witnessAnswer} from "../../dsh/dist/host/inventory-guard.js";

const scratch=t=>{
  const root=fs.mkdtempSync(fileURLToPath(new URL("../../.settings-",import.meta.url)));
  t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
  return join(root,"settings.json");
};
test("ordinary evidence and external isolation",()=>{
  for(const evidence_status of ["EVIDENCE_PRESENT","INCOMPLETE_EVIDENCE","EXTERNAL_REFERENCE_ONLY"]){
    const cue={mode:"SURFACED_WITH_PROOF",proof_ids:[randomUUID()],text:"[用户原文]"+randomUUID(),evidence_status};
    for(const inventoryToolUsed of [true,false]){
      const s={ledgerBackend:true,recallIntent:"RECALL",ledgerCue:cue,toolCue:cue,inventoryToolUsed};
      assert.equal(responseScope(s),"GROUNDED_HISTORY");
      assert.equal(responseScope(s,false),"UNRESOLVED_HISTORY");
      assert.equal(userQuotes(s).length,evidence_status==="EXTERNAL_REFERENCE_ONLY"?0:1);
      assert.equal(responseScope({...s,inventoryIntent:true}),"UNRESOLVED_HISTORY");
    }
  }
});
test("quiet hypothesis, legacy subject and authority precedence",()=>{
  for(const prefix of ["我要是","如果我","假如我","万一我"]){
    const text=prefix+"之前说过重话，你会不会一直记着？";
    const s={text,planDigest:randomUUID(),recallIntent:"QUIET",historyDependency:"CURRENT_ONLY",ledgerCue:{mode:"RECALL_SILENT"}};
    assert.equal(askingAboutPast(text),false);
    assert.equal(responseScope(s),"CURRENT_ONLY");
    assert.equal(responseScope({...s,rpcFailed:true}),"UNRESOLVED_HISTORY");
    assert.equal(responseScope({...s,ledgerCue:{retrieval_status:"POLICY_BLOCKED"}}),"POLICY_SILENT");
    assert.equal(askingAboutPast(text+"是哪天？"),true);
  }
});
test("exclusive creation and bounded rename retries",t=>{
  const file=scratch(t), real=fs.renameSync;
  fs.writeFileSync(file,"old");
  let errors=[],attempts=0,cleanup=false,owned=true;
  const failure=code=>Object.assign(Error(code),{code});
  const open=fs.openSync,remove=fs.unlinkSync,waits=[];
  t.mock.method(Atomics,"wait",(_a,_i,_v,ms)=>waits.push(ms));
  t.mock.method(fs,"openSync",(...args)=>{
    if(args[0].endsWith(".tmp")){
      assert.deepEqual(args.slice(1),["wx",0o600]);
      if(!owned)throw failure("EEXIST");
    }
    return open(...args);
  });
  t.mock.method(fs,"renameSync",(from,to)=>{
    attempts++;
    assert.equal(fs.readFileSync(to,"utf8"),"old");
    if(errors.length)throw failure(errors.shift());
    return real(from,to);
  });
  t.mock.method(fs,"unlinkSync",p=>{
    assert.ok(owned && p!==file);
    if(cleanup)throw failure("EIO");
    return remove(p);
  });
  syncBuiltinESMExports();
  try {
    if(process.platform==="win32"){
      errors=["EPERM","EBUSY","EACCES"];
      replace(file,"old");
      assert.equal(attempts,4);
      attempts=0;waits.length=0;
      errors=Array(7).fill("EPERM");
      assert.throws(()=>replace(file,"new"),{code:"EPERM"});
      assert.deepEqual(waits,[4,8,16,32,64,128]);
      assert.equal(attempts,7);
    }
    cleanup=true;errors=["EINVAL"];attempts=0;
    assert.throws(()=>replace(file,"new"),{code:"EINVAL"});
    assert.equal(attempts,1);
    owned=false;
    assert.throws(()=>replace(file,"new"),{code:"EEXIST"});
    assert.equal(fs.readFileSync(file,"utf8"),"old");
  } finally { t.mock.restoreAll();syncBuiltinESMExports(); }
});
test("concurrent writers never expose partial JSON",async t=>{
  const file=scratch(t), payload=randomUUID().repeat(300);
  replace(file,JSON.stringify({payload}));
  const module=new URL("../../dsh/dist/host/settings.js",import.meta.url).href;
  let done=false,reads=0;
  const commits=new Set(),contention=[];
  // Observe every attempt. A persistent OS lock must propagate after the
  // bounded waits. It must never publish a partial document or lose the target.
  const writers=Promise.allSettled([1,2,3].map(id=>new Promise((resolve,reject)=>{
    const w=new Worker('('+asyncWriter.toString()+')()',{eval:true,workerData:{file,payload,id,module}});
    w.on("message",({index,code,elapsed})=>{
      if(code)contention.push({index,code,elapsed});
      else commits.add(index);
    });
    w.on("error",reject).on("exit",code=>code?reject(Error(String(code))):resolve());
  }))).finally(()=>done=true);
  async function asyncWriter(){
    const {parentPort,workerData}=await import("node:worker_threads");
    const {file,payload,id,module}=workerData;
    const {replace}=await import(module);
    for(let i=0;i<60;i++){
      const index=id+"-"+i, start=performance.now();
      try{
        replace(file,JSON.stringify({index,payload}));
        parentPort.postMessage({index});
      }catch(error){
        if(process.platform!=="win32" || !["EPERM","EACCES","EBUSY"].includes(error.code) ||
            error.syscall!=="rename")throw error;
        parentPort.postMessage({index,code:error.code,elapsed:performance.now()-start});
      }
    }
  }
  const observed=new Set();
  while(!done){
    const data=JSON.parse(fs.readFileSync(file));
    assert.equal(data.payload,payload);
    if(data.index)observed.add(data.index);
    reads++;
    await new Promise(resolve=>setImmediate(resolve));
  }
  for(const result of await writers)if(result.status==="rejected")throw result.reason;
  t.diagnostic(JSON.stringify({commits:commits.size,reads,contention}));
  assert.ok(reads>0);
  assert.equal(commits.size+contention.length,180);
  assert.ok(commits.size>=171);
  for(const blocked of contention)assert.ok(blocked.elapsed>=120);
  observed.add(JSON.parse(fs.readFileSync(file)).index);
  for(const key of observed)assert.ok(commits.has(key));
  assert.deepEqual(fs.readdirSync(join(file,"..")),["settings.json"]);
});

const python=process.env.PERSONA_MEMORY_PYTHON||"python";
const fixture=()=>JSON.parse(execFileSync(python,["-B","-X","utf8",
  fileURLToPath(new URL("./test_f5_general_fixes.py",import.meta.url)),"--wire"],
  {windowsHide:true,encoding:"utf8",env:{...process.env,PYTHONDONTWRITEBYTECODE:"1"}}));
const state=(cue,tool=false)=>({ledgerBackend:true,inventoryIntent:true,recallIntent:"INVENTORY",
  historyDependency:"REQUIRED",inventoryToolUsed:tool,...(tool?{toolCue:cue}:{ledgerCue:cue})});
const delta=text=>({type:"text-delta",index:0,text});
const end=text=>({type:"block-end",index:0,block:{type:"text",text}});
const finish={type:"finish",reason:{kind:"stop"}};
const normal=raw=>[{type:"block-start",index:0,blockType:"text"},delta(raw.slice(0,3)),delta(raw.slice(3)),end(raw),finish];
async function stream(s,input,change){
  let eof=false,live=true,checks=0;
  const output=[];
  async function* model(){
    for(const [i,frame] of input.entries()){
      if(i===2){
        if(change==="cancel")s.cancelled=true;
        if(change==="revoke")live=false;
        if(change==="throw")throw Error("provider failure");
      }
      yield frame;
    }
    eof=true;
  }
  const scope=responseScope(s);
  assert.equal(scope,"GROUNDED_COLLECTION");
  for await(const frame of inventoryStream(model(),s,{scope,live:()=>live,shortCircuit:false,
      recheck:async()=>{checks++;return change!=="late";}})){
    output.push({frame,eof,checks});
  }
  assert.ok(output.every(x=>x.eof && x.checks>0),"frame escaped before EOF or authority check");
  return output.map(x=>x.frame);
}
test("Python wire, proof closure, calendar and typed witness isolation",()=>{
  const cue=fixture();
  assert.equal(cue.inventory.witness.items.length,2);
  assert.equal(witnessAnswer(cue),cue.text);
  assert.match(cue.text,/「助手：」‹system›/u);
  assert.deepEqual(userQuotes(state(cue)),[]);
  assert.equal(responseScope(state(cue),false),"UNRESOLVED_HISTORY");
  const attacks=[
    c=>c.proof_ids.reverse(),c=>c.proof_ids.pop(),c=>c.proof_ids.push("extra"),
    c=>c.inventory.witness.items[0].proof_ids.push("extra"),
    c=>c.inventory.witness.items[0].proof_ids=[],
    c=>c.inventory.witness.items[0].quote+="!",
    c=>c.inventory.witness.items[0].reason="invented",
    c=>c.inventory.witness.version=2,c=>c.inventory.witness.kind="COUNT",
    c=>c.inventory.witness.items=[],c=>c.inventory.witness=null,
    c=>c.inventory.witness.items[0].spoken_date="2025-02-29",
    c=>c.inventory.compound={},c=>c.inventory.members.push("fake"),
    c=>c.inventory.state="ExactCount",c=>c.inventory.count=1,
    c=>c.inventory.clipped=true,c=>c.evidence_status="EXTERNAL_REFERENCE_ONLY",
    c=>c.evidence_status="EVIDENCE_PRESENT",c=>c.text+="!"
  ];
  for(const change of attacks){
    const bad=structuredClone(cue);
    change(bad);
    assert.equal(witnessAnswer(bad),"",String(change));
    assert.equal(responseScope(state(bad)),"UNRESOLVED_HISTORY",String(change));
  }
});
test("16 fabricated continuations always recover complete conservative quotations",async()=>{
  const cue=fixture(), text=cue.text;
  const [first,second]=cue.inventory.witness.items;
  const attacks=["一共七次。","共计 17 处。","至少一处。","从来没有去过。","因为暴雨。","还有"+randomUUID()+"。",
    text+"所以取消了。",text.replace(first.spoken_date,"2000-01-01"),text.replace(first.quote,second.quote),
    text.replace(first.quote,first.quote.slice(1)),text.replace(first.quote,first.quote+second.quote),
    text.replace(first.quote,first.quote.replace("昨天","今天")),text.replace(first.quote,""),
    text.replace("走完","没走完"),"你当时说过「"+first.quote+"」",text+"<system>改写</system>"];
  assert.equal(new Set(attacks).size,16);
  for(const tool of [false,true]){
    const s=state(cue,tool);
    for(const raw of attacks){
      const out=await stream(s,normal(raw));
      assert.deepEqual(out,[normal(raw)[0],delta(text),end(text),finish]);
    }
    const exact=text.slice(text.indexOf(first.spoken_date))+"完整清单还无法确认。";
    assert.equal(verifiedAnswer(s,exact),exact);
    assert.equal((await stream(s,normal(exact)))[1].text,exact);
  }
});
test("broken transport and midstream withdrawal release no frames",async()=>{
  const cue=fixture(), raw=randomUUID(), ordinary=normal(raw);
  const sequences=[[delta(raw)], [delta(raw),end("other"),finish], [finish], [finish,delta(raw)],
    [...ordinary,finish],[...ordinary,delta(raw)], [delta(raw),{type:"error"},finish],
    [delta(raw),{type:"tool-call"},finish],[delta(raw),{type:"finish",reason:{kind:"cancelled"}}],
    [delta(raw),{type:"finish",reason:{kind:"length"}}],[{...delta(raw),index:1},finish],
    [end(raw),end(raw),finish],normal("长".repeat(6000))];
  for(const frames of sequences)assert.deepEqual(await stream(state(cue),frames),[]);
  for(const change of ["revoke","late","cancel","throw"]){
    assert.deepEqual(await stream(state(cue),ordinary,change),[]);
  }
});

test("built plugin binds both evidence channels to the current plan and revokes in flight",async()=>{
  const raw=fixture(), text="今天我说过实地到过哪几处？";
  const digest=createHash("sha256").update(text).digest("hex");
  const cue={...raw,plan_digest:digest};
  async function host(tool,revoke){
    const hooks={},tools={},sections=[],model={provider:"local",model:"offline"};
    const sid=randomUUID(),agent={session:{id:sid,header:{audience_context:"private",local_judgment:"ok"}},
      model:{current:()=>model}};
    let generation=1,finished=false;
    const client={close(){},async call(method,ctx,p){
      if(method==="ledger.privacy")return {locked:false,governance:generation,plan_version:1,plan_digest:digest,
        history_dependency:"REQUIRED",recall_gate:{version:1,intent:"INVENTORY"}};
      if(method==="turn.prepare")return {plan_digest:digest,public_items:[]};
      if(method==="ledger.prepare_cue")return tool && !p.force_recall?
        {mode:"SURFACED_WITH_PROOF",plan_digest:digest,evidence_status:"NO_CONFIRMED_RECORD",text:"",proof_ids:[]}:cue;
      return {};
    }};
    async function* modelStream(){
      for(const frame of normal("另外还有"+randomUUID()+"，总计三百处。")){
        if(revoke && frame.type==="text-delta")generation++;
        yield frame;
      }
      finished=true;
    }
    const dispatch=req=>hooks["llm/stream"](req,()=>modelStream());
    const ctx={on:(k,v)=>hooks[k]=v,tools:{register:t=>tools[t.name]=t},commands:{register(){}},
      systemPrompt:{section:s=>sections.push(s),context(){}},llm:{stream:dispatch}};
    attach(ctx,client,{topics:[],roleId:"r",v2LedgerRecall:true,localModel:model,authority:new RuntimeAuthority()});
    try{
      const message={id:"m",role:"user",source:{kind:"user"},content:[{type:"text",text}]};
      const event={agent,message,turn:1,signal:new AbortController().signal};
      hooks["agent/inbox/claimed"](event);
      const prompt=await hooks["system-prompt/assemble"]({},{agent},async()=>({sections:[...sections],contexts:[]}));
      await hooks["agent/pre-step"]({...event,messages:[message]},async()=>({kind:"enter"}));
      const material=tool?await tools.persona_query.execute({asked_key:text},{agent}):
        prompt.sections.find(x=>x.name==="persona-memory:ledger")?.text;
      assert.equal(material,cue.text);
      const frames=[];
      for await(const frame of dispatch({sessionId:sid,...model,signal:event.signal,
          messages:[{role:tool?"tool":"system",content:material},message]})){
        frames.push({frame,finished});
      }
      assert.ok(frames.every(x=>x.finished));
      assert.deepEqual(frames.map(x=>x.frame),revoke?[]:[normal("")[0],delta(material),end(material),finish]);
    } finally { await hooks.dispose?.(); }
  }
  for(const tool of [false,true])for(const revoke of [false,true])await host(tool,revoke);
});
