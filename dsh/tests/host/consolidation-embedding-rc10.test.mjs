import test from "node:test";
import assert from "node:assert/strict";
import {setTimeout as delay} from "node:timers/promises";
import {attach} from "../../dist/host/plugin.js";
import {modelSender,runWithDocuments,runWorker} from "../../dist/host/models.js";
import {recovery} from "../../dist/host/recovery.js";

const messages=[{role:"system",content:"输出所请求的 JSON 对象。"},{role:"user",content:"合成资料"}];
const model={provider:"local-route",model:"unit"};
function adapter(stream){
  return {llm:{listProviders:()=>[{id:model.provider}],stream}};
}
function structured(value){
  return [{type:"block-end",block:{type:"tool-call",name:"return_json_object",arguments:JSON.stringify(value)}},
    {type:"finish",reason:{kind:"tool-calls"}}];
}

test("a native JSON object can request documents or memory before the final proposal", async()=>{
  const requests=[],actions=[];
  const objects=[{document_request:{action:"search",query:"目录"}},{memory_lookup:{query:"纸张"}},{proposals:[]}];
  const ctx=adapter(async function*(request){requests.push(request);yield* structured(objects.shift());});
  const send=modelSender(ctx,{...model,headers:{fixture:"discard"},providerOptions:{fixture:true}});
  const client={async call(method){actions.push(method);return method==="job.files"?{documents:[]}:{cards:[]};}};
  assert.deepEqual(JSON.parse(await runWithDocuments(client,{},send,{purpose:"extract",job_id:"j",work_files:true,messages},
    {used:false,project:()=>[]})),{proposals:[]});
  for(const purpose of ["clarify","profile","persona-memory:affect-review"]){
    objects.push({ok:true});assert.equal(await send({purpose,messages}), '{"ok":true}');
  }
  assert.deepEqual(actions,["job.files","job.memory_lookup"]);
  const fields=requests[0].tools[0].parameters.properties;
  assert.equal(fields.proposals.type,"array");
  assert.equal(fields.memory_lookup.type,"object");
  assert.equal(fields.document_request.type,"object");
  assert.ok(requests.every(r=>r.tools.length===1 && r.tools[0].parameters.type==="object" &&
    r.tools[0].parameters.additionalProperties===true && !r.headers && !r.providerOptions));
});

test("an explicitly unsupported native constraint falls back once and unrelated errors propagate",async()=>{
  const flags=[];
  const ctx=adapter(async function*(r){
    flags.push(Boolean(r.tools));
    if(r.tools)yield {type:"error",error:{code:"MODEL_UNSUPPORTED"}};
    else {yield {type:"text-delta",text:'{"proposals":[]}'};yield {type:"finish",reason:{kind:"stop"}};}
  });
  assert.equal(await modelSender(ctx,model)({purpose:"extract",messages}),'{"proposals":[]}');
  assert.deepEqual(flags,[true,false]);
  let count=0;
  const denied=adapter(async function*(){count++;yield {type:"error",error:{code:"AUTH"}};});
  await assert.rejects(modelSender(denied,model)({purpose:"profile",messages}),{code:"AUTH"});
  assert.equal(count,1);
});

test("entities feedback keeps literal or inherited names and offers an empty list",async()=>{
  let done=false;
  const attempts=[];
  const client={async call(method,c,p){
    if(method==="job.prepare")return {job:!done && p.purpose==="extract"?{role_id:"r",purpose:"extract",job_id:"j",messages}:null};
    if(method==="job.validation_failed")return {state:"retry"};
    if(method==="job.complete"){
      if(attempts.length===1)throw Object.assign(Error("rejected"),{code:"invalid_input",diagnostic:"entities: absent"});
      done=true;
    }
  }};
  await runWorker(client,{role_id:"r"},async job=>{attempts.push(job);return "{}";},"auto");
  assert.match(attempts[1].messages.at(-1).content,/entities.*逐字.*旧卡.*\[\].*别名/u);
});

test("three durable appends wake extraction before a long idle timer and flush settles the next turn",async()=>{
  const hooks=new Map(), calls=[];
  const ctx={on:(k,cb)=>hooks.set(k,cb),systemPrompt:{section(){},context(){}},commands:{register(){}},tools:{register(){}},logger:{warn(){}}};
  const client={close(){}, async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};calls.push([method,c,p]);return method==="turn.prepare"?{public_items:[]} : {};}};
  attach(ctx,client,{topics:[],autoDelayMs:86400000,autoBatchTurns:3});
  const agent={session:{id:"chat",header:{audience_context:"private",local_judgment:"ok",}},model:{current:()=>model}};
  const turn=async n=>{
    const msg={role:"user",id:"u"+n,source:{kind:"user"},content:[{type:"text",text:"我记录了今天的散步路线。"}]};
    hooks.get("agent/inbox/claimed")({agent,message:msg,turn:n});
    await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
    hooks.get("session/event")(agent.session,{type:"assistant/message",seq:n*2,data:{message:{role:"assistant",content:[{type:"text",text:"收到。"}]}}});
    hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
    await delay(5);
  };
  try{
    await turn(1);await turn(2);
    assert.equal(calls.filter(([m])=>m==="job.prepare").length,0);
    await turn(3);
    assert.equal(calls.filter(([m,,p])=>m==="job.prepare" && p.purpose==="extract").length,1);
    await turn(4);
    await hooks.get("session/flush")(agent.session);
    assert.equal(calls.filter(([m,,p])=>m==="job.prepare" && p.purpose==="extract").length,2);
  }finally{await hooks.get("dispose")();}
});

test("startup recovery sees quarantine-only work and does not retry its claim on later wakes",async()=>{
  let calls=0;
  const queue={pending:0,pending_exports:0,quarantined_rescuable:1};
  const resume=recovery(()=>true,async()=>["r"],async()=>queue,async(_r,q)=>{assert.equal(q.quarantined_rescuable,1);calls++;},5);
  try{resume.wake();await delay(35);resume.wake();await delay(35);assert.equal(calls,1);}
  finally{resume.stop();}
});

test("recovery rechecks the final rescue payload and never sends a private or local-only job to a cloud model",async()=>{
  for(const [localOnly,privateJob] of [[true,false],[false,true],[false,false]]){
    const hooks=new Map(), sends=[],closed=[],flags=()=>({enabled:true,localOnlyMode:localOnly});
    const remote={provider:"remote-route",model:"strong"};
    const roles={active:()=>"r",refresh:async()=>({roles:[{id:"r"}]})};
    let issued=false;
    const ctx={on:(k,cb)=>hooks.set(k,cb),systemPrompt:{section(){},context(){}},commands:{register(){}},tools:{register(){}},
      llm:{async *stream(req){sends.push(req);yield {type:"text-delta",text:'{"proposals":[]}'};yield {type:"finish",reason:{kind:"stop"}};}}};
    const client={close(){},async call(method,c,p){
      if(method==="job.status")return {processed:0,pending:0,pending_exports:0,quarantined:1,quarantined_rescuable:issued?0:1};
      if(method==="job.prepare"){
        assert.equal(p.reason,"rescue");assert.equal(p.rescue_local_only,localOnly);
        if(issued)return {job:null};issued=true;
        return {job:{job_id:"j",role_id:"r",purpose:"extract",local_only:privateJob,messages}};
      }
      if(method==="job.complete" || method==="job.rescue_blocked")closed.push(method);
      return {};
    }};
    attach(ctx,client,{topics:[],roles,settings:{flags},cloudWorkerModel:remote,recoveryDelayMs:5});
    try {
      for(let i=0;i<100 && !closed.length;i++)await delay(5);
      assert.deepEqual(closed,[localOnly||privateJob?"job.rescue_blocked":"job.complete"]);
      assert.deepEqual(sends.map(r=>r.provider),localOnly||privateJob?[]:["remote-route"]);
    }finally{await hooks.get("dispose")();}
  }
});
