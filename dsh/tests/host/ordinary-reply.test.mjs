import test from "node:test";
import assert from "node:assert/strict";
import {ordinaryStream, auditSources,wantsFiction} from "../../dist/host/ordinary-reply.js";
import {attach} from "../../dist/host/plugin.js";
import {characterReply} from "../../dist/host/character-reply.js";

const state={text:"你是捂着书页长大的吗？",prepared:{roleplay_active:true,profile_text:"我叫知玄。我喜欢青茶。",emotion_text:"平静。",
  private:"PRIVATE_INNER",egg_job:{private:"PRIVATE_EGG"}},recalled:"PRIVATE_RECALLED",auditQueries:[]};
function frames(chunks,reason="stop"){
  return [{type:"block-start",index:0,blockType:"text"},...chunks.map(text=>({type:"text-delta",index:0,text})),
    {type:"block-end",index:0,block:{type:"text",text:chunks.join("")}},{type:"finish",reason:{kind:reason},usage:{inputTokens:5}}];
}
const collect=async(it)=>Array.fromAsync(it);
const output=f=>f.filter(x=>x.type==="text-delta").map(x=>x.text).join("");
const closed=f=>f.find(x=>x.type==="block-end"&&x.block?.type==="text")?.block.text;

test("a missing detail from the current conversation is handed to the driver without a topic-specific rewrite",async()=>{
  const {expressionContext}=await import("../../dist/host/expression.js");
  const {cleanProtocolStream}=await import("../../dist/host/protocol-text.js");
  for(const prior of ["今晚晚饭吃得好饱","这本书我看完了"]){
    const view=expressionContext({c:{session_id:"s"},prepared:{related_memory:"本对话中用户刚说过："+prior}},false);
    assert.ok(view.includes(prior));assert.match(view,/未包含未提及的细节/u);
    const text="你只提到「"+prior+"」，还没有说那处细节。";const out=await collect(cleanProtocolStream(frames([text])));
    assert.equal(output(out),text);assert.equal(closed(out),text);
  }
});

test("conversational recall binds times, speakers, literal quotes and named details to the right records",async()=>{
  const row={speaker:"user",relative_day:"今天",period:"下午",time:"14:09",date:"2026-12-02"};
  const s={...state,text:"今天下午咱聊了什么",prepared:{...state.prepared,conversation_recall:"下午的两条发言",
    verified_answer:{kind:"speech",render_mode:"conversational",records:[
      {...row,user_sentence:"我家的小猫咪叫咕噜。",summary:"小猫咪叫咕噜。"},
      {...row,user_sentence:"我家的小狗狗叫呼呼。",summary:"小狗狗叫呼呼。"}]}}};
  const check=async text=>output(await collect(ordinaryStream(frames([text]),s,()=>assert.fail("deterministic check"))));
  for(const text of ["今天下午两点多，你跟我聊到咕噜和呼呼。","你的小猫咪叫咕噜，还有小狗狗叫呼呼。","想再聊聊它们吗？",
    "您告诉我家里的小猫咪叫咕噜，小狗狗叫呼呼。","你说过“我家的小狗狗叫呼呼”。"])assert.equal(await check(text),text,text);
  for(const text of ["你的小猫叫呼呼。","你说过“小猫和小狗一起跑”。","你提过烤鸭。","昨天两点多你聊到咕噜。",
    "今天下午三点多你提到呼呼。","我当时告诉你咕噜的事。","在default-workspace里聊过。","你当时在九龙。"])
    assert.doesNotMatch(await check(text),/小猫叫呼呼|一起跑|烤鸭|昨天|三点多|告诉你|workspace|九龙/u,text);
  assert.ok(auditSources(s).some(x=>x.text.includes("两点多")));
});

test("only the service receipt can confirm a save or a successful pin",async()=>{
  const question={...state,text:"有两条新线索，帮我记一下。"};
  const noReview=()=>assert.fail("a model must not certify a write");
  for(const operations of [undefined,{action:"pin",state:"noop"},{action:"pin",state:"pending"}]) {
    const s={...question,memoryAction:operations};
    const falseAck=await collect(ordinaryStream(frames(["我已经把这两条线索","牢牢记在心里啦！"]),s,noReview));
    assert.match(output(falseAck),/还没确认/u);
    assert.equal(closed(falseAck),output(falseAck));
    const falsePin=await collect(ordinaryStream(frames(["我已经把它置顶了。"]),s,noReview));
    assert.match(output(falsePin),/还没有成功/u);
  }
  const done=await collect(ordinaryStream(frames(["已经置顶成功。"]),{
    ...question,memoryAction:{action:"pin",state:"ready"}},noReview));
  assert.equal(output(done),"这次置顶已生效。");
  const ordinary=await collect(ordinaryStream(frames(["我还没有确认存进长期记忆。"]),question,noReview));
  assert.equal(output(ordinary),"我还没有确认存进长期记忆。");
  for(const content of ["目前还没确认写入。","你想核对哪一项？"]) {
    const reply=await characterReply({kind:"field_scope",status:"receipt",content},
      "我叫鸣秋。","你记下没有",async()=>JSON.stringify({tone:"亲近",lines:["【情况】。"]}));
    assert.equal(reply,content);
  }
});

test("a neutral role cannot enact distress in ordinary dialogue, including across streamed chunks",async()=>{
  const result=await collect(ordinaryStream(frames(["呜","呜……主人怎么突然这么凶啦？","我听到了。"]),state,async()=>{
    assert.fail("the local mood check needs no model verdict");
  }));
  assert.equal(output(result),"我听到了。");
  assert.equal(closed(result),output(result));
  const hurt={...state,prepared:{...state.prepared,emotion_text:"委屈（明显），用户此前对角色说了贬低的话。"}};
  const same="呜呜……你刚才语气好重。";
  assert.equal(output(await collect(ordinaryStream(frames([same]),hurt,async()=>"{}"))),same);
  const quoted="“呜呜”是故事里的声音。";
  assert.equal(output(await collect(ordinaryStream(frames([quoted]),state,async()=>"{}"))),quoted);
  const neutral={...state,text:"你怎么又搞砸了。",prepared:{...state.prepared,profile_text:"杏枝 · 整理员",
    emotion_job:{job_id:"grounded-cue"},moodPreviewError:"invalid_input"}};
  for(const sentence of ["（耳朵耷拉下来，尾巴轻轻扫过桌角，声音里带点委屈）",
    "*目光躲闪，拳头握紧*","杏枝心里有点委屈。","（语调听上去格外开心）"]){
    const framesOut=await collect(ordinaryStream(frames([sentence,"我听到了。"]),neutral,async()=>'{"keep":[]}'));
    assert.equal(output(framesOut),"我听到了。");
    assert.equal(closed(framesOut),output(framesOut));
  }
});

test("the ordinary reply streams friendly text, audits only original suspect sentences and never sends private history",async()=>{
  const calls=[];
  const response=async job=>{
    calls.push(job);assert.equal(job.purpose,"persona-fact-review");
    const data=JSON.parse(job.messages[1].content);
    assert.equal(data.claims.length,2);
    assert.doesNotMatch(JSON.stringify(data),/PRIVATE|长大的吗|非候选随意聊天/);
    const liked=data.claims.find(c=>c.text.includes("青茶"));
    return JSON.stringify({keep:[{index:liked.index,source:"profile",quote:"我喜欢青茶。"}]});
  };
  const trace=ordinaryStream(Promise.resolve(frames(["非候选随意聊天。","（我捂着","书页）","我喜欢青茶。","说说你吧。"])),state,response);
  assert.equal((await trace.next()).value.type,"block-start");
  assert.equal((await trace.next()).value.text,"非候选随意聊天。");
  assert.equal(calls.length,0);
  const final=await collect(trace);
  assert.equal(output(final),"我喜欢青茶。说说你吧。");
  assert.equal(closed(final),"非候选随意聊天。我喜欢青茶。说说你吧。");
  assert.deepEqual(final.at(-1).usage,{inputTokens:5});assert.equal(calls.length,1);
});
test("failed reviews, invented IDs/quotes, copied fragments, and injected replacement text cannot create facts",async()=>{
  const candidate="我喜欢青茶，也住在冰岛。";
  for(const answer of [null,"{","{}",{keep:[{index:0,source:"invented",quote:candidate}]},
    {keep:[{index:0,source:"profile",quote:"我喜欢青茶。"}]},
    {keep:[{index:0,source:"profile",quote:"我喜欢青茶。",replacement:"我是皇帝"}]}]){
    const out=await collect(ordinaryStream(frames([candidate]),state,async()=>{
      if(answer===null)throw new Error("offline SECRET");return typeof answer==="string"?answer:JSON.stringify(answer);
    }));
    assert.equal(output(out),"这件事我还说不准。");assert.equal(closed(out),output(out));
  }
});
test("technical text, intentional fiction, user hypotheses and tool rounds keep their boundaries",async()=>{
  const fail=()=>assert.fail("unexpected reviewer");
  for(const text of ["给我编个小故事。","请写一段童话。","写一个虚构场景。"])assert.equal(wantsFiction(text),true,text);
  for(const text of ["我是不是让你编故事了？","请不要编故事。","你小时候住在岛上吗？"])assert.equal(wantsFiction(text),false,text);
  assert.ok(!auditSources(state).some(s=>s.id==="current_user"));
  const technical="遍历终点后返回总代价。\n```txt\n我捂着书页。\n```\n";
  assert.equal(output(await collect(ordinaryStream(frames([technical]),state,fail))),technical);
  const f=frames(["我叫照夜。"]);f.splice(-1,0,{type:"block-start",index:1,blockType:"tool-call"},
    {type:"block-end",index:1,block:{type:"tool-call",name:"persona_query",arguments:{}}});f.at(-1).reason={kind:"tool-calls"};
  const result=await collect(ordinaryStream(f,state,fail));assert.equal(output(result),"我叫照夜。");assert.deepEqual(result.slice(-3),f.slice(-3));
});
test("after persona_query, only current public results can support the final reply, even through re-entrant middleware",async()=>{
  const hooks=new Map(),tools=new Map(),reviews=[];
  const evidence="你上次说过喜欢渔港的青砖桥。";
  const ctx={on:(n,h)=>hooks.set(n,h),systemPrompt:{section(){},context(){}},commands:{register(){}},
    tools:{register(t){tools.set(t.name,t);}},llm:{stream(req){
      reviews.push(req);
      return hooks.get("llm/stream")(req,async function*(){
        const {claims,sources}=JSON.parse(req.messages[1].content[0].text);
        const source=sources.find(s=>s.text===evidence);
        assert.match(source.id,/^query/);assert.equal(claims[0].text,evidence);
        yield {type:"text-delta",text:JSON.stringify({keep:[{index:0,source:source.id,quote:evidence}]})};
        yield {type:"finish",reason:{kind:"stop"}};
      });
    }}};
  attach(ctx,{async call(method){if(method==="ledger.privacy")return {locked:false,restricted_history:false};if(method==="turn.prepare")return state.prepared;
    return method==="memory.query"?{public_items:[{text:evidence,raw:"NEVER_FORWARD"}],related_memory:"旧码头有青砖桥。"}:{state:"ready"};}},{expressionGuard:true,topics:[]});
  const agent={session:{id:"main1",header:{audience_context:"private",local_judgment:"ok"}}},message={id:"u1",role:"user",source:{kind:"user"},content:[{type:"text",text:state.text}]};
  hooks.get("agent/inbox/claimed")({agent,message,turn:1});
  await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
  await tools.get("persona_query").execute({},{agent});
  const req={model:"example",provider:"model",sessionId:"main1",signal:new AbortController().signal,messages:[{role:"assistant",text:"PRIVATE_ASSISTANT_PAST"}]};
  const out=await collect(hooks.get("llm/stream")(req,()=>frames([evidence])));
  assert.equal(reviews.length,1);assert.equal(output(out),evidence);
  assert.doesNotMatch(JSON.stringify(reviews[0]),/PRIVATE_|NEVER_FORWARD|捂着书页长大的吗/);
  assert.notEqual(reviews[0].sessionId,req.sessionId);assert.equal(reviews[0].tools,undefined);
});

test("the current emotion must come from the live mood, while temperament stays in the published profile",async()=>{
  const calm={...state,text:"你现在生气吗？",prepared:{profile_text:"我脾气急，容易生气。称呼用户为师姐。",emotion_text:"平静。近期没有仍在影响语气的情绪。"}};
  const choose=(id,quote)=>async job=>{
    const {claims}=JSON.parse(job.messages[1].content);
    return JSON.stringify({keep:claims.map(c=>({index:c.index,source:id,quote}))});
  };
  const wrong=await collect(ordinaryStream(frames(["我现在很愤怒。"]),calm,choose("profile","容易生气")));
  assert.equal(output(wrong),"师姐，我现在平静。");
  const directly=await collect(ordinaryStream(frames(["我现在挺平静的。"]),calm,choose("emotion","平静")));
  assert.equal(output(directly),"我现在挺平静的。");
  const consistent=await collect(ordinaryStream(frames(["我脾气急，容易生气。"]),calm,choose("profile","我脾气急，容易生气。")));
  assert.equal(output(consistent),"我脾气急，容易生气。");
  const wrongSpeaker={...state,text:"我喜欢青茶。",prepared:{profile_text:"我是河湾的看守。",emotion_text:"平静。"}};
  const copied=await collect(ordinaryStream(frames(["我喜欢青茶。"]),wrongSpeaker,choose("current_user","我喜欢青茶。")));
  assert.equal(output(copied),"这件事我还说不准。");
});
