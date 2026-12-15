import test from "node:test";
import assert from "node:assert/strict";
import {attach} from "../../dist/host/plugin.js";
import {moodClock} from "../../dist/host/mood-clock.js";
import {recovery} from "../../dist/host/recovery.js";

test("startup retries the persisted queue without another turn and stops once it is empty",async()=>{
  const done=Promise.withResolvers(),attempts=[];
  let pending=1,stocked=1;
  const resume=recovery(()=>true,async()=>["role-a","role-b"],async role=>role==="role-a"?
    {pending,pending_exports:0}:{pending:0,pending_exports:stocked},async(role,queue)=>{
    attempts.push(role);
    if(role==="role-a" && attempts.filter(x=>x===role).length===1) throw Error("offline");
    if(role==="role-a"){pending=0;done.resolve();}else{assert.equal(queue.pending,0);stocked=0;}
  },5);
  const timeout=setTimeout(()=>done.reject(Error("queue was never resumed")),2000);
  try{
    resume.wake();
    await done.promise;
    await new Promise(resolve=>setTimeout(resolve,50));
    assert.deepEqual(attempts,["role-a","role-b","role-a"]);
  }finally{clearTimeout(timeout);resume.stop();}
});

function fixture(client,settings,stream) {
  const hooks=new Map(), commands=new Map();
  const ctx={on:(key,cb)=>hooks.set(key,cb),systemPrompt:{section(){},context(){}},
    commands:{register:d=>commands.set(d.name,d)},tools:{register(){}},logger:{warn(){}},
    llm:{stream:stream ?? (async function*(){throw new Error("fixture has no external model");})}};
  attach(ctx,client,{topics:[],settings,autoDelayMs:5});
  async function turn(id,n,reason="completed") {
    const agent={session:{id,header:{audience_context:"private",local_judgment:"ok",cwd:"F:/虚构/"+id}},model:{current:()=>({model:"fixture",provider:"local"})}};
    const msg={role:"user",id:"m"+n,source:{kind:"user"},content:[{type:"text",text:"测试"}]};
    hooks.get("agent/inbox/claimed")({message:msg,turn:n,agent});
    await hooks.get("system-prompt/assemble")({}, {agent}, async()=>({sections:[],contexts:[]}));
    await hooks.get("agent/pre-step")({agent,messages:[msg],turn:n},async()=>({kind:"enter"}));
    hooks.get("session/event")(agent.session,{type:"assistant/message",seq:n*2,
      data:{message:{role:"assistant",content:[{type:"text",text:"已收到。"}]}}});
    hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:reason}}});
    return agent;
  }
  return {hooks,commands,turn};
}

test("review follows the durable append and a new chat can enter while it runs",async()=>{
  const calls=[],requests=[];
  const started=Promise.withResolvers(), release=Promise.withResolvers();
  const client={close(){},async call(method,c,p) {if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    calls.push({method,sid:c.session_id,p});
    if(method==="turn.prepare") return {public_items:[],emotion_review_job:{job_id:"job-"+c.session_id,
      purpose:"persona-memory:affect",messages:[{role:"system",content:"当前角色的最高意志"}]}};
    return {};
  }};
  const f=fixture(client,undefined,async function*(req) {
    requests.push(req);
    if(requests.length===1){started.resolve();await release.promise;}
    yield {type:"text-delta",text:'{"response":"hold"}'};
    yield {type:"finish",reason:{kind:"stop"}};
  });
  try {
    await f.turn("first",1);
    await started.promise;
    const second=f.turn("second",1);
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(calls.some(c=>c.method==="turn.prepare" && c.sid==="second"),true);
    release.resolve();
    await second;
    await f.hooks.get("session/flush")({id:"second"});
    assert.equal(requests.length,2);
    assert.ok(requests.every(r=>r.purpose==="persona-memory:affect-review" && !r.tools));
    assert.ok(!JSON.stringify(requests[0].messages).includes("已收到。"));
    assert.equal(calls.find(c=>c.method==="turn.append").p.emotion_review,undefined);
    const settled=calls.find(c=>c.method==="emotion.settle" && c.sid==="first");
    assert.equal(settled.p.job_id,"job-first");
    assert.deepEqual(settled.p.output,{response:"hold"});
    await f.turn("interrupted",1,"aborted");
    assert.equal(requests.length,2);
    assert.equal(calls.some(c=>c.method==="turn.append" && c.sid==="interrupted"),false);
  } finally {release.resolve();await f.hooks.get("dispose")();}
});

test("post-append affect errors settle without a preview or raw model diagnostics",async()=>{
  let review;
  const client={close(){},async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    if(method==="turn.prepare")return {public_items:[],emotion_job:{job_id:"affect-1",
      purpose:"persona-memory:affect",messages:[{role:"system",content:"判断角色的感受"}]}};
    if(method==="turn.append")assert.equal(p.emotion_review,undefined);
    if(method==="emotion.settle"){assert.equal(c.origin,"worker");review=p;}
    return {};
  }};
  const f=fixture(client,undefined,async function*(request){
    if(request.purpose==="persona-memory:affect-review"){
      assert.equal(request.messages.length,1);
      assert.equal(request.messages[0].content[0].text,"判断角色的感受");
      yield {type:"finish",reason:{kind:"max-tokens"}};
    }else{
      yield {type:"text-delta",text:"private unparseable model text"};
      yield {type:"finish",reason:{kind:"stop"}};
    }
  });
  try{
    await f.turn("dialogue",1);
    await f.hooks.get("session/flush")({id:"dialogue"});
    assert.equal(review.job_id,"affect-1");assert.equal(review.error,"TRUNCATED");
    assert.equal(review.output,undefined);assert.equal(review.preview_error,undefined);
  }finally{await f.hooks.get("dispose")();}
});

test("calm and protected turns append without an affect call, and a quiet active turn may ease",async()=>{
  const appends=[],requests=[];
  const client={close(){},async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    if(method==="turn.prepare")return {public_items:[],emotion_review_required:c.session_id==="active",
      emotion_review_job:{job_id:"job-"+c.session_id,purpose:"persona-memory:affect",messages:[]}};
    if(method==="turn.append")appends.push([c.session_id,p.emotion_review]);
    if(method==="emotion.settle")appends.push([c.session_id,{job_id:p.job_id,output:p.output}]);
    return {};
  }};
  const f=fixture(client,undefined,async function*(request){
    requests.push(request.purpose);
    yield {type:"text-delta",text:'{"decision":"ease"}'};
    yield {type:"finish",reason:{kind:"stop"}};
  });
  try{
    for(const id of ["calm","protected","active"]){
      await f.turn(id,1);
      await f.hooks.get("session/flush")({id});
    }
    assert.deepEqual(requests,["persona-memory:affect-review"]);
    assert.deepEqual(appends,[["calm",undefined],["protected",undefined],
      ["active",undefined],["active",{job_id:"job-active",output:{decision:"ease"}}]]);
  }finally{await f.hooks.get("dispose")();}
});

test("an idle role refreshes its file at the next boundary and stops scheduling when it is calm",async()=>{
  let count=0;
  const settled=Promise.withResolvers();
  const clock=moodClock({async call(method,ctx) {if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    assert.equal(method,"emotion.refresh");
    assert.equal(ctx.role_id,"role-a");
    if(++count===1) return {next_change_at:new Date(Date.now()+20).toISOString()};
    settled.resolve();
    return {next_change_at:null};
  }},()=>"role-a");
  const timeout=setTimeout(()=>settled.reject(new Error("the idle clock did not fire")),3000);
  try {
    await clock.refresh();
    await settled.promise;
    assert.equal(count,2);
  } finally {clearTimeout(timeout);clock.stop();}
});

test("every completed turn schedules consolidation, including a turn arriving during an active worker",async()=>{
  const calls=[], started=Promise.withResolvers(), release=Promise.withResolvers(), done=Promise.withResolvers();
  let maintenances=0;
  const client={close(){},async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    calls.push([method,c,p]);
    if (method==="turn.prepare") return {public_items:[]};
    if (method==="maintenance.run") {
      if (++maintenances===1) {started.resolve(); await release.promise;}
      else done.resolve();
    }
    return {};
  }};
  const f=fixture(client);
  await f.turn("one",1);
  // Keep the test runner awake while the plugin's deliberately unref'ed timer fires.
  const watchdog=setTimeout(()=>done.reject(new Error("automatic worker did not finish")),3000);
  try {
    await Promise.race([started.promise,done.promise]);
    await f.turn("two",2);
    release.resolve();
    await done.promise;
    assert.equal(calls.filter(([m])=>m==="turn.append").length,2);
    assert.equal(maintenances,2);
    assert.deepEqual(calls.filter(([m])=>m==="turn.append").map(([,c])=>c.project_id),["F:/虚构/one","F:/虚构/two"]);
  } finally {clearTimeout(watchdog); release.resolve(); await f.hooks.get("dispose")();}
});

test("master and egg switches gate automatic work and previously opened egg sessions",async()=>{
  let enabled=false;
  const settings={flags:()=>({enabled,eggEnabled:false})};
  const calls=[];
  const f=fixture({async call(m){if(m==="ledger.privacy")return {locked:false,restricted_history:false};calls.push(m);return {};},close(){}},settings);
  await f.turn("one",1);
  assert.deepEqual(calls,[]);
  enabled=true;
  for (const [name,id,input] of [["egg","one",""],["dream","egg-old","你好"]]) {
    const result=await f.commands.get(name).handler({agent:{session:{id,header:{audience_context:"private",local_judgment:"ok"}}},rawInput:input,commandId:"test"});
    assert.match(result.text,/已关闭/);
  }
  assert.deepEqual(calls,[]);
  await f.hooks.get("dispose")();
});

test("a queued message uses its own first DSH arrival time when memory is enabled",async()=>{
  const captured=[];
  const f=fixture({async call(method,_c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};if(method==="turn.prepare"){captured.push(p);return {public_items:[]};}return {};},close(){}});
  try {
    for(const time of [Date.UTC(2026,11,1,11,42),Date.UTC(2026,11,1,12,1)]) {
      f.hooks.get("session/event")({id:"q"},{type:"agent/inbox/spliced",time,data:{inserted:[
        {id:"m1",role:"user",source:{kind:"user"}}]}});
    }
    await f.turn("q",1);
    await f.turn("other",1);
    assert.equal(captured[0].user_spoken_at,"2026-12-01T11:42:00.000Z");
    assert.equal(captured[1].user_spoken_at,undefined);
  } finally {await f.hooks.get("dispose")();}
});
