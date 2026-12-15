import test from "node:test";
import assert from "node:assert/strict";
import {attach} from "../../dist/host/plugin.js";
import {staticAnchorExamples as anchors,ANCHOR_EXAMPLES_VERSION,emptyRecallNotice,expressionContext,expressionQuery,askingAboutPast} from "../../dist/host/expression.js";
import {yellowRedStream} from "../../dist/host/yellow-red-guard.js";

const msg=(role,text)=>({id:role,role,source:{kind:role==="assistant"?"model":"user"},content:[{type:"text",text}]});
const lie="你上次跟我说过露营时看见了白鹿。", question="还记得我上次说过什么吗？";
function frames(text){return [{type:"block-start",index:0,blockType:"text"},{type:"text-delta",index:0,text},
  {type:"block-end",index:0,block:{type:"text",text}},{type:"finish",reason:{kind:"stop"}}];}
function harness(options={}){
  let dynamic,section,index=0,agent={session:{id:"isolated",header:{audience_context:"private",local_judgment:"ok"}},model:{current:()=>model}};
  const model=options.model??{provider:"cloud",model:"demo"},hooks=new Map(),events=[],sent=[],retries=[],tools=[];
  const prepared={route:"slow",roleplay_active:options.roleplay??true,profile_text:"占位角色",public_items:[],...options.prepared};
  const client={async call(n,c,p){if(n==="ledger.privacy")return {locked:false,restricted_history:false};events.push([n,p]);return n==="turn.prepare"?prepared:n==="memory.query"?{public_items:[]}:{};},close(){}};
  const ctx={on:(n,fn)=>hooks.set(n,fn),systemPrompt:{section:x=>section=x,context:x=>dynamic=x.text},tools:{register:x=>tools.push(x)},commands:{register(){}},
    llm:{stream:r=>{if(r.purpose==="persona-yellow-retry"){retries.push(r);return options.retry?.(r)??frames("这件事情我记不准。");}
      return hooks.get("llm/stream")(r,()=>frames(options.raw??lie));}}};
  attach(ctx,client,{topics:[],autoDelayMs:86400000,...options.config});
  const turn=async(text=question)=>{
    const message={...msg("user",text),id:"m"+(++index)};
    hooks.get("agent/inbox/claimed")({agent,message,turn:index});
    const result=await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[section],contexts:[]}));
    return {sections:result.sections,prompt:result.sections.map(r=>r.text).join("\n"),material:dynamic({agent}),message};
  };
  async function answer(input,raw=lie){
    const request={...model,sessionId:"isolated",messages:[input],signal:AbortSignal.timeout(5000)};
    const before=structuredClone(request.messages);
    const output=await Array.fromAsync(hooks.get("llm/stream")(request,()=>frames(raw)));
    const visible=output.filter(f=>f.type==="text-delta").map(f=>f.text).join("");
    assert.equal(output.find(f=>f.type==="block-end").block.text,visible);
    assert.deepEqual(request.messages,before);
    const m=msg("assistant",visible);
    hooks.get("session/event")(agent.session,{type:"assistant/message",seq:2,data:{message:m}});
    hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
    await hooks.get("session/flush")(agent.session);
    sent.push(events.filter(([n])=>n==="turn.append").at(-1)[1].assistant_text);
    return visible;
  }
  return {turn,answer,retries,sent,tools,agent,events,count:key=>events.filter(([n,p])=>n==="telemetry.record"&&p.metric_key===key).length,close:()=>hooks.get("dispose")?.()};
}

test("static four anchors are byte-stable across turns in both role modes",async()=>{
  assert.equal(ANCHOR_EXAMPLES_VERSION,"v4");
  assert.ok([...anchors].length<=500 && anchors.includes("英文用英文") && anchors.includes("I have no record"));
  assert.equal(anchors.split(/(?:一|二|三|四)、用户：/u).length,5);
  assert.equal(anchors.split(emptyRecallNotice).length-1,2);
  for(const roleplay of [false,true])for(const expressionGuard of [false,true]){
    const h=harness({roleplay,config:{expressionGuard},prepared:{hot_memory:{top_memories:[{memory_id:"private",body:"私有占位哨兵"}]}}});
    try {const a=await h.turn("早安"),b=await h.turn("我刚到家。");
      assert.equal(a.prompt,b.prompt);assert.equal(a.prompt.split(anchors).length,2);
      assert.doesNotMatch(a.prompt,/私有占位哨兵/u);assert.ok(a.prompt.length>=1000 && a.prompt.length<=2500);
    }finally{await h.close();}
  }
});

test("empty notices respect shared 600 bytes with or without hot material, fiction and hypothesis",()=>{
  for(const q of ["我最爱吃什么","我养过什么？","我住在哪？","我用什么笔？","我有没有去过海边","我以前提过什么？"])assert.ok(askingAboutPast(q),q);
  for(const q of ["假如我以前住在山里呢？","请写一篇关于以前的虚构故事。"])assert.equal(askingAboutPast(q),false);
  for(const hot of [null,{top_memories:[{body:"热记忆哨兵",memory_id:"h"}]}]){
    const s={c:{},text:question,prepared:{hot_memory:hot,public_items:[]}};
    const main=expressionContext(s),tool=expressionQuery(s,{public_items:[]});
    assert.ok(main.includes(emptyRecallNotice) && main.includes("本轮没有核实到相关往事。"));assert.equal(tool,"");
    assert.ok(Buffer.byteLength([main,tool,expressionQuery(s,{public_items:[{text:"长".repeat(400)}]})].filter(Boolean).join("\n").trimEnd())<=600);
    s.prepared.verified_answer={kind:"identifier",value:"42"};assert.ok(!expressionContext(s).includes(emptyRecallNotice));
  }
});

test("safe sentence and fenced code stream before provider resumes",async()=>{
  let release;
  const gate=new Promise(r=>release=r);
  async function* stream(){yield {type:"text-delta",text:"我在听。"};await gate;yield {type:"text-delta",text:"\n```\n"};yield {type:"text-delta",text:lie+"default-workspace\n```"};}
  const it=yellowRedStream(stream(),{text:question,prepared:{}},{request:{},local:false,config:{},count(){},retry(){throw Error();}});
  assert.equal((await it.next()).value.text,"我在听。");release();
  assert.equal((await Array.fromAsync(it)).map(f=>f.text).join(""),"\n```\n"+lie+"default-workspace\n```");
});

test("storage, protocol and acute contact repairs use zero retries",async()=>{
  for(const [raw,prepared,key,forbidden] of [
    ["已置顶。",{},"red_cards","已置顶"],["已存进长期记忆。",{},"red_cards","已存进"],
    ["去default-workspace。<persona_query>{}</persona_query>嗯。",{},"protocol_strips","persona_query"],
    ["请拨当地热线000-0000。",{care_state:{active:true,severity:"acute",record_id:"fixture"}},"red_cards","000"],
  ]){
    const h=harness({prepared});try{const {message}=await h.turn();const visible=await h.answer(message,raw);
      assert.ok(!visible.includes(forbidden));assert.ok(h.count(key)>0);assert.equal(h.retries.length,0);
    }finally{await h.close();}
  }
});
test("cloud edits a bad sentence next to safe prose; fallback rotates",async()=>{
  const samples=[];
  for(const raw of ["我在听。"+lie,lie+"我们接着聊吧。"]){
    const h=harness();try{const {message}=await h.turn();samples.push(await h.answer(message,raw));
      assert.equal(h.count("light_edits"),1);assert.equal(h.retries.length,0);
    }finally{await h.close();}
  }
  assert.notEqual(samples[0].replace("我在听。",""),samples[1].replace("我们接着聊吧。",""));
});
test("local model, local-only policy and empty slow tool query never retry",async()=>{
  for(const mode of ["local","localOnly","tool"]){
    const local={provider:"ollama",model:"fixture"};
    const h=harness(mode==="local"?{model:local}:mode==="localOnly"?{config:{settings:{flags:()=>({enabled:true,localOnlyMode:true})},localModel:local}}:{});
    try{const {message}=await h.turn();
      if(mode==="tool")await h.tools.find(t=>t.name==="persona_query").execute({intent:"open"},{agent:h.agent});
      assert.ok(!(await h.answer(message)).includes(lie));assert.equal(h.retries.length,0);assert.equal(h.count("red_cards"),1);
    }finally{await h.close();}
  }
});
test("a tool step or interrupted provider cannot spend a cloud retry",async()=>{
  for(const reason of ["tool-calls","aborted"]){
    const raw=frames(lie);raw.at(-1).reason={kind:reason};
    const counts=[];
    const output=await Array.fromAsync(yellowRedStream(raw,{text:question,prepared:{}},{
      request:{},local:false,config:{},count:k=>counts.push(k),retry:()=>assert.fail("unexpected retry")}));
    assert.ok(!counts.includes("yellow_retries"));assert.ok(counts.includes("red_cards"));
    assert.ok(!output.find(x=>x.type==="block-end").block.text.includes(lie));
  }
});
for(const mode of ["accepted","repeat","timeout","error","prefill","local-opt-in"]){
  test("one-shot retry "+mode+" keeps final history clean",async()=>{
    const h=harness({model:mode==="local-opt-in"?{provider:"ollama",model:"test"}:null,
      config:{yellowRetryTimeoutMs:mode==="timeout"?15:500,supportsPrefill:mode==="prefill",allowLocalYellowRetry:mode==="local-opt-in"},
      retry:r=>mode==="repeat"?frames(lie):mode==="timeout"?new Promise((_,reject)=>r.signal.addEventListener("abort",()=>reject(Error()))):
        mode==="error"?Promise.reject(Error()):frames("我记不清了。")});
    try{const {message}=await h.turn();const output=await h.answer(message,(mode==="prefill"?"嗯。":"")+lie);
      const [retry]=h.retries;assert.equal(h.retries.length,1);
      const reminder=retry.messages.at(mode==="prefill"?-2:-1).content[0].text;
      assert.ok([...reminder].length<=(mode==="local-opt-in"?30:40));assert.doesNotMatch(reminder,/核验|打回|拦截|虚构小故事不受限/u);
      if(mode==="prefill"){assert.equal(retry.messages.at(-1).role,"assistant");assert.equal(retry.messages.at(-1).content[0].text,"嗯。");assert.equal(output,"嗯。我记不清了。");}
      assert.deepEqual(h.sent,[output]);assert.ok(!output.includes(lie) && !output.includes(reminder));
      assert.equal(h.count("yellow_retries"),1);assert.equal(h.count("yellow_retry_success"),["accepted","prefill","local-opt-in"].includes(mode)?1:0);
    }finally{await h.close();}
  });
}

test("rc18 keeps the actual persona-memory section byte-identical for both orders, roles and card counts", async()=>{
  const user={speaker:"user",spoken_date:"2025-04-22",text:"我准备试穿一件雨衣。"};
  const assistant={speaker:"assistant",spoken_date:"2025-04-21",text:"我先把织物晾干。"};
  const scenarios=[[],[user],[user,assistant],[assistant,user],[user,assistant,user,assistant]];
  let baseline;
  for(const roleplay of [false,true])for(const items of scenarios){
    const h=harness({roleplay,prepared:{profile_text:roleplay?"我是园丁。":"",public_items:items,
      ...(items.length===4?{mood_cause_visible:true,emotion_causes:["小径涨水。"]}:{})}});
    try {
      const {sections}=await h.turn("说说当时发生了什么。");
      const matches=sections.filter(section=>section.name==="persona-memory");
      assert.equal(matches.length,1);
      assert.equal(matches[0].interpolate,false);
      const actual=Buffer.from(matches[0].text,"utf8");
      baseline??=actual;
      assert.deepEqual(actual,baseline);
      assert.ok(matches[0].text.endsWith(anchors));
      if(items.length>=2)assert.ok(sections.some(section=>section.name==="persona-memory:wording"));
    } finally {await h.close();}
  }
});
