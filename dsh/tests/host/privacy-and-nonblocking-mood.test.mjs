import test from "node:test";
import assert from "node:assert/strict";
import {mkdtempSync,mkdirSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {dirname,join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {attach} from "../../dist/host/plugin.js";
import {createSettings} from "../../dist/host/settings.js";
import {ephemeralTailContext,expressionContext,expressionQuery} from "../../dist/host/expression.js";
import {isLocalModel,containsSensitiveMaterial,selectWorkerModel} from "../../dist/host/privacy.js";

const current={provider:"openai",model:"synthetic-main"};
const cloud={provider:"deepseek",model:"synthetic-worker"};
const local={provider:"ollama",model:"synthetic-local"};
const secret="sk-"+"X".repeat(32); // Public dummy created only during this test.
const messages=text=>[{role:"user",content:text}];
const voice="已收到。";

function isolated(purpose,text,sid){
  const q={role:"user",source:"current_user",content:text};
  const material={role:"user",role_id:"role-a",source_ref:"fixture",content:"合成的资料"};
  const job={purpose,role_id:"role-a",job_id:"job-"+purpose,source_refs:["fixture"]};
  return purpose==="egg_reply"?
    {...job,egg_session_id:sid,messages:[{...material,source:"published_subconscious"},q]}:
    {...job,target_event_id:"event",public_answers:[voice],messages:[{...material,source:"scoped_archive",target_event_id:"event"},q]};
}

// The final adapter is the provider boundary. The middleware list and recursive llm.stream
// calls follow the host's prepend ordering, including for native egg turns.
function host(options={}){
  const calls=[],sent=[],hooks=new Map(),streams=[],commands=new Map(),finished=new Set();
  const begun=Promise.withResolvers();
  const flags=()=>({enabled:options.enabled!==false,eggEnabled:true,localOnlyMode:options.localOnly===true});
  function client(side){return {close(){},async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    calls.push({side,method,c,p});
    if(method==="turn.prepare" && c.origin==="egg")return {egg_job:isolated("egg_reply",p.user_text,c.session_id)};
    if(method==="turn.prepare")return {public_items:[],emotion_review_required:!!options.affect,
      ...(options.affect?{emotion_review_job:{job_id:c.turn_id,deferred:true}}:{})};
    if(method==="emotion.settle" && p.prepare_only){
      assert.ok(calls.some(x=>x.side==="fg" && x.method==="turn.append" && x.c.turn_id===c.turn_id));
      return {job:{job_id:c.turn_id+"-checked",messages:messages(options.jobText??"已完成的当轮原话")}};
    }
    if(method==="session.transition")return {state:options.recall?"recall_once":"normal"};
    if(method==="recall.prepare")return {job:isolated("deep_reply",options.jobText??"想起这件事",c.session_id)};
    if(method==="recall.complete")return {public_answer:voice};
    if(method==="job.prepare" && p.purpose==="extract" && options.extract && !finished.has(c.turn_id)){
      finished.add(c.turn_id);return {job:{purpose:"extract",role_id:c.role_id,job_id:"extract-"+c.turn_id,
        messages:messages(options.jobText??"已完成的普通对话")}};
    }
    if(method==="attachment.capture")return {memory_id:"media-synthetic",kind:options.image?"图片":"文本",
      name:options.attachment??"notes.txt",excerpt:options.jobText??"合成摘录"};
    if(method==="attachment.derivative")return {path:options.frame};
    return {};
  }};}
  const ctx={on:(k,cb,opts)=>{if(k==="llm/stream"){opts?.prepend?streams.unshift(cb):streams.push(cb);}else hooks.set(k,cb);},
    systemPrompt:{section(){},context(){}},commands:{register:d=>commands.set(d.name,d)},tools:{register(){}},
    get:key=>key==="attachments"?{async saveImage(){return {attachmentId:"synthetic-image",name:"附件静帧.png"};}}:undefined,
    logger:{warn(){}},llm:{resolveModelInfo:async()=>({inputModalities:["image"]})}};
  async function* adapter(req){
    const purpose=req.purpose??"front";
    sent.push({purpose,provider:req.provider,model:req.model,baseUrl:req.baseUrl,local:isLocalModel(req),input:req.messages});
    if(purpose==="persona-memory:affect-review" && options.slow && !begun.done){
      begun.done=true;begun.resolve(performance.now());await delay(5000);options.reviewEnded=performance.now();
    }
    let text=voice;
    if(purpose==="extract")text='{"proposals":[]}';
    if(purpose==="persona-memory:affect-review")text='{"response":"hold"}';
    if(["deep_reply","egg_reply"].includes(purpose))text=JSON.stringify({public_answer:voice});
    if(purpose==="persona-memory:attachment-text")text=options.jobText??"合成摘录";
    yield {type:"text-delta",index:0,text};
    yield {type:"finish",reason:{kind:"stop"}};
  }
  ctx.llm.stream=req=>{
    const at=i=>i<streams.length?streams[i](req,()=>at(i+1)):adapter(req);
    return at(0);
  };
  attach(ctx,client("fg"),{bgClient:client("bg"),topics:[],settings:{flags},cloudWorkerModel:cloud,
    workerModel:{provider:"anthropic",model:"fallback"},localWorkerModel:Object.hasOwn(options,"local")?options.local:local,autoDelayMs:30000});
  async function begin(sid,n,text,files=[]){
    const agent={session:{id:sid,header:{audience_context:"private",local_judgment:"ok",cwd:"F:/合成项目"}},model:{current:()=>current}};
    const msg={role:"user",id:"m"+n,source:{kind:"user"},content:[{type:"text",text},...files]};
    const signal=new AbortController().signal;
    if(!sid.startsWith("egg-")){
      hooks.get("agent/inbox/claimed")({agent,message:msg,turn:n});
      await hooks.get("system-prompt/assemble")({}, {agent}, async()=>({sections:[],contexts:[]}));
    }
    await hooks.get("agent/pre-step")({agent,messages:[msg],turn:n,signal},async()=>({kind:"enter"}));
    let first;
    const request={...current,sessionId:sid,signal,messages:sid.startsWith("egg-")?messages("RAW_EGG_HOST_HISTORY"): [msg]};
    for await(const frame of ctx.llm.stream(request)){
      if(frame.type==="text-delta" && !first){
        first=performance.now();hooks.get("agent/assistant-stream")({agent,frame:{type:"chunk",chunk:frame}});
      }
    }
    return {first,end(){
      hooks.get("session/event")(agent.session,{type:"assistant/message",seq:n*2,data:{message:{id:"reply-"+n,role:"assistant",content:[{type:"text",text:voice}]}}});
      hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
    }};
  }
  return {calls,sent,begin,begun,ctx,flush:sid=>hooks.get("session/flush")({id:sid}),close:()=>hooks.get("dispose")()};
}

test("five-second affect review leaves same-session and cross-session first tokens unblocked",async()=>{
  const options={affect:true,slow:true,extract:true},h=host(options);
  try{
    const first=await h.begin("first",1,"你辛苦啦");
    assert.ok(!h.sent.some(r=>r.purpose==="persona-memory:affect-review"));
    first.end();
    const started=await h.begun.promise;
    const next=[];
    for(const [sid,n] of [["first",2],["another",1]]){
      const t=performance.now(),turn=await h.begin(sid,n,"早安");
      next.push(turn.first-t);assert.ok(next.at(-1)<500,next);
      assert.equal(options.reviewEnded,undefined);turn.end();
    }
    await h.flush("another");
    const held=options.reviewEnded-started;
    assert.ok(held>=4990);
    assert.equal(h.calls.filter(x=>x.method==="emotion.propose").length,0);
    assert.ok(h.calls.filter(x=>x.method==="turn.append").every(x=>x.side==="fg" && !x.p.emotion_review));
    const settled=h.calls.filter(x=>x.method==="emotion.settle" && !x.p.prepare_only);
    assert.equal(settled.length,3);
    assert.ok(settled.every(x=>x.side==="bg" && x.c.origin==="worker" && x.p.output.response==="hold"));
    for(const purpose of ["extract","persona-memory:affect-review"]){
      const rows=h.sent.filter(x=>x.purpose===purpose);assert.ok(rows.length);assert.ok(rows.every(x=>x.model===cloud.model));
    }
    console.log("RC3_NONBLOCK "+JSON.stringify({held_ms:held,same_first_delta_ms:next[0],cross_first_delta_ms:next[1],
      fg_proposals:0,bg_settlements:settled.length,cloud_extract:h.sent.filter(x=>x.purpose==="extract").length}));
  }finally{await h.close();}
});

test("credentials, endpoint ownership and fail-closed selection are deterministic",()=>{
  for(const provider of ["ollama","local","llama.cpp","lmstudio"])assert.equal(isLocalModel({provider}),true);
  for(const addr of ["http://127.0.0.1:11434","localhost:9000","http://[::1]:8000"])assert.ok(isLocalModel({provider:"custom",baseUrl:addr}));
  for(const model of [cloud,{...current,local:true},{provider:"ollama",model:"fixture:cloud"},
    {provider:"custom",host:"localhost.example.invalid",local:true},{provider:"ollama",baseUrl:"https://example.invalid"}])
    assert.equal(isLocalModel(model),false);
  assert.equal(isLocalModel({provider:"custom",local:true}),true);
  for(const text of [secret,"AIza"+"X".repeat(20),"ghp_"+"F".repeat(20),"AKIA"+"T".repeat(16),"Bearer "+"Z".repeat(28),
      "-----BEGIN "+"PRIVATE KEY-----",".env",".credentials.yaml","credentials.json","id_rsa","api_key=synthetic",
      "secret_key: synthetic","access_token=synthetic","password=synthetic"]){
    assert.ok(containsSensitiveMaterial([{content:[{text}]}]));
  }
  assert.ok(containsSensitiveMaterial({file:{password:"synthetic"}}));
  assert.equal(containsSensitiveMaterial("今天风好大"),false);
  for(const gate of [{isEgg:true,localOnlyMode:true},{sensitive:true},{localOnlyMode:true}]){
    assert.equal(selectWorkerModel({...gate,localModel:local,currentModel:current,cloudModel:cloud}),local);
    assert.throws(()=>selectWorkerModel({...gate,cloudModel:cloud,currentModel:current}),{code:"LOCAL_MODEL_REQUIRED"});
  }
  assert.equal(selectWorkerModel({currentModel:current,workerModel:local,cloudModel:cloud}),cloud);
  assert.equal(selectWorkerModel({currentModel:current,workerModel:local}),local);
});

test("local-only persistence survives a legacy save and rejects non-boolean input",t=>{
  const dir=mkdtempSync(join(tmpdir(),"privacy-settings-"));t.after(()=>rmSync(dir,{recursive:true,force:true}));
  mkdirSync(dirname(join(dir,"roles/角色资料/role-a/人设/初始设定/初始人设.md")),{recursive:true});
  const settings=createSettings(dir,"role-a");
  assert.equal(settings.flags().localOnlyMode,false);
  const changed=settings.save({...settings.read(),localOnlyMode:true});
  const {localOnlyMode,...legacy}=changed;
  assert.ok(settings.save(legacy).localOnlyMode);
  assert.throws(()=>settings.save({...settings.read(),localOnlyMode:1}));
  assert.equal(settings.save({...settings.read(),localOnlyMode:false}).localOnlyMode,false);
});

test("private foreground and tasks A and B stop at the verified local provider",async()=>{
  const result={};
  for(const [name,options,input] of [["switch",{localOnly:true},"你好呀"],["filename",{},"看看 .env"],["synthetic-key",{},secret]]){
    const h=host({...options,affect:true,extract:true});
    try{
      (await h.begin(name,1,input)).end();await h.flush(name);
      if(name==="synthetic-key"){
        assert.deepEqual(h.sent.map(x=>x.purpose),["front"]);
        assert.ok(!h.calls.some(x=>JSON.stringify(x.p).includes(secret)));
      } else for(const p of ["front","extract","persona-memory:affect-review"])assert.ok(h.sent.some(x=>x.purpose===p),p);
      assert.ok(h.sent.every(x=>x.local));result[name]={local:h.sent.length,external:h.sent.filter(x=>!x.local).length};
    }finally{await h.close();}
  }
  const h=host({local:null,localOnly:true});
  try{
    await assert.rejects(()=>h.begin("unconfigured",1,"你好"),{code:"LOCAL_MODEL_REQUIRED"});assert.equal(h.sent.length,0);
    result.unconfigured={local:0,external:0,code:"LOCAL_MODEL_REQUIRED"};
  }finally{await h.close();}
  const disabled=host({local:null,localOnly:true,enabled:false});
  try{
    assert.throws(()=>disabled.ctx.llm.stream({...current,messages:messages("你好")}),{code:"LOCAL_MODEL_REQUIRED"});
    assert.equal(disabled.sent.length,0);
  }finally{await disabled.close();}
  console.log("RC3_PRIVACY "+JSON.stringify(result));
});

test("sensitive material first seen inside a worker job never reaches the cloud on retry",async()=>{
  for(const configured of [true,false]){
    const h=host({affect:true,extract:true,jobText:secret,local:configured?local:null});
    try{
      (await h.begin("plain-main",1,"早安")).end();await h.flush("plain-main");
      const workers=h.sent.filter(x=>x.purpose!=="front");
      assert.ok(h.sent.some(x=>x.purpose==="front" && x.model===current.model));
      assert.ok(workers.every(x=>x.local));
      const settled=h.calls.find(x=>x.method==="emotion.settle" && !x.p.prepare_only);
      if(configured){
        assert.ok(workers.some(x=>x.purpose==="extract") && workers.some(x=>x.purpose==="persona-memory:affect-review"));
        assert.ok(settled.p.output);
      }else{assert.equal(workers.length,0);assert.equal(settled.p.error,"UNAVAILABLE");}
      console.log("RC3_WORKER_ONLY "+JSON.stringify({configured,private_local:workers.length,private_cloud:0}));
    }finally{await h.close();}
  }
});

test("egg composer consumes raw history and isolates its model request with or without a local model",async()=>{
  for(const available of [true,false]){
    const h=host({local:available?local:null,localOnly:true});
    try{
      if(available){
        const r=await h.begin("egg-synthetic",1,"你好");assert.ok(r.first);
        assert.ok(h.sent.some(x=>x.purpose==="egg_reply"));
        assert.ok(h.sent.every(x=>x.local && !JSON.stringify(x.input).includes("RAW_EGG_HOST_HISTORY")));
      }else{
        await assert.rejects(()=>h.begin("egg-synthetic",1,"你好"));assert.equal(h.sent.length,0);
      }
      console.log("RC3_EGG "+JSON.stringify({configured:available,local:h.sent.length,external:h.sent.filter(x=>!x.local).length}));
    }finally{await h.close();}
  }
});

test("sensitive recall, captured text and image annotations use a local adapter",async t=>{
  const dir=mkdtempSync(join(tmpdir(),"synthetic-frame-"));t.after(()=>rmSync(dir,{force:true,recursive:true}));
  const block=(type,name)=>({type,attachment:{attachmentId:"sha256:"+"1".repeat(64),bytes:2,name,mediaType:"image/png"}});
  const results={};
  for(const kind of ["recall","text","image"]){
    const frame=join(dir,"synthetic.bin");if(kind==="image")writeFileSync(frame,Uint8Array.of(1,2));
    const h=host({recall:kind==="recall",jobText:"合成标记 .env",attachment:"synthetic.env",image:kind==="image",frame});
    try{
      const files=kind==="recall"?[]:[block(kind==="image"?"image":"file","synthetic.env")];
      (await h.begin(kind,1,"请查看 .env",files)).end();await h.flush(kind);
      const purpose={recall:"deep_reply",text:"persona-memory:attachment-text",image:"persona-memory:attachment-image"}[kind];
      assert.ok(h.sent.some(x=>x.purpose===purpose),purpose);assert.ok(h.sent.every(x=>x.local));
      results[kind]={provider_calls:h.sent.length,external:0};
    }finally{await h.close();}
  }
  console.log("RC3_PRIVATE_PATHS "+JSON.stringify(results));
});

test("confirmed facts and carried tone use 600 bytes independently of three optional hot items",()=>{
  const hot={mood:{emotion_tone:"轻微的安心"},top_memories:["画夹","车票","药物禁忌","第四条"].map((body,i)=>({body,memory_id:"m"+i}))};
  const s={prepared:{route:"fast",hot_memory:hot,public_items:[]}};
  const text=expressionContext(s,false);
  assert.ok(text.includes("【情绪约束】") && text.includes("轻微的安心") && ephemeralTailContext(s).includes("【热记忆参考】"));
  assert.deepEqual(s.injectedHotIds,["m0","m1","m2"]);assert.ok(!ephemeralTailContext(s).includes("第四条"));
  const slow={prepared:{route:"slow",hot_memory:hot,public_items:[{speaker:"user",text:"核实的日期是周五。"+"多字节🙂".repeat(100)}]}};
  const verified=expressionContext(slow,false),used=Buffer.byteLength(verified);
  assert.ok(verified.includes("核实的日期是周五"));assert.ok(!verified.includes("【热记忆参考】"));
  assert.ok(Buffer.byteLength(ephemeralTailContext(slow))<=300);assert.deepEqual(slow.injectedHotIds,["m0","m1","m2"]);assert.ok(used<=600);assert.ok(!verified.includes("\uFFFD"));
  const tool=expressionQuery(s,{public_items:[{speaker:"user",text:"已核实的新事实。"}]});
  assert.ok(tool.includes("已核实的新事实"));assert.ok(Buffer.byteLength(text+"\n"+tool)<=600);
  assert.ok(used+1+Buffer.byteLength(expressionQuery(slow,{public_items:[{speaker:"user",text:"下一条"}]}))<=600);
  const operation={prepared:{route:"slow",hot_memory:hot,public_items:[]},notice:"确认说明".repeat(120),memoryAction:{action:"置顶",state:"ready"}};
  const note=expressionContext(operation,false);
  assert.ok(note.includes("已生效"));assert.ok(Buffer.byteLength(note)<=600);assert.ok(Buffer.byteLength(ephemeralTailContext(operation))<=300);assert.deepEqual(operation.injectedHotIds,["m0","m1","m2"]);
  console.log("RC3_BUDGET "+JSON.stringify({fast:Buffer.byteLength(text),slow:used,fast_items:3,slow_hot_items:slow.injectedHotIds.length}));
});


test("slow lookup with no exact facts carries risk first, then pins, within the temporary tail budget",()=>{
  const rows=[
    {memory_id:"a",body:"整理画册。"}, {memory_id:"b",body:"约好读书。",pinned:true},
    {memory_id:"c",body:"沾一点花生油都不行。",high_risk:true},
    {memory_id:"d",body:"必须避开指定药物。",high_risk:true,pinned:true},
    {memory_id:"e",body:"常去散步。",pinned:true}
  ];
  const s={prepared:{route:"slow",public_items:[],hot_memory:{mood:{},top_memories:rows}}};
  const text=ephemeralTailContext(s);
  assert.deepEqual(s.injectedHotIds,["d","c","b"]);
  assert.deepEqual(rows.map(r=>r.memory_id),["a","b","c","d","e"]);
  assert.ok(text.indexOf(rows[3].body)<text.indexOf(rows[2].body));
  assert.ok(text.includes("若未直接回答本轮问题，严禁硬套"));
  assert.ok(Buffer.byteLength(text,"utf8")<=600);
  s.prepared.public_items=[{speaker:"user",text:"已核实的事实。".repeat(100)}];
  assert.ok(!expressionContext(s,false).includes("热记忆参考"));
  assert.ok(Buffer.byteLength(ephemeralTailContext(s))<=300);
  assert.deepEqual(s.injectedHotIds,["d","c","b"]);
});

// Drive the installed middleware in host order and record the request that reaches
// the provider adapter. The host may omit the selected model's connection fields.
async function privacyRouteTurn({selected, defaultModel, localModel=local, localOnly=false,
                                text="早安", egg=false, jobs=false, wire={}, expectedRewrites=0}) {
  const hooks=new Map(), streams=[], calls=[], terminal=[], warnings=[];
  let depth=0, rewrites=0, cloudCalls=0, defaultReads=0, extractionClaimed=false;
  const selection=selected ?? defaultModel;
  const expected=localModel ?? selection;
  const flags=()=>({enabled:true,eggEnabled:true,localOnlyMode:localOnly});
  const ctx={
    on(name,fn,options){
      if(name!=="llm/stream"){hooks.set(name,fn);return;}
      if(options?.prepend)streams.unshift(fn);else streams.push(fn);
    },
    get:name=>name==="agentDefaultModel" && defaultModel ? {
      currentSelection(){defaultReads++;return defaultModel;}
    }:undefined,
    commands:{register(){}},tools:{register(){}},systemPrompt:{section(){},context(){}},
    logger:{warn(message){warnings.push(message);}},llm:{}
  };
  function client(side) {
    return {close(){},async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
      calls.push({side,method,p});
      if(method==="turn.prepare" && c.origin==="egg")return {egg_job:isolated("egg_reply",p.user_text,c.session_id)};
      if(method==="turn.prepare")return {public_items:[],emotion_review_required:jobs,
        ...(jobs?{emotion_review_job:{job_id:"review",deferred:true}}:{})};
      if(method==="emotion.settle" && p.prepare_only)return {job:{job_id:"checked",messages:messages(text)}};
      if(method==="session.transition")return {state:"normal"};
      if(method==="job.prepare" && jobs && p.purpose==="extract" && !extractionClaimed){
        extractionClaimed=true;
        return {job:{purpose:"extract",role_id:c.role_id,job_id:"extract",messages:messages(text)}};
      }
      return {};
    }};
  }
  async function* adapter(request){
    const addresses=["baseURL","baseUrl","host"].filter(k=>Object.hasOwn(request,k));
    // A native custom selection can obtain its loopback URL from the host adapter.
    const acceptable=request.provider===expected.provider && request.model===expected.model &&
      addresses.every(k=>request[k]===expected.baseUrl && new URL(request[k]).hostname==="127.0.0.1");
    if(!acceptable)cloudCalls++;
    assert.ok(acceptable,"provider or endpoint escaped the selected local adapter");
    for(const k of ["headers","providerOptions"])assert.equal(Object.hasOwn(request,k),false,k);
    for(const k of ["baseURL","host"])assert.equal(Object.hasOwn(request,k),false,k);
    assert.equal(JSON.stringify(request.messages).includes("RAW_EGG_HOST_HISTORY"),false);
    const purpose=request.purpose ?? "front";
    terminal.push({purpose,provider:request.provider,model:request.model,address:request.baseUrl ?? null});
    const content=purpose==="extract"?'{"proposals":[]}':purpose==="persona-memory:affect-review"?
      '{"response":"hold"}':purpose==="egg_reply"?JSON.stringify({public_answer:voice}):voice;
    yield {type:"text-delta",index:0,text:content};
    yield {type:"finish",reason:{kind:"stop"}};
  }
  ctx.llm.stream=request=>{
    assert.ok(depth<2,"a local request was rewritten a second time");
    if(depth)rewrites++;
    depth++;
    try{
      const next=i=>i<streams.length?streams[i](request,()=>next(i+1)):adapter(request);
      return next(0);
    }finally{depth--;}
  };
  attach(ctx,client("fg"),{bgClient:client("bg"),topics:[],settings:{flags},localWorkerModel:localModel,
    cloudWorkerModel:cloud,autoDelayMs:30000});
  try {
    const sid=egg?"egg-route-probe":"route-probe";
    const agent={session:{id:sid,header:{audience_context:"private",local_judgment:"ok"}},model:{current:()=>selected}};
    const signal=new AbortController().signal;
    const msg={role:"user",id:"m1",source:{kind:"user"},content:[{type:"text",text}]};
    if(!egg){
      hooks.get("agent/inbox/claimed")({agent,message:msg,turn:1});
      await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
    }
    await hooks.get("agent/pre-step")({agent,messages:[msg],turn:1,signal},async()=>({kind:"enter"}));
    const native={provider:selection.provider,model:selection.model,...wire,sessionId:sid,signal,
      messages:egg?messages("RAW_EGG_HOST_HISTORY"):[msg]};
    let answer="";
    for await(const frame of ctx.llm.stream(native))if(frame.type==="text-delta")answer+=frame.text;
    assert.equal(answer,voice);
    if(!egg){
      hooks.get("session/event")(agent.session,{type:"assistant/message",seq:2,
        data:{message:{role:"assistant",id:"r1",content:[{type:"text",text:answer}]}}});
      hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
      await hooks.get("session/flush")(agent.session);
    }
  }finally{await hooks.get("dispose")();}
  assert.deepEqual(warnings,[]);
  assert.equal(cloudCalls,0);
  assert.equal(rewrites,expectedRewrites);
  if(!selected)assert.ok(defaultReads>0,"the default model selection was not consulted");
  const purposes=terminal.map(r=>r.purpose).sort();
  assert.deepEqual(purposes,egg?["egg_reply"]:jobs?["extract","front","persona-memory:affect-review"]:["front"]);
  if(jobs){
    assert.ok(calls.some(x=>x.side==="bg" && x.method==="emotion.settle" && x.p.output?.response==="hold"));
    assert.ok(calls.some(x=>x.side==="bg" && x.method==="job.complete" && x.p.job_id==="extract"));
  }
  return {rewrites,cloud_calls:cloudCalls,adapter_requests:terminal,default_reads:defaultReads};
}

test("privacy reentry uses one clean foreground hop for each private trigger and endpoint spelling",async()=>{
  const rows=[];
  for(const [alias,address,provider] of [["baseURL","https://api.openai.com","openai"],
    ["baseUrl","https://api.deepseek.com","deepseek"],["host","https://api.openai.com","openai"]]){
    const selected={provider,model:"synthetic-main",[alias]:address};
    for(const localModel of [local,{...local,baseUrl:"http://127.0.0.1:11434"}]){
      for(const [trigger,input] of [["localOnly","早安"],["env","查看合成的 .env"],["key",secret]]){
        const evidence=await privacyRouteTurn({selected,localModel,text:input,localOnly:trigger==="localOnly",expectedRewrites:1,
          wire:{[alias]:address,headers:{"x-synthetic":"fixture"},providerOptions:{fixture:true}}});
        assert.equal(evidence.adapter_requests[0].address,localModel.baseUrl ?? null);
        rows.push({alias,trigger,local_address_configured:!!localModel.baseUrl,...evidence});
      }
    }
  }
  console.log("RC31_ROUTE "+JSON.stringify({case:"foreground",rows}));
});

test("privacy reentry handles default cloud selection in the foreground, affect and extraction",async()=>{
  const defaultModel={provider:"deepseek",model:"synthetic-main",baseURL:"https://api.deepseek.com"};
  const evidence=await privacyRouteTurn({defaultModel,text:"整理合成的 .env 标记",jobs:true,expectedRewrites:1});
  assert.ok(evidence.adapter_requests.every(r=>r.address===null));
  console.log("RC31_ROUTE "+JSON.stringify({case:"default_and_jobs",rows:[evidence]}));
});

test("privacy reentry keeps a default cloud endpoint and raw host history out of native egg replies",async()=>{
  const defaultModel={provider:"deepseek",model:"synthetic-main",baseURL:"https://api.deepseek.com"};
  const rows=[];
  for(const input of ["你好","虚构文件 .env"]){
    const evidence=await privacyRouteTurn({defaultModel,egg:true,localOnly:true,text:input});
    assert.equal(evidence.adapter_requests[0].address,null);rows.push(evidence);
  }
  console.log("RC31_ROUTE "+JSON.stringify({case:"egg",rows}));
});

test("privacy reentry strips a non-loopback endpoint on a same-name model exactly once",async()=>{
  const selected={...local,baseURL:"https://example.invalid"};
  const rows=[];
  for(const wire of [{},{baseURL:selected.baseURL,headers:{"x-synthetic":"fixture"},providerOptions:{fixture:true}}]){
    const evidence=await privacyRouteTurn({selected,wire,localOnly:true,expectedRewrites:1});
    assert.equal(evidence.adapter_requests[0].address,null);rows.push(evidence);
  }
  console.log("RC31_ROUTE "+JSON.stringify({case:"same_name",rows}));
});

test("privacy reentry admits a native custom loopback selection with an addressless request",async()=>{
  const selected={provider:"custom",model:"local-m",baseUrl:"http://127.0.0.1:8080"};
  const evidence=await privacyRouteTurn({selected,localModel:null,localOnly:true});
  assert.deepEqual(evidence.adapter_requests,[{purpose:"front",provider:"custom",model:"local-m",address:null}]);
  console.log("RC31_ROUTE "+JSON.stringify({case:"custom_loopback",resolved_address:selected.baseUrl,rows:[evidence]}));
});
