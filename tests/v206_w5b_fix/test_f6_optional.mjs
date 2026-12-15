import test from "node:test";
import assert from "node:assert/strict";
import {attach} from "../../dsh/dist/host/plugin.js";
import {RuntimeAuthority} from "../../dsh/dist/host/runtime-authority.js";
import {responseScope} from "../../dsh/dist/host/inventory-guard.js";

const digest="c".repeat(64);
const summary={plan_version:1,plan_digest:digest,history_dependency:"OPTIONAL"};
const question="还记得我们以前聊过什么有趣的小事吗？";
const refusal="目前没有可以确认的记录。";
const empty={...summary,mode:"SURFACED_WITH_PROOF",retrieval_status:"OK",provider_status:"HEALTHY",
  index_freshness:"FRESH",evidence_status:"NO_CONFIRMED_RECORD",proof_ids:[],text:refusal};
const proof={...empty,evidence_status:"EVIDENCE_PRESENT",proof_ids:["1"],text:"[用户原文]我给雪人戴了草帽。"};
const state={ledgerBackend:true,text:question,recallIntent:"RECALL",planDigest:digest,historyDependency:"OPTIONAL",ledgerCue:empty};

test("optional requires a consistent plan, healthy emptiness or a delivered proof",()=>{
  assert.equal(responseScope(state,false),"OPEN_DIALOGUE");
  assert.equal(responseScope({...state,ledgerCue:proof}),"GROUNDED_HISTORY");
  assert.equal(responseScope({...state,ledgerCue:proof},false),"UNRESOLVED_HISTORY");
  for(const change of [{planDigest:undefined},{planDigest:"d".repeat(64)},{rpcFailed:true},
      {historyDependency:"REQUIRED"},{ledgerCue:null},{inventoryIntent:true},{recallIntent:"QUIET"}])
    assert.equal(responseScope({...state,...change}),"UNRESOLVED_HISTORY");
  for(const change of [{provider_status:"FAILED"},{retrieval_status:"DEGRADED_LEXICAL"},
      {index_freshness:"PARTIAL"},{vector_coverage:{pending:2}},{evidence_status:"INCOMPLETE_EVIDENCE"},
      {proof_ids:["fake"]},{mode:"RECALL_SILENT"},{history_dependency:"REQUIRED"}])
    assert.equal(responseScope({...state,ledgerCue:{...empty,...change}}),"UNRESOLVED_HISTORY");
  for(const change of [{locked:true},{ledgerCue:{mode:"COMPLY_SILENT"}},{ledgerCue:{retrieval_status:"POLICY_BLOCKED"}}])
    assert.equal(responseScope({...state,...change}),"POLICY_SILENT");
});

async function turn(raw,change="",cue=empty,promptText=question){
  const hooks={},sections=[],authority=new RuntimeAuthority(),controller=new AbortController();
  const model={provider:"local",model:"fixture"};
  const agent={session:{id:"s",header:{audience_context:"private",local_judgment:"ok"}},model:{current:()=>model}};
  const message={id:"m",role:"user",source:{kind:"user"},content:[{type:"text",text:promptText}]};
  const event={agent,message,turn:1,signal:controller.signal};
  let epoch=2,finished=false,called=false,early=0;
  const client={close(){},async call(method){
    if(method==="ledger.privacy")return {...summary,locked:false,governance:epoch,recall_gate:{version:1,intent:"RECALL"}};
    if(method==="turn.prepare")return {...summary,public_items:[]};
    if(method==="ledger.prepare_cue"){
      if(change==="rpc")throw Error("offline fixture");
      return change==="digest"?{...cue,plan_digest:"f".repeat(64)}:cue;
    }
    return {};
  }};
  async function* provider(){
    called=true;
    yield {type:"block-start",index:0,blockType:"text"};
    for(const text of raw)yield {type:"text-delta",index:0,text};
    yield {type:"block-end",index:0,block:{type:"text",text:raw}};
    yield {type:"finish",reason:{kind:"stop"}};
    if(change==="epoch")epoch++;
    if(change==="abort")controller.abort();
    if(change==="role")authority.changed("r","s");
    if(change==="header")agent.session.header.audience_context="bystander_present";
    if(change==="session")agent.session.id="other";
    finished=true;
  }
  const dispatch=req=>hooks["llm/stream"](req,()=>provider());
  attach({on:(name,fn)=>hooks[name]=fn,commands:{register(){}},tools:{register(){}},
    systemPrompt:{section:r=>sections.push(r),context(){}},llm:{stream:dispatch}},
    client,{roleId:"r",v2LedgerRecall:true,authority,topics:[],localModel:model});
  try{
    hooks["agent/inbox/claimed"](event);
    const prompt=await hooks["system-prompt/assemble"]({}, {agent},async()=>({sections:[...sections],contexts:[]}));
    const context=prompt.sections.map(s=>s.text).join("\n");
    await hooks["agent/pre-step"]({...event,messages:[message]},async()=>({kind:"enter"}));
    const frames=[];
    for await(const f of dispatch({sessionId:"s",...model,signal:controller.signal,
        messages:[{role:"system",content:context},message]})){
      if(!finished && called)early++;
      frames.push(f);
    }
    const answer=frames.filter(f=>f.type==="text-delta").map(f=>f.text).join("");
    assert.equal(answer,frames.find(f=>f.type==="block-end")?.block.text??"");
    return {answer,frames,early,called,context};
  }finally{await hooks.dispose?.();}
}

test("healthy empty history allows genuine conversation without a refusal in the prompt",async()=>{
  for(const raw of ["我在呢。你印象最深的是哪件小事？","有时候，光是想想就觉得暖。我们一起慢慢聊吧。",
      "不着急，想从哪里说起都好。","听起来你有些怀念，愿意跟我分享吗？"]){
    const r=await turn(raw);
    assert.ok(r.called);
    assert.equal(r.early,0);
    assert.equal(r.answer,raw);
    assert.ok(!r.context.includes(refusal));
  }
});

test("unwitnessed claims never escape on delta, block-end or metadata",async()=>{
  for(const raw of ["你那天去了石桥，还摘了一朵花。","你说过「好想回家」。","原话是：真难忘。",
      "去年三月五日那天很开心。","2025-04-08，你来过。","一共见了十七次。","我记得你送过我一枝花。",
      "那次我们一起坐船看日出。","你在旧街买了糖果。"]){
    const r=await turn(raw);
    assert.ok(r.called && r.answer);
    assert.equal(r.early,0);
    assert.ok(!JSON.stringify(r.frames).includes(raw));
    assert.notEqual(r.answer,refusal);
  }
});

test("mid-generation authority changes discard all frames",async()=>{
  for(const change of ["epoch","abort","role","header","session"]){
    const r=await turn("我陪你聊聊。",change);
    assert.ok(r.called);
    assert.deepEqual(r.frames,[],change);
  }
});

test("RPC and digest errors never fall through to open dialogue",async()=>{
  for(const change of ["rpc","digest"]){
    const r=await turn("你上次买了花。",change);
    assert.equal(r.called,false);
    assert.equal(r.answer,refusal);
  }
});

test("delivered optional evidence reaches the ordinary grounded path",async()=>{
  const reply="你给雪人戴了草帽。";
  const r=await turn(reply,"",proof);
  assert.ok(r.context.includes(proof.text));
  assert.equal(r.answer,reply);
});

test("subjective reminiscence keeps warm invitations and buffers invented details",async()=>{
  const prompt="忙完这一阵，你还记得哪件小事最有意思？";
  for(const raw of ["辛苦啦，终于能歇一歇了。我陪你慢慢聊。",
      "你终于闲下来了，真好。想从哪一件说起？","我也喜欢听这些小插曲。你最先想到什么？",
      "你忙完了这一阵，先歇歇吧。想聊什么我都听。",
      "有些事，想起来就让人忍不住笑。要不要挑一件讲给我听？",
      "我在呢。我们一起回忆一下吧，哪一件让你印象最深？"]){
    const r=await turn(raw,"",empty,prompt);
    assert.equal(r.answer,raw);
    assert.equal(r.early,0);
  }
  for(const raw of ["星期三你给我送了花。","一共发生过三次。","总共两件小事。",
      "你的原话是「去海边吧」。","你在院子里捡了一只猫。","我们一起看过海上的日出。",
      "那天湖面结冰了。","上次你带我沿着长街散步。","你把纸船放进了溪水里。","我们一起在海边捡贝壳。"]){
    const r=await turn(raw,"",empty,prompt);
    assert.ok(r.called && r.answer);
    assert.equal(r.early,0);
    assert.ok(!JSON.stringify(r.frames).includes(raw),raw);
  }
});
