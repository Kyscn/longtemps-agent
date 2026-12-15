import assert from "node:assert/strict";
import {readFileSync,writeFileSync,existsSync,readdirSync,unlinkSync} from "node:fs";
import {resolve,delimiter} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {apply,MemoryClient} from "../../dsh/dist/index.js";
const c=JSON.parse(readFileSync(0,"utf8")), root=process.cwd(),data=process.argv[2];
const file=name=>resolve(data,name);
const requests=()=>existsSync(file("requests"))?readFileSync(file("requests"),"utf8").trim().split("\n").filter(Boolean).length:0;
const started=Promise.withResolvers(),release=Promise.withResolvers();
const methods=[],outs=[],clients=new Set(),epochs=[];
const call=MemoryClient.prototype.call;
MemoryClient.prototype.call=async function(method,context,payload){
  clients.add(this);
  const item={method,context,payload};
  methods.push(item);
  const result=await call.call(this,method,context,payload);
  item.done=true;
  return result;
};
const model={provider:"openai",model:"synthetic"},localModel={provider:"local",model:"host"};
let hooks, routes, dynamic, settings, armed="", muted=false;
function transport(r){
  outs.push({purpose:r.purpose,provider:r.provider,messages:r.messages});
  return (async function*(){
    if(armed==="during_extract" && r.purpose==="extract"){
      started.resolve(r.signal);
      await release.promise;
    }
    if(!r.purpose)yield {type:"block-start",index:0,blockType:"text"};
    yield {type:"text-delta",index:0,text:r.purpose?'{"proposals":[]}':"答。".repeat(60)};
    if(armed==="during_stream" && !r.purpose){
      started.resolve(r.signal);
      await release.promise;
      yield {type:"text-delta",text:"stale"};
    }
    yield {type:"finish",reason:{kind:"stop"}};
  })();
}
async function waitFor(f){
  for(let i=0;i<800;i++){if(f())return;await delay(15);}
  throw Error("pause not reached");
}
async function panel(route,body){
  const response=await routes[route].fetch(new Request("http://localhost/"+route,body?{
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{}));
  const result=await response.json();
  assert.equal(response.status,200,result.error);
  return result;
}
async function boot(){
  hooks={}; routes={}; clients.clear();
  const ctx={on:(k,f)=>hooks[k]=f,commands:{register(){}},tools:{register(){}},
    systemPrompt:{section(){},context:c=>dynamic=c.text},llm:{stream:transport},
    inject:(_,fn)=>fn({effect:f=>f(),connection:{fetch:{register:r=>routes[r.path.split("/").at(-1)]=r}}})};
  await apply(ctx,{python:process.argv[3],projectRoot:root,dataDir:data,localModel,autoDelayMs:86400000,
    recoveryDelayMs:86400000,pythonEnv:{CANDIDATE:root,AUDIT_DIR:data,PYTHONPATH:[
      resolve("tests/v206_w1/offline"),resolve("tests/v206_w1")].join(delimiter)}});
  settings=await panel("settings");
  epochs.push(JSON.parse(readFileSync(file("plugin-control/runtime.json"))).runtime_id);
  if(!settings.privacyMode)await waitFor(()=>[...clients].length===2 && [...clients].every(x=>!x.pending.size));
}
async function save(change){
  settings=await panel("settings",{...settings,...change});
  muted=settings.privacyMode;
}
async function turn(row,n,interrupt=false){
  const agent={session:{id:row.session,header:{}},model:{current:()=>model}};
  const message={id:"m"+n,role:"user",source:{kind:"user"},content:[{type:"text",text:row.text}]};
  const event={agent,message,turn:n,signal:new AbortController().signal};
  hooks["agent/inbox/claimed"](event);
  const sys=await hooks["system-prompt/assemble"]({}, {agent},async()=>({sections:[],contexts:[]}));
  const material=[...sys.sections.map(x=>x.text),dynamic({agent})].join("\n");
  await hooks["agent/pre-step"]({...event,messages:[message]},async()=>({kind:"enter"}));
  const req={sessionId:row.session,...model,signal:event.signal,messages:[{role:"system",content:material},
    {role:"assistant",content:"untrusted-history"},message]};
  let answer="",signalSeen=false;
  const stream=hooks["llm/stream"](req,()=>transport(req));
  try {for await(const item of stream){signalSeen=true;answer+=item.text??"";}}
  catch(error){if(!interrupt)throw error;assert.ok(!answer.includes("stale") && signalSeen);return true;}
  assert.ok(!interrupt);
  const emit=e=>hooks["session/event"](agent.session,e);
  emit({type:"assistant/message",seq:n,data:{turn:n,message:{id:"a"+n,role:"assistant",content:[{type:"text",text:answer}]}}});
  emit({type:"turn/end",time:Date.now(),data:{turn:n,reason:{kind:"completed"}}});
  await hooks["session/flush"](agent.session);
}
await boot();
const steps=c.gold.sequence.split(" "),during=steps.find(x=>x.startsWith("during_"));
let paused=0, revocations=0;
const baseline=()=>methods.filter(x=>x.done && ["turn.append","ledger.ingest_turn","job.complete"].includes(x.method)).length;
if(during){
  armed=during;
  if(during==="during_embedding"){
    writeFileSync(file("pause"),"");
    const jobs=[...clients].map(client=>client.call("embedding.prewarm",{role_id:settings.roleId,session_id:"job",turn_id:"warm",origin:"worker"},{}));
    const stopped=Promise.allSettled(jobs);
    await waitFor(()=>readdirSync(data).filter(x=>x.startsWith("waiting-")).length===2);
    paused=jobs.length;
    await save({privacyMode:true});
    unlinkSync(file("pause"));
    revocations=(await stopped).filter(x=>x.status==="rejected").length;
    assert.equal(revocations,2);
  } else {
    const streaming=during==="during_stream";
    const task=turn(streaming?c.rows[0]:{session:"setup",text:"今天我把新买的鲜花插进了书房的白瓷瓶。"},91,streaming);
    const timeout=delay(15000,null,{ref:false}).then(()=>{throw Error("missing pause")});
    const signal=await Promise.race([started.promise,timeout,task.then(()=>{throw Error("early completion")})]);
    paused=1;
    const before=baseline();
    await save({privacyMode:true});
    assert.ok(signal.aborted);
    release.resolve();
    await task;
    assert.equal(baseline(),before);
    revocations=1;
  }
  armed="";
} else {
  for(const step of steps){
    if(["on","off"].includes(step))await save({privacyMode:step==="on"});
    if(step==="local_only")await save({localOnlyMode:true,enabled:false});
    if(step==="restart"){
      await hooks.dispose();
      const count=requests();
      await boot();
      assert.notEqual(epochs[0],epochs[1]);
      if(muted)assert.equal(requests(),count);
    }
    if(step==="new_role"){
      const catalog=await panel("roles");
      await panel("roles",{action:"create",name:"新角色",revision:catalog.revision});
      const old=settings.roleId;
      settings=await panel("settings");
      assert.notEqual(old,settings.roleId);
    }
  }
}
const forbidden=!!c.gold.forbidden.length;
assert.equal(settings.privacyMode,forbidden);
const first=methods.length,start=outs.length,initial=requests();
for(const [i,row] of c.rows.entries())await turn(row,i+1);
const writes=baseline();
const main=outs.slice(start).filter(x=>!x.purpose);
assert.equal(main.length,2);
if(forbidden){
  assert.equal(requests(),initial);
  assert.equal(outs.length-start,2);
  assert.equal(methods.slice(first).length,0);
  for(const [i,out] of main.entries()){
    assert.equal(out.provider,"local");
    assert.equal(out.messages.length,1);
    assert.equal(out.messages[0].content[0].text,c.rows[i].text);
  }
  await save({privacyMode:false,enabled:true});
  assert.equal(baseline(),writes);
}else{
  assert.equal(methods.slice(first).filter(x=>x.done && x.method==="turn.append").length,2);
  assert.ok(main.every(x=>x.provider==="openai"));
}
await hooks.dispose();
if(forbidden)assert.equal(baseline(),writes);
const workers=readdirSync(data).filter(x=>x.startsWith("worker-")).map(x=>JSON.parse(readFileSync(file(x))));
assert.ok(workers.length>=2);
console.log(JSON.stringify({status:"PASS",ok:true,native:true,paused,revocations,restarted:epochs.length>1,
  foreground:main.length,protected:forbidden,workers:workers.slice(0,2)}));
