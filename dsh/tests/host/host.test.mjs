import test from "node:test";
import assert from "node:assert/strict";
import { once } from "node:events";
import { MemoryClient } from "../../dist/host/client.js";
import { modelSender,runWorker } from "../../dist/host/models.js";
import { attach } from "../../dist/host/plugin.js";
import { characterReply } from "../../dist/host/character-reply.js";
import { methodView } from "../../dist/host/models.js";

test("automatic method presentation keeps every independent reference and restores only issued aliases",()=>{
  const refs=["record-a","record-b","S1"];
  const job={source_refs:refs,messages:[{role:"system",content:"原指令"},{role:"user",content:JSON.stringify({
    sources:refs.map((ref,i)=>({ref,text:i<2?"核对原话":"检查来源"}))})}]};
  const view=methodView(job),data=JSON.parse(view.job.messages[1].content);
  assert.deepEqual(data.sources,[{refs:["S2","S3"],text:"核对原话"},{refs:["S4"],text:"检查来源"}]);
  assert.deepEqual(view.restore({evidence_refs:["S2","S3","S4","bad"]}).evidence_refs,[...refs,"bad"]);
  assert.equal(JSON.parse(job.messages[1].content).sources.length,3);
});

test("venue conversation keeps both speakers and order while the role chooses its phrasing",async()=>{
  const input={kind:"venue",status:"found",venue:"松桥面馆",intent:"visit",records:[
    {speaker:"user",spoken_at:"2026-11-03T12:00:00Z",excerpt:"汤太咸"},
    {speaker:"user",spoken_at:"2026-11-21T12:00:00Z",excerpt:"面煮得刚好"}]};
  const profile="我叫钟羽，我叫对方“师姐”。";
  const result=await characterReply(input,profile,"昨天去那家吃饭了。",async j=>{
    const p=JSON.parse(j.messages[1].content);
    assert.deepEqual(p.已核实,{店名:"松桥面馆",用户先前的发言摘录:"汤太咸",用户后来一次的发言摘录:"面煮得刚好"});
    return JSON.stringify({tone:"亲近",address:"师姐",opening:"是",ending:"这一次呢？",text:"你上次觉得太咸。"});
  });
  assert.match(result,/^师姐，.*松桥面馆.*你先前.*汤太咸.*后来.*面煮得刚好.*这一次呢？/u);
  assert.doesNotMatch(result,/2026|上次觉得太咸/u);
  const unclear=await characterReply({kind:"venue",status:"ambiguous",candidates:["渡口小馆","松桥面馆"]},profile,
    "昨天去那家吃饭了。",async()=>JSON.stringify({ending:"你指的是【候选】？",address:"师姐"}));
  assert.match(unclear,/师姐.*渡口小馆还是松桥面馆？$/u);
  assert.doesNotMatch(unclear,/太咸|面煮/u);
  const unknown=await characterReply({kind:"venue",status:"unknown"},profile,"昨天去那家吃饭了。",
    async()=>JSON.stringify({tone:"郑重、简洁",address:"师姐"}));
  assert.match(unknown,/师姐.*您指的是哪家店？$/u);
  assert.doesNotMatch(unknown,/面馆|松桥|小馆|渡口/u);
});
import { fileURLToPath } from "node:url";

function characterFixture(active = true, contexts = [], prepared = {}, llm, roles) {
  const hooks = new Map();
  let contextText;
  const ctx = {
    llm,
    on: (event, handler) => hooks.set(event, handler),
    systemPrompt: {section() {}, context: spec => {contextText = spec.text;}},
    commands: {register() {}}, tools: {register() {}},
  };
  let useNickname = true;
  const calls = [];
  const client = {async call(method) {if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    calls.push(method);
    if (method === "turn.prepare") return {
      roleplay_active:active, profile_text:(active ? "我叫沈棠。" : "") + (useNickname ? "称呼用户为小松。" : ""),
      public_items:["公开往事"], rule_topics:[], ...prepared,
    };
    if (method === "memory.action") useNickname = false;
    return {state:"ready"};
  }};
  attach(ctx,client,{topics:[],roles,expressionGuard:true});
  const stock = [
    {name:"harness:identity",text:"You are an AI agent powered by DeepSeek Harness."},
    {name:"deployment:persona-prefix",text:"You are a coding agent powered by the {{model}} model. You help the user customize DeepSeek Harness itself."},
  ];
  const remaining = [{name:"permissions",text:"宿主权限"}, {name:"deployment:persona-prefix",text:"用户自定义开场"}];
  const assembly = {sections:[...stock,...remaining], contexts};
  const assemble = agent => hooks.get("system-prompt/assemble")(assembly,{agent}, async () => assembly);
  const claim = (agent, text, turn = 1) => {
    const message = {id:String(turn),role:"user",source:{kind:"user"},content:[{type:"text",text}]};
    hooks.get("agent/inbox/claimed")({agent,message,turn});
    return message;
  };
  return {hooks,context:agent => contextText({agent}),calls,claim,assemble,remaining,assembly};
}

const dated={kind:"speech",status:"found",topic:"0721",records:[{
  date:"2026-12-01",time:"19:42",project:"对话测试",summary:"关于苔灯邮局插件验收，编号是「0721」。"}]};
const field={kind:"identifier",status:"found",subject:"薄云邮局",field:"验收编号",value:"0047"};

test("daily speech uses the ordinary model with authorized records and hides default workspace labels",async()=>{
  const row={time:"14:09",date:"2026-12-02",relative_day:"今天",period:"下午",speaker:"user",summary:"小猫咪叫咕噜。"};
  const ev={kind:"speech",status:"found",render_mode:"conversational",records:[row]};
  const f=characterFixture(true,[],{verified_answer:ev,conversation_recall:"下午说过小猫咪叫咕噜。",
    public_items:[{text:"小猫咪叫咕噜。",source_project:"default-workspace"}]});
  const agent={session:{id:"daily",header:{audience_context:"private",local_judgment:"ok"}}};f.claim(agent,"我今天下午和你说过话吗");await f.assemble(agent);
  assert.match(f.context(agent),/14:09/);assert.doesNotMatch(f.context(agent),/default-workspace/);
  const many=Array.from({length:4},(_,i)=>({...row,summary:"此处是摘要".repeat(14),user_sentence:"这一条的完整原话".repeat(16)+i}));
  const long=characterFixture(true,[],{verified_answer:{...ev,records:many},conversation_recall:"重复回执不入模"});
  const second={session:{id:"daily-long",header:{audience_context:"private",local_judgment:"ok"}}};long.claim(second,"今天聊啥了");await long.assemble(second);
  const material=long.context(second).split("\n").filter(s=>s.startsWith('{"时间"')).join("\n");
  assert.ok(material.length>0 && Buffer.byteLength(material,"utf8")<=600);
  assert.doesNotMatch(long.context(second),/重复回执不入模/);
  const send=()=>{throw Error("no style plan");};
  for(const v of ["default-workspace","default","default_workspace"]){
    const out=await characterReply({...ev,render_mode:"strict",records:[{...row,project:v}]},"","几点？",send);
    assert.match(out,/今天 14:09/);assert.doesNotMatch(out,/default|【项目】/);
  }
});

test("the first prompt preserves the service's speaker label exactly once along with its project", async()=>{
  const text="〔助手发言〕我把白绳放在窗边。";
  const f=characterFixture(true,[],{public_items:[{text,speaker:"assistant",source_project:"绳结课"}]});
  const agent={session:{id:"speaker-prompt",header:{audience_context:"private",local_judgment:"ok"}}};
  f.claim(agent,"这句话是谁说的？");
  await f.assemble(agent);
  assert.equal(f.context(agent),"〔项目：绳结课〕"+text);
});

test("empty prefetch gives a short factual boundary; evidence, verified answers and fiction keep their own prompt",async()=>{
  for (const [id,prepared,text,expectBoundary] of [
    ["unconfirmed",{public_items:[]},"我一般是哪一天去上课？",true],
    ["fiction",{public_items:[]},"给我编个小故事。",false],
    ["grounded",{public_items:["我每月都去一次画室。"]},"我以前去过哪？",false],
    ["verified",{public_items:[],verified_answer:field},"编号是什么？",false],
  ]) {
    const f=characterFixture(true,[],prepared);
    const agent={session:{id,header:{audience_context:"private",local_judgment:"ok"}}};
    f.claim(agent,text);
    await f.assemble(agent);
    assert.equal(f.context(agent).includes("查无依据就直说查不到"),expectBoundary,id);
  }
});

test("a mood question can use its verified cue across chats without exposing a file path",async()=>{
  const cause={label:"委屈",quote:"你个笨猫",at:"2026-12-01T14:04:19Z",ref:"internal-ref",
    session_id:"earlier-thread",turn_href:"private/turn.md",memory_links:[{href:"private/memory.md"}]};
  const f=characterFixture(true,[],{emotion_text:"有点委屈",emotion_causes:[cause]});
  const agent={session:{id:"current-thread",header:{audience_context:"private",local_judgment:"ok"}}};
  f.claim(agent,"想和我聊聊你的心情吗？");
  await f.assemble(agent);
  assert.match(f.context(agent),/你个笨猫.*另一段对话/u);
  assert.doesNotMatch(f.context(agent),/private|internal-ref|earlier-thread/u);
  f.claim(agent,"为什么天空是蓝色的？",2);
  await f.assemble(agent);
  assert.doesNotMatch(f.context(agent),/你个笨猫|另一段对话/u);
});

test("a carried feeling leaves the first-turn factual recall and grounded memory in persona-current",async()=>{
  const question="我和你说过一只可爱的小猫咪，同时我还说起另一个生物，那是什么，叫什么名字";
  const f=characterFixture(true,[],{emotion_text:"委屈（明显），延续自之前，本轮没有触发这项感受。",
    public_items:[{text:"有一只可爱的小猫咪，叫做“咕噜”。还有一只可爱的小狗狗，叫做“呼呼”。"}],
    emotion_causes:[{label:"委屈",quote:"走廊里摆着一盆兰花",session_id:"early-chat"}]});
  const agent={session:{id:"new-chat",header:{audience_context:"private",local_judgment:"ok"}}};
  f.claim(agent,question);
  await f.assemble(agent);
  const prompt=f.context(agent);
  assert.match(prompt,/小狗狗.*呼呼/u);
  assert.match(prompt,/委屈（明显），延续自之前/u);
  assert.match(prompt,/情绪只影响说话语气.*先回答用户的具体问题.*本轮提供的记忆.*依据不足.*persona_query/u);
  assert.match(prompt,/本轮没有触发.*先用第一句答清.*不附加自我怀疑、讨安慰或揣测/u);
  assert.doesNotMatch(prompt,/用户在这轮对话里说起了这件事|用哭腔|走廊里摆着一盆兰花/u);
});

test("an old ordinary thread cannot prepare, query or generate as the newly selected character",async()=>{
  const bound=[];
  const roles={active:()=>"role-new",async bind(session,id,messageId){
    bound.push([session.id,id,messageId]);throw new Error("这段聊天属于另一个角色");
  }};
  const f=characterFixture(true,[],{},undefined,roles),agent={session:{id:"old-main",header:{audience_context:"private",local_judgment:"ok"}}};
  f.claim(agent,"你还记得我说过什么吗？");
  await assert.rejects(f.assemble(agent),/另一个角色/);
  assert.deepEqual(bound,[["old-main","role-new","1"]]);
  assert.deepEqual(f.calls,[]);
  assert.equal(f.context(agent),"");
});

test("ordinary recalls are voiced by the current model; only a strict value bypasses it",async()=>{
  for (const answer of [{...field,strict:true},dated,{...field,strict:false}]) {
    const requests=[];
    const llm={async *stream(req) {
      requests.push(req);
      const line=answer.kind==="speech"?"【称呼】，那会儿你在【项目】提过，是【时间】呀。具体是【内容】。":
        "【称呼】，你问的【事项】的【字段】是【值】。";
      yield {type:"text-delta",text:JSON.stringify({address:"小松",lines:[line]})};
      yield {type:"finish",reason:{kind:"stop"}};
    }};
    const f=characterFixture(true,[],{verified_answer:answer},llm),agent={session:{id:"native-main",header:{audience_context:"private",local_judgment:"ok"}}};
    const message=f.claim(agent,answer.strict?"只报编号":"还记得吗？");
    const signal=new AbortController().signal;
    await f.assemble(agent);
    await f.hooks.get("agent/pre-step")({agent,turn:1,messages:[message],signal},async()=>({kind:"enter"}));
    const stream=f.hooks.get("llm/stream");
    const frames=await Array.fromAsync(stream({sessionId:agent.session.id,signal,provider:"current",model:"chosen"},()=>assert.fail("unbound foreground call")));
    const text=frames.find(x=>x.type==="text-delta").text;
    assert.equal(requests.length,answer.strict?0:1);
    if (answer.strict) assert.equal(text,"0047");
    else {
      assert.equal(requests[0].provider,"current");
      assert.equal(requests[0].model,"chosen");
      assert.equal(requests[0].purpose,"persona-memory:character-reply");
      assert.equal(requests[0].tools,undefined);
      assert.match(requests[0].messages[0].content[0].text,/沈棠/);
      assert.equal(text,answer.kind==="speech"?
        "小松，那会儿你在「对话测试」提过，是2026年12月1日 19:42呀。具体是苔灯邮局插件验收的编号是「0721」。":
        "小松，你问的薄云邮局的验收编号是0047。");
    }
    assert.equal(stream({sessionId:"other",signal},()=>"normal"),"normal");
    assert.equal(stream({sessionId:agent.session.id,signal,purpose:"profile"},()=>"normal"),"normal");
  }
});

test("an interrupted or invented reply cannot publish new facts, times, quotes or an assumed name",async()=>{
  const profile="我叫小工。我叫对方“师姐”。";
  const render=plan=>characterReply(dated,profile,"什么时候？",async()=>JSON.stringify(plan));
  const forged=await render({address:"小工",tone:"亲近",lines:["【称呼】，我们看星星时在【项目】聊到【内容】，是【时间】。"]});
  assert.match(forged,/^师姐，是2026年12月1日 19:42呀/);
  assert.match(forged,/对话测试.*苔灯邮局插件验收的编号是「0721」/);
  assert.doesNotMatch(forged,/小工|星星/);
  const cutoff=await characterReply(dated,profile,"时间呢",async()=>{throw Error("transport");});
  assert.match(cutoff,/^师姐，2026年12月1日 19:42/);
  const missing=await render({tone:"郑重",lines:["【时间】就说过了。"]});
  assert.match(missing,/对话测试.*0721/);
  const rows=await characterReply({...dated,records:[...dated.records,{date:"2026-12-02",time:"09:15",project:"甲",summary:"蓝色。"}]},
    profile,"这两天呢",async()=>JSON.stringify({lines:["【时间】你在【项目】提过【内容】。","【项目】里你提过【内容】，是在【时间】。"]}));
  assert.match(rows,/19:42[^\n]+对话测试[^\n]+0721」。\n「甲」里你提过蓝色，是在2026年12月2日 09:15。/);
});

test("scope and uncertainty remain part of the answer even with misleading stylistic suggestions",async()=>{
  const q={...dated,status:"activity_only",day:"2026-12-01",period:"下午",records:[]};
  for (const bad of ["我记得，【情况】。","你说过【情况】。","找到了！【情况】。"]) {
    const text=await characterReply(q,"称「船长」","下午呢",async()=>JSON.stringify({lines:[bad]}));
    assert.match(text,/2026年12月1日下午你确实发过消息/);
    assert.doesNotMatch(text,/我记得|你说过|找到了/);
  }
  const outside=await characterReply({...q,status:"outside_period",records:dated.records},"","上午呢",()=>assert.fail("no role"));
  assert.match(outside,/下午.*依据。\n2026年12月1日 19:42.*对话测试.*0721/);
});

test("actual character wording may start with its authorized listener name and choose a relative clock",async()=>{
  const evidence={...dated,records:[{...dated.records[0],relative_day:"昨天"}]};
  const cases=[
    ["我叫钟羽。我叫对方“师姐”。","师姐","师姐呀，我在【项目】里翻到了，时间是【时间】。当时说的呀，是【内容】。","师姐呀，我在「对话测试」里翻到了，时间是昨天 19:42。"],
    ["我叫陆衡。我称呼对方“阁下”。","阁下","阁下，我翻到了，在【项目】里头，【时间】那条记下的是【内容】。","阁下，我翻到了，在「对话测试」里头，昨天 19:42那条记下的是"],
  ];
  for (const [profile,address,line,prefix] of cases) {
    const send=async()=>JSON.stringify({address,clock:"相对",lines:[line]});
    assert.ok((await characterReply(evidence,profile,"什么时候？",send)).startsWith(prefix));
    assert.match(await characterReply(evidence,profile,"具体日期呢？",send),/2026年12月1日 19:42/);
  }
});

test("a verified first-person sentence keeps its speaker and punctuation; an ordinary summary stays a paraphrase",async()=>{
  const row={...dated.records[0],summary:"用户提到自己的雨衣。",user_sentence:"我最爱戴黄雨衣！"};
  const evidence={...dated,records:[row]};
  const planned=await characterReply(evidence,"我叫钟羽，我叫对方“师姐”。","什么时候？",async job=>{
    assert.doesNotMatch(JSON.stringify(job.messages),/我最爱戴黄雨衣/);
    return JSON.stringify({address:"师姐",lines:["师姐呀，是【时间】。在【项目】里，【原话】。"]});
  });
  assert.equal(planned,"师姐呀，是2026年12月1日 19:42。在「对话测试」里，你当时说过「我最爱戴黄雨衣！」");
  const plain=await characterReply({...evidence,records:[{...row,user_sentence:"你叫我队长"}]},"","什么时候？",null);
  assert.match(plain,/你当时说过「你叫我队长」。$/);
  const paraphrase=await characterReply({...evidence,records:[{...row,user_sentence:undefined}]},"","什么时候？",null);
  assert.match(paraphrase,/你提到自己的雨衣。$/);
  assert.doesNotMatch(paraphrase,/你当时说过「|我最爱戴黄雨衣/);
});

test("first request and tool continuation use the published character and keep runtime material separate", async () => {
  const f = characterFixture(), agent = {session:{id:"main",header:{audience_context:"private",local_judgment:"ok"}}};
  const message = f.claim(agent,"你好啊，给我讲讲你自己吧");
  const first = await f.assemble(agent);
  assert.deepEqual(first.sections.slice(0,-1), f.remaining);
  const character = first.sections.at(-1);
  assert.match(character.text,/沈棠/);
  assert.match(character.text,/第一人称/);
  assert.doesNotMatch(character.text,/公开往事/);
  assert.equal(character.interpolate,false);
  assert.equal(f.context(agent),"公开往事");
  await f.hooks.get("agent/pre-step")({agent,messages:[message],turn:1},async()=>{});
  assert.deepEqual(await f.assemble(agent),first);
  assert.equal(f.calls.filter(method=>method==="turn.prepare").length,1);
  f.claim(agent,"以后别再叫我那个昵称。",2);
  const next = await f.assemble(agent);
  assert.match(next.sections.at(-1).text,/沈棠/);
  assert.doesNotMatch(next.sections.at(-1).text,/小松/);
  assert.match(f.context(agent),/称呼撤回已生效/);
  f.hooks.get("session/event")(agent.session,{type:"turn/end",data:{reason:{kind:"aborted"}}});
  assert.deepEqual(await f.assemble(agent),f.assembly);
});

test("without a published role the host identity survives, and isolated agents never inherit a main character", async () => {
  const f = characterFixture(false), main = {session:{id:"main",header:{audience_context:"private",local_judgment:"ok"}}};
  f.claim(main,"你好");
  assert.deepEqual(await f.assemble(main),f.assembly);
  assert.match(f.context(main),/称呼用户为小松/);
  const active = characterFixture();
  for (const session of [{id:"egg-sample"},{id:"child",header:{origin:"subagent"}},{id:"child2",header:{delegationDepth:1}}]) {
    const agent = {session};
    active.claim(agent,"你好");
    assert.deepEqual(await active.assemble(agent),active.assembly);
    assert.equal(active.context(agent),"");
  }
  assert.deepEqual(active.calls,[]);
});

test("self-introduction uses the character's name while the required root-agent address stays usable for routing", async () => {
  const routing = {name:"subagent:identity", interpolate:false,
    text:'You are the root agent. Your name is "lead".\n\nUse list_agents({}) to find agents.'};
  const cwd = {name:"working-directory",text:"The working directory is /fixture."};
  const active = characterFixture(true,[routing,cwd]), agent = {session:{id:"main",header:{audience_context:"private",local_judgment:"ok"}}};
  active.claim(agent,"你好啊，给我讲讲你自己");
  const assembly = await active.assemble(agent);
  assert.equal(assembly.contexts[0],routing);
  assert.match(assembly.contexts[1].text,/工具路由标识/);
  assert.equal(assembly.contexts[2],cwd);
  const role = assembly.sections.at(-1).text;
  assert.match(role,/直接报出这个姓名/);
  assert.match(role,/自己的名字和对用户的称呼/);
  assert.match(role,/我叫沈棠。称呼用户为小松。/);
  const inactive = characterFixture(false,[routing,cwd]);
  inactive.claim(agent,"你好");
  assert.deepEqual((await inactive.assemble(agent)).contexts,[routing,cwd]);
});

test("resuming a pre-publication session resets the provider prefix only when the role changes", async () => {
  let previousText = "You are a coding agent powered by the model.";
  const session = {id:"resumed",header:{audience_context:"private",local_judgment:"ok"},surface:{nodes:[1,2]},eventAt:seq => seq === 1
    ? {type:"request/header"} : {type:"system/message",data:{message:{content:[{type:"text",text:previousText}]}}}};
  const agent = {session};
  async function prepare(f, turn) {
    const m = f.claim(agent,"你好",turn);
    const assembly = await f.assemble(agent);
    const step = await f.hooks.get("agent/pre-step")({agent,turn,messages:[m]},async()=>({kind:"enter"}));
    return {assembly,step};
  }
  const active = characterFixture();
  const first = await prepare(active,1);
  assert.equal(first.step.startsRequestSeries,true);
  previousText = first.assembly.sections.map(s => s.text).join("\n\n");
  assert.equal((await prepare(active,2)).step.startsRequestSeries,undefined);
  assert.equal((await prepare(characterFixture(false),3)).step.startsRequestSeries,true);
});

test("UTF-8 framing, reversed concurrent replies, restart", async () => {
  const file=fileURLToPath(new URL("./rpc-fixture.mjs",import.meta.url));
  const c=new MemoryClient({command:process.execPath,args:[file]});
  try {
    const results=await Promise.all([c.call("slow",{},{s:"中文\n第二行"}),c.call("fast",{},{s:"另一请求"})]);
    assert.deepEqual(results,[{s:"中文\n第二行"},{s:"另一请求"}]);
    const exited=once(c.child,"close");
    const pending=c.call("slow",{},{}); c.child.kill();
    await assert.rejects(pending);
    await exited;
    assert.deepEqual(await c.call("fast",{},{s:"重启"}),{s:"重启"});
  } finally {c.close();}
});
test("worker uses independent identity, configured model and measured usage", async () => {
  const req=[],metrics=[],ops=[];
  const llm={async *stream(o){req.push(o); yield {type:"text-delta",text:'{"proposals":[]}'};yield {usage:{inputTokens:5,outputTokens:2}};yield {type:"finish",reason:{kind:"stop"}};}};
  const model=modelSender({llm},{provider:"route",model:"m"}, x=>metrics.push(x));
  let done=false;
  const job={job_id:"j",purpose:"extract",role_id:"r",messages:[{role:"user",content:"虚构"}]};
  const client={async call(method,c,p){ops.push({method,c,p});if(method==="job.prepare")return{job:p.purpose==="extract"&&!done?job:null};done=true;return {};}};
  await runWorker(client,{role_id:"r",session_id:"main",turn_id:"t"},model,"manual");
  assert.equal(req.length,1);
  assert.notEqual(req[0].sessionId,"main");
  assert.equal(req[0].tools,undefined);
  assert.deepEqual(metrics[0].usage,{inputTokens:5,outputTokens:2});
  assert.deepEqual(ops.find(x=>x.method==="job.complete").p.output,{proposals:[]});
  assert(ops.every(x=>x.c.origin==="worker"));
});
test("partial JSON followed by failure, truncation or missing finish never commits",async()=>{
  for(const terminal of ["error","aborted","max-tokens",null]){
    const completed=[];
    const worker={async call(method) {
      if(method==="job.complete") completed.push(method);
      return {job:{job_id:"t",role_id:"r",purpose:"clarify",messages:[]}};
    }};
    const sender=modelSender({llm:{async *stream(){
      yield {type:"text-delta",text:'{"proposals":[]}'};
      if(terminal) yield {type:"finish",reason:{kind:terminal}};
    }}},{model:"test",provider:"replay"});
    await assert.rejects(runWorker(worker,{role_id:"r"},sender,"manual"));
    assert.equal(completed.length,0);
  }
});

test("extraction retries truncation or invalid JSON once with the original sources",async()=>{
  for (const failure of ["TRUNCATED","INVALID_JSON","invalid_input"]) {
    let saved;
    const requests=[], outcomes=[];
    const messages=[{role:"system",content:"规则"},{role:"user",content:"合成来源"}];
    const client={async call(method,c,p) {
      if(method==="job.prepare") return {job:p.purpose==="extract" && !saved
        ? {job_id:"j",role_id:"r",purpose:"extract",messages}:null};
      if(method==="job.complete") {
        outcomes.push(p);
        if(failure==="invalid_input" && outcomes.length===1)
          throw Object.assign(new Error(),{code:"invalid_input",diagnostic:"字段错误"});
        saved=p.output;
      }
    }};
    const sender=async job=>{
      requests.push(job.messages);
      if(requests.length===1) {
        if(failure==="TRUNCATED") throw Object.assign(new Error(),{code:"TRUNCATED"});
        return failure==="INVALID_JSON" ? '{"bad":' : '{"bad":true}';
      }
      return '{"proposals":[]}';
    };
    await runWorker(client,{role_id:"r"},sender,"auto");
    assert.equal(requests.length,2);
    assert.deepEqual(requests[1].slice(0,2),messages);
    assert.doesNotMatch(JSON.stringify(requests[1]),/bad/);
    assert.deepEqual(saved,{proposals:[]});
    assert(outcomes.every(p=>p.job_id==="j" && p.op_id==="job-j"));
  }
});

test("two truncated extraction responses leave the job pending",async()=>{
  let attempts=0, submissions=0;
  const client={async call(method,c,p) {
    if (method==="job.complete") submissions++;
    return {job:p.purpose==="extract"?{job_id:"j",role_id:"r",purpose:"extract",messages:[]}:null};
  }};
  await assert.rejects(runWorker(client,{role_id:"r"},async()=>{
    attempts++;
    throw Object.assign(new Error(),{code:"TRUNCATED"});
  },"auto"), /TRUNCATED/);
  assert.equal(attempts,2);
  assert.equal(submissions,0);
});

test("the isolated worker can search a role document, read it, and submit a versioned note", async () => {
  const path="工作资料/回访.md", ref="input/1", text="松桥面馆的汤有点咸。";
  const calls=[], prompts=[];
  let saved;
  const sender=async(job)=>{
    prompts.push(job.messages);
    if(prompts.length===1) return JSON.stringify({document_request:{action:"search",query:"松桥面馆"}});
    if(prompts.length===2) return JSON.stringify({document_request:{action:"read",path}});
    return JSON.stringify({proposals:[],document_changes:[{path,action:"replace",expected_revision:2,entries:[{ref,text}]}]});
  };
  const client={async call(method,ctx,p){
    assert.equal(ctx.origin,"worker");
    if(method==="job.prepare") return {job:p.purpose==="extract" && !saved?{job_id:"e",purpose:"extract",role_id:"r",
      work_files:true,messages:[{role:"system",content:"整理公开回合"},{role:"user",content:"虚构来源"}]}:null};
    if(method==="job.files"){calls.push(p);return {documents:[p.action==="search"?{path,revision:2}:{path,revision:2,text,sources:[{ref,text}]}]};}
    if(method==="job.complete") saved=p.output;
  }};
  await runWorker(client,{role_id:"r",session_id:"worker"},sender,"manual");
  assert.deepEqual(calls.map(x=>[x.job_id,x.action]),[["e","search"],["e","read"]]);
  assert.match(prompts[2].at(-1).content,/松桥面馆的汤有点咸/);
  assert.equal(saved.document_changes[0].expected_revision,2);
});

test("obsolete output is discarded and the next revision is generated from fresh input", async () => {
  let issued=0;
  const used=[];
  const worker={async call(method,c,p) {
    if(method==="job.prepare") return {job:p.purpose==="profile" && issued<2
      ? {job_id:String(++issued),purpose:"profile",role_id:"r",messages:[]} : null};
    if(method==="job.complete") {
      used.push([p.job_id,p.output.generated]);
      if(p.job_id==="1") throw Object.assign(new Error("stale"),{code:"conflict"});
    }
  }};
  await runWorker(worker,{role_id:"r"},async job=>JSON.stringify({generated:job.job_id}),"manual");
  assert.deepEqual(used,[["1","1"],["2","2"]]);
});

test("manual commands share one run and show a safe stage-specific rejection", async () => {
  const commands=new Map(),attempts=[];
  const ctx={commands:{register:d=>commands.set(d.name,d)}, tools:{register(){}},
    systemPrompt:{section(){},context(){}},on(){},
    get:key=>key==="agentDefaultModel" ? {currentSelection:()=>({model:"default-m",provider:"test"})} : undefined,
    llm:{async *stream(r){attempts.push(r);yield {type:"text-delta",text:'{}'};
      yield {type:"finish",reason:{kind:"stop"}};}}};
  const client={async call(method,c,p) {if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    if(method==="job.prepare") return {job:p.purpose==="profile" ? {job_id:"p",purpose:"profile",
      role_id:c.role_id,messages:[{role:"user",content:"PRIVATE_FIXTURE"}]}:null};
    if(method==="job.complete") throw Object.assign(new Error("PRIVATE_ERROR"),{code:"invalid_input",diagnostic:"PRIVATE_DIAGNOSTIC"});
  }};
  attach(ctx,client,{topics:[]});
  const invoke=commandId=>commands.get("remember").handler({agent:{session:{id:"test",header:{audience_context:"private",local_judgment:"ok"}},model:{current:()=>undefined}},commandId});
  const [one,two]=await Promise.all([invoke("1"),invoke("2")]);
  assert.equal(one.kind,"error");
  assert.deepEqual(one,two);
  assert.match(one.text,/人设整理.*invalid_input/);
  assert.doesNotMatch(one.text,/PRIVATE/);
  assert.equal(attempts.length,2);
  assert.equal(attempts[0].model,"default-m");
  assert.match(attempts[1].messages.at(-1).content[0].text,/fields 和 evidence_refs/);
});

test("a secondary validation error still publishes a previously accepted manuscript", async () => {
  let accepted=false, published=false;
  const client={async call(method,c,p) {if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    if(method==="job.prepare") {
      const job={job_id:accepted?"secondary":"first",purpose:"profile",role_id:"r",messages:[]};
      return {job:p.purpose==="profile" ? job : null};
    }
    if(method==="maintenance.run") {published=accepted; return {published:1};}
    if(accepted) throw Object.assign(new Error("private"),{code:"invalid_input"});
    accepted=true;
  }};
  await assert.rejects(runWorker(client,{role_id:"r"},async()=>"{}","manual"),/人设整理.*校验与保存失败/);
  assert.equal(published,true);
});
