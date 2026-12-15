import assert from "node:assert/strict";
import test from "node:test";
import {attach} from "../../dist/host/plugin.js";
import {extractionView} from "../../dist/host/extract-slots.js";
import {runWithDocuments,runWorker} from "../../dist/host/models.js";
const c={memory_id:"secret-memory",revision:3,role_id:"private-role",body:"出发",quotes:[],attributes:[]};
const input={writable:[{ref:"raw-event",text:"出发",time_hints:[{times:["08:20"]}]}],candidates:[c],
  situation:{active_plans:[c],recent_session_cards:[{...c,neighbors:[{memory_id:c.memory_id,relation:"同次安排"}]}],related_cards:[]}};
const job={purpose:"extract",job_id:"job",source_refs:["raw-event"],messages:[{role:"system",content:"整理"},{role:"user",content:JSON.stringify(input)}]};
test("situation and subsequent lookup share stable revision-bound handles, including link restoration",()=>{
  const view=extractionView(job);
  const visible=JSON.parse(view.job.messages[1].content);
  const token=visible.candidates[0].target_token;
  assert.equal(visible.situation.recent_session_cards[0].neighbors[0].target_token,token);
  assert.equal(visible.situation.active_plans[0].target_token,token);
  assert.deepEqual(visible.writable[0].time_hints,input.writable[0].time_hints);
  assert.doesNotMatch(JSON.stringify(visible),/secret-memory|private-role|raw-event/);
  const [hit]=view.lookupCards([{...c,memory_id:"second",revision:4}]);
  const row=view.restore({proposals:[{action:"create",links:[{edge_type:"SUPERSEDES",target_token:hit.target_token},
    {edge_type:"SAME_EPISODE",target_proposal_index:1}]}]}).proposals[0];
  assert.deepEqual(row.links,[{edge_type:"SUPERSEDES",target_id:"second",target_revision:4},{edge_type:"SAME_EPISODE",target_proposal_index:1}]);
});
test("restore normalizes named entity objects without authoring the ownership or accepting malformed values",()=>{
  const view=extractionView(job);
  const fields={owner_role:"joint",entities:[{type:"person",name:" 阿强 "},"阿强","王工",{type:"person",name:"王工"}]};
  const restored=view.restore({proposals:[{action:"create",fields}]}).proposals[0].fields;
  assert.deepEqual(restored.entities,["阿强","王工"]);
  assert.equal(restored.owner_role,"joint");
  for(const bad of [{type:"person",name:" "},{type:"person",name:"甲",extra:"unexpected"},23]){
    const row=view.restore({proposals:[{action:"correct",fields:{entities:[bad]}}]}).proposals[0];
    assert.deepEqual(row.fields.entities,[bad]);
  }
});

test("a second external memory request is cut off before RPC, even across retries",async()=>{
  let n=0;const client={call:async(method)=>{assert.equal(method,"job.memory_lookup");n++;return {cards:[c]};}};
  const state={used:false,project:rows=>rows.map(()=>({target_token:"T1v3"}))};
  const ask=async()=>JSON.stringify({memory_lookup:{query:"出发"}});
  await assert.rejects(runWithDocuments(client,{},ask,job,state));
  await assert.rejects(runWithDocuments(client,{},ask,job,state));assert.equal(n,1);
});

test("neutral local minutes and read-only replies survive the extraction projection",()=>{
  const quote="Kevin明天八点出差，我下午五点修琴";
  const hints=[{clause:"Kevin明天八点出差",times:["2026-12-05T08:00+08:00"]},
               {clause:"我下午五点修琴",times:["2026-12-05T17:00+08:00"]}];
  const source={...input,writable:[{ref:"raw-event",text:quote,time_hints:hints}],
    readonly_replies:[{reply:"这是只读发言"}],candidates:[{...c,reschedule_time_hints:hints}]};
  const view=extractionView({...job,messages:[job.messages[0],{role:"user",content:JSON.stringify(source)}]});
  const seen=JSON.parse(view.job.messages[1].content);
  assert.deepEqual(seen.writable[0].time_hints,hints);
  assert.deepEqual(seen.candidates[0].reschedule_time_hints,hints);
  assert.deepEqual(seen.readonly_replies,source.readonly_replies);
  assert.equal(seen.writable[0].ref,"W1");
  assert.equal(seen.timed_form,undefined);
  const output=view.restore({observations:[{ref:"W1",quote}],proposals:[{evidence_refs:["W1"],quotes:[{ref:"W1",quote}]}]});
  assert.equal(output.observations[0].ref,"raw-event");
  assert.deepEqual(output.proposals[0].evidence_refs,["raw-event"]);
  assert.equal(output.proposals[0].quotes[0].ref,"raw-event");
});

test("invalid search consumes the allowance and the final proposal can still complete",async()=>{
  for (const query of ["","   ","甲".repeat(201),"乙".repeat(20000),null,"服务端拒绝"]) {
    let calls=0, round=0;
    const state={used:false,project:rows=>rows};
    const client={call:async()=>{calls++;throw Object.assign(new Error(),{code:"invalid_input"});}};
    const sender=async current=>{
      if(!round++)return JSON.stringify({memory_lookup:{query}});
      if (typeof query==="string" && query.length>200) assert.ok(!current.messages.some(m=>m.content.includes(query)));
      assert.match(current.messages.at(-1).content,/已查回：\[\].*补查关键词无效.*已用完补查机会/s);
      return '{"proposals":[]}';
    };
    assert.equal(await runWithDocuments(client,{},sender,job,state),'{"proposals":[]}');
    assert.equal(calls,query==="服务端拒绝"?1:0);
    assert.equal(state.used,true);
    await assert.rejects(runWithDocuments(client,{},async()=>'{"memory_lookup":{"query":"再查"}}',job,state),
      err=>err.code==="INVALID_TASK");
  }
});

test("lookup propagates concurrent and unauthorized responses",async()=>{
  for(const code of ["conflict","denied","unavailable"]){
    const err=Object.assign(new Error(code),{code}), state={used:false,project:rows=>rows};
    const client={call:async()=>{throw err;}};
    await assert.rejects(runWithDocuments(client,{},async()=>'{"memory_lookup":{"query":"东西"}}',job,state),e=>e===err);
    assert.equal(state.used,true);
  }
});

test("validation retries use ownership, date, time and link diagnostics and report the successful extractor",async()=>{
  for(const [diagnostic,needle] of [["owner_role: required",/owner_name/],["owner_name: absent",/third|第三方/],
    ["event_date lacks a matching date",/模糊意向/],["event_time: unsupported",/reschedule_time_hints/],
    ["links: invalid sibling",/SAME_EPISODE/],["trait_matches.x: expected",/0、0.5 或 1/],
    ["timed plan needs entry_role",/entry_role:null、plan_state:null、event_time:null、canonical_text:null/]]){
    let claims=0,sends=0,complete;
    const client={async call(method,ctx,p){
      if(method==="job.prepare")return {job:p.purpose==="extract" && claims++===0?{...job,role_id:"r"}:null};
      if(method==="job.complete"){
        if(sends===1)throw Object.assign(new Error("invalid"),{code:"invalid_input",diagnostic});
        complete=p;
      }
      return {};
    }};
    const send=async(next,report)=>{
      sends++;
      if(sends===2){
        assert.match(next.messages.at(-1).content,needle);
        assert.match(next.messages.at(-1).content,/writable.*time_hints/);
      }
      report(sends===1?"ollama/first":"ollama/retry");
      return '{"proposals":[]}';
    };
    await runWorker(client,{role_id:"r"},send,"auto");
    assert.equal(sends,2);
    assert.equal(complete.extractor_model,"ollama/retry");
    assert.deepEqual(Object.keys(complete).sort(),["extractor_model","job_id","op_id","output"]);
  }
});

test("the attached host reports only a safe routing ID after the selected adapter replies", async () => {
  for (const [name, expected] of [["sample:4b","ollama/sample:4b"],["sample-secret",undefined]]) {
    const route = {provider:"ollama", model:name, baseUrl:"http://127.0.0.1:11434",
      headers:{"X-Synthetic":"private-test-header"}};
    const hooks = new Map(), commands = new Map(), completions = [];
    let claimed = false, providerCalls = 0;
    const ctx = {
      on(name, handler){hooks.set(name,handler);}, tools:{register(){}},
      commands:{register(c){commands.set(c.name,c);}}, systemPrompt:{section(){},context(){}},
      logger:{warn(){}}, llm:{async *stream(request){
        assert.equal(request.provider,route.provider);
        assert.equal(request.model,route.model);
        providerCalls++;
        yield {type:"text-delta",index:0,text:'{"proposals":[]}'};
        yield {type:"finish",reason:{kind:"stop"}};
      }}
    };
    const client = {close(){},async call(method,_context,payload){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
      if(method==="job.prepare" && payload.purpose==="extract" && !claimed){
        claimed=true;
        return {job:{...job,role_id:"role-a"}};
      }
      if(method==="job.complete")completions.push(payload);
      return {};
    }};
    attach(ctx,client,{bgClient:client,workerModel:route,localWorkerModel:route,topics:[]});
    try {
      const agent={session:{id:"scope",header:{audience_context:"private",local_judgment:"ok",cwd:"F:/synthetic"}},model:{current:()=>route}};
      const result=await commands.get("remember").handler({agent,commandId:"audit",rawInput:""});
      assert.equal(result.kind,"success");
      assert.equal(providerCalls,1);
      assert.equal(completions.length,1);
      assert.equal(completions[0].extractor_model,expected);
      assert.doesNotMatch(JSON.stringify(completions),/127\.0\.0\.1|private-test-header|sample-secret|headers/i);
    } finally {
      await hooks.get("dispose")();
    }
  }
});
