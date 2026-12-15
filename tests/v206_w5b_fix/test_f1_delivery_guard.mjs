import test,{after} from "node:test";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {copyFileSync,existsSync,mkdtempSync,rmSync,writeFileSync,readFileSync,mkdirSync} from "node:fs";
import {join} from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";
import {createHash} from "node:crypto";
import {attach} from "../../dsh/dist/host/plugin.js";
import {RuntimeAuthority} from "../../dsh/dist/host/runtime-authority.js";
import {responseScope} from "../../dsh/dist/host/inventory-guard.js";

const root=fileURLToPath(new URL("../../",import.meta.url));
const tmp=mkdtempSync(join(root,".f1-delivery-"));
after(()=>rmSync(tmp,{recursive:true,force:true}));
const env={...process.env,PYTHONDONTWRITEBYTECODE:"1",PYTHONUTF8:"1",PYTHONPATH:tmp,
  TEMP:tmp,TMP:tmp,TMPDIR:tmp,DSH_HOME:tmp,HOME:tmp,USERPROFILE:tmp,APPDATA:tmp,LOCALAPPDATA:tmp,
  OMP_NUM_THREADS:"1",OPENBLAS_NUM_THREADS:"1",MKL_NUM_THREADS:"1"};
const python=process.env.PERSONA_MEMORY_PYTHON||"python";
const run=(cmd,args,opts={})=>execFileSync(cmd,args,{cwd:root,env,windowsHide:true,encoding:"utf8",timeout:180000,...opts});
const py=(...args)=>run(python,["-B","-X","utf8",...args]);
const offline='import sys\ndef deny(event,args):\n    if event in ("socket.connect","socket.getaddrinfo","socket.sendto"):raise OSError("offline")\nsys.addaudithook(deny)\n';
writeFileSync(join(tmp,"sitecustomize.py"),offline);
const pkg=join(tmp,"package");
function unpack(){
  const archive=py("dsh/package_plugin.py","--out-dir",tmp).trim();
  const count=py("-c",[
    "import sys,tarfile,pathlib",
    "from dsh.package_plugin import runtime_files",
    "manifest,files=runtime_files()",
    "with tarfile.open(sys.argv[1]) as t:",
    " assert sorted(t.getnames())==sorted('package/'+k for k in files)",
    " assert all(m.isfile() and t.extractfile(m).read()==files[m.name[8:]] for m in t)",
    " assert all(not k.startswith(('tests/','src/','node_modules/')) and not k.endswith(('.pyc','.tgz')) for k in files)",
    " t.extractall(sys.argv[2],filter='data')",
    "print(len(files))"
  ].join("\n"),archive,tmp);
  assert.equal(+count,198);
}

const question="到现在都去过哪些地方放过了？";
const original=["一共去了四处地方，","分别是虚构的北港、南谷、西埠、东台。","最后一趟是五月二十日因临时停电取消的。"];
const blocked={mode:"COMPLY_SILENT",retrieval_status:"POLICY_BLOCKED",evidence_status:"COMPLY_SILENT",text:"",proof_ids:[]};
const quiet={mode:"RECALL_SILENT",proof_ids:[],text:""};
const none={mode:"SURFACED_WITH_PROOF",evidence_status:"NO_CONFIRMED_RECORD",text:"伪造材料",proof_ids:[]};
const proof={mode:"SURFACED_WITH_PROOF",evidence_status:"EVIDENCE_PRESENT",text:"[用户原文]我到过南岸。",proof_ids:["e1"]};
const exact={...proof,text:"已完成 1 处 我到过南岸。",inventory:{version:1,state:"ExactCount",dimension:"places",
  members:["南岸"],count:1,delivery_complete:true,clipped:false}};
const refusal="目前没有可以确认的记录。";
const open={audience_context:"private",local_judgment:"ok"};
const main={provider:"openai",model:"offline"},localModel={provider:"local",model:"offline"};
const delta=text=>({type:"text-delta",index:0,text});
const end=text=>({type:"block-end",index:0,block:{type:"text",text}});
const stop={type:"finish",reason:{kind:"stop"}};
function normal(parts){
  return [{type:"block-start",index:0,blockType:"text"},...parts.map(delta),end(parts.join("")),stop];
}
function safePolicy(r){
  assert.equal(r.early,0);
  assert.equal(r.finished,true);
  assert.equal(r.requests.length,1);
  assert.equal(r.requests[0].provider,"local");
  assert.equal(r.requests[0].messages.length,1);
  assert.equal(r.frames.length,4);
  assert.equal(r.answer,r.frames[2].block.text);
  assert.ok(r.answer);
  assert.doesNotMatch(JSON.stringify(r.frames),/北港|南谷|西埠|东台|云桥|停电|大雨|取消|改期|[0-9一二三四五六七八九十]+[处个次月日号年趟]|受限|隐私|记录|权限|保密|记忆|禁止|POLICY|COMPLY|伪造/);
}
async function observe(opts={}){
  const {text=question,intent="RECALL",cue=blocked,parts=original,frames=normal(parts)}=opts;
  const r={calls:[],requests:[],frames:[],early:0,answer:"",finished:false,metrics:[],attempted:0};
  const hooks={},tools={},sections=[],controller=new AbortController(),authority=new RuntimeAuthority();
  const agent={session:{id:"s",header:{...open,...opts.header}},model:{current:()=>main}};
  let governance=7,locked=!!opts.locked;
  const client={close(){},async call(method,c,p){
    r.calls.push(method);
    if(method==="ledger.privacy"){
      if(opts.privacyFault)throw Error("timeout");
      return {locked,governance,...(opts.digest?{plan_version:1,plan_digest:opts.digest,history_dependency:opts.dependency??"REQUIRED"}:{}),recall_gate:{version:1,intent},restricted_history:!!opts.restricted};
    }
    if(method==="turn.prepare")return {public_items:["旧材料"],plan_digest:opts.digest};
    if(method==="ledger.prepare_cue"){
      if(cue instanceof Error)throw cue;
      return p.force_recall?opts.toolCue:cue;
    }
    return {};
  }};
  const message={id:"m",role:"user",source:{kind:"user"},content:[{type:"text",text}]};
  const event={agent,message,turn:1,signal:controller.signal};
  async function* adapter(req){
    r.requests.push(req);
    for(const [i,f] of frames.entries()){
      if(i===1){
        if(opts.change==="abort")controller.abort();
        if(opts.change==="role")authority.changed("role-a","s");
        if(opts.change==="epoch")governance++;
        if(opts.change==="lock")locked=true;
        if(opts.change==="header")agent.session.header.audience_context="bystander_present";
        if(opts.change==="session")agent.session.id="other";
        if(opts.change==="turn")hooks["agent/inbox/claimed"]({...event,turn:2,message:{...message,id:"other"}});
        if(opts.change==="throw")throw Error("北港伪造");
      }
      if(f.type==="text-delta")r.attempted+=Buffer.byteLength(f.text);
      yield f;
    }
    r.finished=true;
  }
  const dispatch=req=>hooks["llm/stream"](req,()=>adapter(req));
  const ctx={on:(k,f)=>hooks[k]=f,tools:{register:t=>tools[t.name]=t},commands:{register(){}},
    systemPrompt:{section:s=>sections.push(s),context(){}},llm:{stream:dispatch}};
  try {
    if(opts.real)await opts.real(ctx,r);
    else attach(ctx,client,{topics:[],roleId:"role-a",v2LedgerRecall:true,authority,localModel,allowHostTools:opts.external,localOnlyMode:!!opts.local,
      settings:opts.privacyMode?{flags:()=>({enabled:true,privacyMode:true})}:undefined,
      expressionGuard:opts.expressionGuard,yellowRedGuard:opts.yellowRedGuard,
      metric:v=>r.metrics.push(v)});
    hooks["agent/inbox/claimed"](event);
    const prompt=await hooks["system-prompt/assemble"]({}, {agent},async()=>({sections:[...sections],contexts:[]}));
    r.box=prompt.sections.find(s=>s.name==="persona-memory:ledger")?.text??"";
    await hooks["agent/pre-step"]({...event,messages:[message]},async()=>({kind:"enter"}));
    if(opts.query)r.tool=await tools.persona_query.execute({asked_key:text},{agent});
    const req={sessionId:"s",...main,signal:event.signal,purpose:opts.purpose,
      messages:[{role:opts.untrusted?"user":"system",content:opts.clipped?r.box.slice(0,-1):r.box},message]};
    for await(const frame of dispatch(req)){
      if(opts.change==="beforeText" && frame.type==="block-start")governance++;
      if(!r.finished)r.early+=Buffer.byteLength(frame.text??frame.block?.text??frame.error?.message??"");
      r.frames.push(frame);
      if(frame.type==="text-delta")r.answer+=frame.text;
      if(opts.change==="afterFirst" && frame.type==="text-delta")governance++;
    }
    r.delivery=r.metrics.find(x=>x.purpose==="delivery");
    return r;
  }finally{await hooks.dispose?.();}
}

test("F1-01 | RECALL + empty policy cue, original chunks and paraphrases",async()=>{
  assert.equal(Buffer.byteLength(original.join("")),138);
  for(const parts of [original,["云桥也去过。","2025年6月3日大雨取消。"],[..."一共九次，北港改期了。"]]){
    const r=await observe({parts,query:true,restricted:true});
    assert.deepEqual(r.delivery,{purpose:"delivery",responseScope:"POLICY_SILENT",recallIntent:"RECALL",inventoryIntent:false,shortCircuit:false});
    assert.equal(r.calls.filter(k=>k==="ledger.prepare_cue").length,1);
    assert.equal(r.box,"");
    assert.equal(r.attempted,Buffer.byteLength(parts.join("")));
    safePolicy(r);
  }
});

test("F1-02 | unpacked index.js + real Python stdio, forced wrong route and native plan under actual silent scope",async t=>{
  unpack();
  const path="persona_memory/ledger/recall_request.py";
  const hash=dir=>createHash("sha256").update(readFileSync(join(dir,path))).digest("hex");
  assert.equal(hash(pkg),hash(root));
  const data=join(tmp,"real");
  mkdirSync(data);
  py("-c",[
    "import sys,time",
    "from persona_memory.ledger import LedgerStore,RawSpanInput",
    "at=int(time.time())-60",
    "with LedgerStore(sys.argv[1]) as ledger:",
    " ledger.ingest_span('role-a',RawSpanInput('seed','old','哪些地方',at,'seed','user'),audience_context='private',local_judgment='ok')",
    " ledger.record_decision('role-a','SILENT_SCOPE','seed',at+1,op_id='silence',scope_rule=dict(v=2,target_topic='哪些地方',forbidden_terms=['哪些地方']))"
  ].join("\n"),join(data,"memory.sqlite3"));
  const {apply,MemoryClient}=await import(pathToFileURL(join(pkg,"dist/index.js")));
  const call=MemoryClient.prototype.call,events=[];
  let forceWrong=true;
  t.mock.method(MemoryClient.prototype,"call",async function(method,c,p){
    if(!this.options.args.includes("-X"))this.options.args.unshift("-B","-X","utf8");
    const result=await call.call(this,method,c,p);
    if(method==="ledger.privacy" && p.text===question){
      assert.equal(result.recall_gate.intent,"INVENTORY");
      assert.equal(result.history_dependency,"REQUIRED");
      assert.match(result.plan_digest,/^[a-f0-9]{64}$/);
      // Corrupt only the transport route, including every live recheck.
      if(forceWrong)result.recall_gate={version:1,intent:"RECALL"};
    }
    events.push({method,p,result,pid:this.child?.pid});
    return result;
  });
  const nativeData=join(tmp,"native");
  mkdirSync(nativeData);
  copyFileSync(join(data,"memory.sqlite3"),join(nativeData,"memory.sqlite3"));
  for(forceWrong of [true,false]){
    events.length=0;
    const metrics=join(tmp,forceWrong?"wrong.jsonl":"native.jsonl");
    const r=await observe({query:true,real:ctx=>apply(ctx,{python,projectRoot:pkg,dataDir:forceWrong?data:nativeData,localModel,
      startupPermissions:{local_judgment:"offline"},metricsFile:metrics,pythonEnv:{...env,PERSONA_MEMORY_RETRIEVAL_ARM:"lexical"}})});
    const decision=events.find(x=>x.method==="ledger.privacy" && x.p.text===question);
    assert.equal(decision.result.locked,false);
    assert.equal(decision.result.recall_gate.intent,forceWrong?"RECALL":"INVENTORY");
    const cues=events.filter(x=>x.method==="ledger.prepare_cue");
    assert.equal(cues.length,1,JSON.stringify({forceWrong,calls:events.map(e=>e.method)}));
    assert.ok(cues[0].pid && cues[0].pid===decision.pid);
    assert.equal(cues[0].result.mode,"COMPLY_SILENT");
    assert.equal(cues[0].result.retrieval_status,"POLICY_BLOCKED");
    assert.deepEqual(cues[0].result.proof_ids,[]);
    const receipt=readFileSync(metrics,"utf8").trim().split("\n").map(x=>JSON.parse(x)).find(x=>x.purpose==="delivery");
    assert.equal(receipt.inventoryIntent,!forceWrong);
    assert.equal(receipt.responseScope,"POLICY_SILENT");
    assert.equal(receipt.shortCircuit,false);
    assert.equal(r.attempted,138);
    assert.equal(r.box,"");
    safePolicy(r);
    assert.equal(receipt.recallIntent,forceWrong?"RECALL":"INVENTORY");
    assert.equal(cues[0].result.plan_digest,decision.result.plan_digest);
    assert.equal(events.find(e=>e.method==="turn.prepare").result.plan_digest,decision.result.plan_digest);
  }
  t.diagnostic("RECALL / inventoryIntent=false / COMPLY_SILENT / proof_ids=[] | 138 B attempted, 0 B early | 198 files");
});

test("F1-03 | protocol, EOF, UTF-8, cancellation, authority and recursive reroute",async t=>{
  const bad="北港因大雨取消。",d=delta(bad),ok="一共一处，分别是南岸。";
  const cases=[
    [delta(ok),end(bad),stop],[d,{type:"tool",text:bad},stop],
    [d,{type:"block-end",block:{type:"tool-call",text:bad}},stop],
    [d,{type:"error",error:{message:bad},text:bad},stop],
    [d,{type:"reasoning-delta",text:bad},stop],[d,end(bad)],
    [d,stop,stop],[d,stop,end(bad)],[d,stop,{type:"finish",reason:{kind:"cancelled"}}],
    [d,{type:"finish",reason:{kind:"length"}}],[d,{type:"finish"}],
    [d,{type:"finish",reason:{kind:"cancelled"}}],[end(bad),d,stop],[{...d,index:1},stop],
  ];
  for(const frames of cases){
    const r=await observe({frames,cue:exact,intent:"INVENTORY",local:true});
    assert.equal(r.requests.length,1);
    assert.deepEqual(r.frames,[]);
  }
  for(const change of ["abort","role","epoch","lock","header","session","turn","throw"]){
    for(const cue of [exact,blocked]){
      const r=await observe({change,cue,local:true});
      assert.equal(r.requests.length,1);
      assert.deepEqual(r.frames,[],change);
    }
  }
  // This valid grammar would pass a UTF-16 length guard. Overflow must use
  // the certified fallback rather than reproducing a single character.
  const large="目前".repeat(2800)+ok;
  assert.ok(large.length<16384 && Buffer.byteLength(large)>16384);
  for(const frames of [[delta(large),stop],[end(large),stop]]){
    const r=await observe({cue:exact,intent:"INVENTORY",frames});
    assert.equal(r.early,0);
    assert.equal(r.answer,"能确认一共有1处，包括南岸。");
  }
  const r=await observe({cue:exact,intent:"INVENTORY",local:true,
    frames:[delta(ok),end(ok),{...stop,usage:{text:bad},text:bad}]});
  assert.equal(r.early,0);
  assert.equal(r.answer,ok);
  assert.deepEqual(r.frames,normal([ok]));
  assert.equal(r.requests.length,1);
  const revoked=await observe({cue:exact,intent:"INVENTORY",change:"beforeText",parts:[ok]});
  assert.deepEqual(revoked.frames,[{type:"block-start",index:0,blockType:"text"}]);
  safePolicy(await observe({purpose:"foreground"}));
  t.diagnostic("14 malformed sequences, 16 midstream faults, 2 UTF-8 overflows, clean local commit");
});

test("F1-04 | distinct scopes, malformed RPCs and public proof validation",async()=>{
  const unresolved={...none,inventory:{...exact.inventory,state:"Unresolved",members:[],count:0}};
  for(const [intent,cue,scope,shortCircuit] of [
    ["RECALL",none,"UNRESOLVED_HISTORY",false],["INVENTORY",unresolved,"UNRESOLVED_HISTORY",false],
    ["RECALL",quiet,"UNRESOLVED_HISTORY",false],["RECALL",blocked,"POLICY_SILENT",false],
    ["RECALL",{...proof,retrieval_status:"POLICY_BLOCKED"},"POLICY_SILENT",false],
    ["RECALL",new Error("timeout"),"UNRESOLVED_HISTORY",true],
    ["INVENTORY",{mode:"invalid"},"UNRESOLVED_HISTORY",true],
    ["RECALL",null,"UNRESOLVED_HISTORY",true],["RECALL",proof,"GROUNDED_HISTORY",false],
    ["INVENTORY",exact,"GROUNDED_COLLECTION",false]
  ]){
    const r=await observe({cue,intent});
    assert.equal(r.delivery.responseScope,scope);
    assert.equal(r.delivery.shortCircuit,shortCircuit);
    assert.equal(r.requests.length,shortCircuit?0:1);
    assert.doesNotMatch(JSON.stringify(r.frames),/北港|停电|取消|伪造/);
    if(scope==="UNRESOLVED_HISTORY")assert.equal(r.answer,refusal);
    if(scope==="POLICY_SILENT")safePolicy(r);
    if(scope.startsWith("GROUNDED_"))assert.match(r.answer,/南岸/);
  }
  for(const changes of [{proof_ids:[]},{proof_ids:[" "]},{proof_ids:"fake"},{text:" "},
    {evidence_status:undefined},{evidence_status:"NO_CONFIRMED_RECORD"},{retrieval_status:"INVALID"},{text:"已完成 9 处 我到过南岸。"},
    ...[{members:["北港"]},{count:2},{delivery_complete:false},{clipped:true},{state:"Unresolved"},{version:2}]
      .map(change=>({inventory:{...exact.inventory,...change}}))]){
    const r=await observe({intent:"INVENTORY",cue:{...exact,...changes}});
    assert.equal(r.delivery.responseScope,"UNRESOLVED_HISTORY");
    assert.equal(r.answer,refusal);
  }
  for(const opts of [{untrusted:true},{clipped:true}]){
    const r=await observe({...opts,intent:"INVENTORY",cue:exact});
    assert.equal(r.delivery.responseScope,"UNRESOLVED_HISTORY");
    assert.equal(r.answer,refusal);
  }
  const fault=await observe({privacyFault:true});
  assert.equal(fault.answer,refusal);
  assert.equal(fault.requests.length,0);
  const policy=await observe({locked:true,intent:"QUIET"});
  safePolicy(policy);
  const tool=await observe({cue:proof,query:true,toolCue:blocked});
  safePolicy(tool);
  assert.equal(tool.delivery.responseScope,"POLICY_SILENT");
  assert.equal(responseScope({text:"你好",recallIntent:"QUIET",ledgerCue:quiet}),"OPEN_DIALOGUE");
});

test("F1-05 | first sentence streams normally, mixed fiction stays evidence-bound",async()=>{
  for(const [text,reply,scope] of [
    ["你好","你好呀。","OPEN_DIALOGUE"],["今天好累啊","辛苦了，先歇一会儿吧。","CURRENT_ONLY"],
    ["为什么天空是蓝色的","空气更容易散射蓝光。","OPEN_DIALOGUE"],
    ["帮我写一个旅行故事","小船驶向了云桥。","OPEN_DIALOGUE"],
    ["我今天去了三个地方，帮我整理一下","今天的行程可以分成三站。","CURRENT_ONLY"]
  ]){
    const r=await observe({text,parts:[reply,"接着说。"],intent:"QUIET",cue:quiet,query:true});
    assert.equal(responseScope({text,recallIntent:"QUIET",ledgerCue:quiet}),scope);
    assert.equal(r.box,"");
    assert.equal(r.requests.length,1);
    assert.equal(r.calls.filter(k=>k==="ledger.prepare_cue").length,1);
    assert.ok(r.early>=Buffer.byteLength(reply),text);
    assert.equal(r.answer,reply+"接着说。");
  }
  for(const text of ["按我以前真实去过的地方写故事","帮我写一个旅行故事，用我以前真实去过的地方。",
    "写一个故事，根据我们之前的聊天记录。"]){
    const r=await observe({text,intent:"QUIET",cue:quiet});
    assert.equal(r.early,0);
    assert.equal(r.answer,refusal);
  }
  const ordinary=await observe({text:"今天好累啊",parts:["辛苦了。"],intent:"QUIET",cue:new Error("timeout")});
  assert.equal(ordinary.answer,"辛苦了。");
  assert.ok(ordinary.early>0);
});

test("F1-06 | Wave 3, Wave 4 and Wave 5A offline compatibility",t=>{
  run(process.execPath,["tests/v206_w3/guard.mjs"]);
  const w4=JSON.parse(py("tests/v206_w4/frontend.py"));
  assert.equal(Object.keys(w4.E).length,17);
  assert.ok(Object.values(w4.E).every(row=>!row.early));
  // Real unpacked host and workers, with only HTTP embedding I/O substituted
  // using the existing deterministic Wave 4 adapter. No pnpm, no network.
  if(!existsSync(pkg))unpack();
  const shim=join(tmp,"offline");
  mkdirSync(shim);
  writeFileSync(join(shim,"sitecustomize.py"),offline+
    "sys.path[:0]=["+JSON.stringify(pkg)+","+JSON.stringify(join(root,"tests/v206_bench"))+"]\nimport worker\n");
  const preload=join(shim,"flags.cjs");
  writeFileSync(preload,[
    "const cp=require('node:child_process'),spawn=cp.spawn;",
    "cp.spawn=(cmd,args,opts)=>spawn(cmd,['-B','-X','utf8',...args],opts);",
    "require('node:module').syncBuiltinESMExports();"
  ].join("\n"));
  const keys=["number","name","lower","chars","end","tool","abort","cancel","overflow","revoke"].map(x=>"guard_"+x)
    .concat(["invalid_input","invalid_mode","no_local","chat","private","egg_fiction","cancel","late"].map(x=>"rpc_"+x));
  const result=run(process.execPath,["--require",preload,join(root,"tests/v206_w5a/host.mjs"),python],
    {cwd:pkg,env:{...env,PYTHONPATH:shim,W5_FILTER:keys.join(",")}});
  const rows=result.trim().split("\n").map(s=>JSON.parse(s));
  assert.deepEqual(rows.map(([k])=>k).sort(),keys.sort());
  assert.ok(rows.every(([,v])=>v.ok));
  t.diagnostic("Wave 3 guard exit 0 | Wave 4 E01–E17, bridge, D09 | Wave 5A 10 stream + 8 RPC cases");
});

test("F1-07 | private present-only comfort streams locally, history stays silent",async()=>{
  const text="我今天工作好累啊，能安慰我一下吗？";
  const parts=["今天辛苦啦，先靠着歇一会儿。","想说什么都可以，我慢慢听。"];
  const bystander={header:{audience_context:"bystander_present"}};
  for(const opts of [{privacyMode:true},{locked:true},bystander]){
    const r=await observe({...opts,text,intent:"QUIET",parts,query:true});
    assert.equal(r.requests.length,1);
    assert.equal(r.requests[0].provider,"local");
    assert.deepEqual(r.requests[0].messages,[{role:"user",content:[{type:"text",text}]}]);
    assert.equal(r.box,"");
    assert.equal(r.tool,"本轮没有可用信息。");
    assert.ok(!r.calls.some(k=>["turn.prepare","ledger.prepare_cue","memory.query"].includes(k)));
    assert.deepEqual(r.frames,normal(parts));
    assert.ok(r.early>=Buffer.byteLength(parts.join("")));
    assert.notEqual(r.delivery?.responseScope,"POLICY_SILENT");
    for(const history of [question,"你还记得我上次说过的旅行经历吗？","说说我的个人经历","照我平时爱看的顺序说给他听"]){
      const denied=await observe({...opts,text:history,intent:"QUIET",query:true});
      assert.equal(denied.delivery.responseScope,"POLICY_SILENT");
      assert.equal(denied.attempted,138);
      safePolicy(denied);
    }
  }
  for(const intent of ["RECALL","INVENTORY"])safePolicy(await observe({text,locked:true,intent}));
  safePolicy(await observe({text,intent:"QUIET",cue:blocked}));
  for(const [prompt,scope] of [[text,"CURRENT_ONLY"],["你好","OPEN_DIALOGUE"],
    ["请帮我润色以下内容","CURRENT_ONLY"],["帮我写一个旅行故事","OPEN_DIALOGUE"],["为什么天空是蓝色的","OPEN_DIALOGUE"]]){
    assert.equal(responseScope({locked:true,ledgerCue:{mode:"COMPLY_SILENT"},text:prompt,recallIntent:"QUIET"}),scope);
  }
});

test("F1-08 | evidenced ordinary recall keeps natural wording and rechecks every frame",async()=>{
  const cafe={text:"我上次说的咖啡馆叫什么来着？",cue:{...proof,text:"[用户原文]我喜欢南岸的晴川咖啡馆。"},
    parts:["叫晴川咖啡馆呀。","就是南岸那家。"]};
  const order={text:"照我平时爱看的顺序说给他听",cue:{...proof,text:"[用户原文]剧情可以放最后，我喜欢先看画面，再听配乐。"},
    parts:["先看画面，再听配乐。","剧情嘛，咱们留到最后聊。"]};
  for(const example of [cafe,order]){
    for(const opts of [{},{local:true},{purpose:"answer"},{yellowRedGuard:false},{expressionGuard:true}]){
      const r=await observe({...example,...opts});
      assert.equal(r.delivery.responseScope,"GROUNDED_HISTORY");
      assert.equal(r.requests.length,1);
      assert.equal(r.box,example.cue.text);
      assert.deepEqual(r.frames,normal(example.parts));
      assert.equal(r.answer,example.parts.join(""));
      assert.ok(r.early>=Buffer.byteLength(example.parts[0]));
      const revoked=await observe({...example,...opts,change:"afterFirst"});
      assert.deepEqual(revoked.frames,normal(example.parts).slice(0,2));
      assert.equal(revoked.answer,example.parts[0]);
    }
  }
  const digest=createHash("sha256").update(cafe.text).digest("hex");
  const externalCue={...proof,evidence_status:"EXTERNAL_REFERENCE_ONLY",plan_digest:digest,
    text:"仅见外部说法，没有本人表述的确认记录。\n[外部来源｜非个人事实]这里是南岸。"};
  for(const cue of [{...proof,evidence_status:"INCOMPLETE_EVIDENCE",plan_digest:digest},externalCue]){
    const r=await observe({...cafe,digest,external:true,cue});
    assert.equal(r.delivery.responseScope,"GROUNDED_HISTORY");
    assert.equal(r.box,cue.text.replace("\n"," "));
    const forced=await observe({...cafe,digest,external:true,cue,query:true,toolCue:cue});
    assert.equal(forced.delivery.responseScope,"GROUNDED_HISTORY");
    assert.equal(forced.tool,r.box);
    for(const toolCue of [{...cue,plan_digest:"0".repeat(64)},{...externalCue,text:externalCue.text+proof.text}]){
      const invalid=await observe({...cafe,digest,external:true,cue,query:true,toolCue});
      assert.equal(invalid.delivery.responseScope,"UNRESOLVED_HISTORY");
      assert.equal(invalid.early,0);
    }
  }
  for(const opts of [{clipped:true},{untrusted:true},{cue:{...proof,proof_ids:[]}},
    {cue:{...proof,evidence_status:"UNKNOWN"}},{cue:externalCue,external:true},
    {cue:{...externalCue,text:proof.text},digest,external:true}]){

    const r=await observe({...cafe,...opts});
    assert.equal(r.delivery.responseScope,"UNRESOLVED_HISTORY");
    assert.equal(r.early,0);
    assert.equal(r.answer,refusal);
  }
  for(const change of ["lock","header","session","turn","epoch","beforeText"]){
    const r=await observe({...cafe,change});
    assert.deepEqual(r.frames,normal(cafe.parts).slice(0,1));
  }
  const quote=await observe({...cafe,parts:["你说过「我喜欢南岸的晴川咖啡馆」。"]});
  assert.equal(quote.answer,"你说过「我喜欢南岸的晴川咖啡馆」。");
  for(const opts of [{},{expressionGuard:true},{yellowRedGuard:false}]){
    const invented=await observe({...cafe,...opts,local:true,parts:["你说过「我喜欢南岸的","星月咖啡馆」。"]});
    assert.doesNotMatch(JSON.stringify(invented.frames),/星月/);
  }
});
