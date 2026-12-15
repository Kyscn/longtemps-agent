import test from "node:test";
import assert from "node:assert/strict";
import {attach} from "../../dist/host/plugin.js";
import {expressionContext,expressionQuery} from "../../dist/host/expression.js";
import {MemoryClient} from "../../dist/host/client.js";
import {mkdtemp,rm} from "node:fs/promises";
import {once} from "node:events";
import {execFileSync} from "node:child_process";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {fileURLToPath} from "node:url";

test("the free context and query display only real public candidates from a mixed SQLite store",()=>{
  const scenario=`
import json,sys
sys.path.insert(0,"tests/integration")
from test_candidate_visibility import CandidateVisibilityTests
from persona_memory.app.common import change
from persona_memory.app.demo import context,creation
t=CandidateVisibilityTests()
t.setUp()
try:
    source=t.learn("在榉溪饭店选了清汤面。","榉溪饭店","主食","清汤面","seed")
    rows=[change("memories",key,{**source,"memory_id":key,"body":"榉溪饭店"+text,**extra}) for key,text,extra in
          [("hidden","静音哨兵",{}),("closed","存封哨兵",{"storage":"archived"})]]
    rows.append(change("feedback","muted",{"user_id":t.ctx["user_id"],"mute":True,"target":"hidden"}))
    t.edit(rows)
    other={**context("other-role-seed"),"role_id":"role-b"}
    other_text="在榉溪饭店点了跨角色哨兵餐。"
    ref="other-role-seed/1"
    t.story.append(other,ref,other_text,"好。")
    t.story.worker={**t.story.worker,"role_id":"role-b"}
    t.story.extract("other-role-seed",[creation(ref,other_text,"fact",other_text,[("榉溪饭店","主食","跨角色哨兵餐")],
                                                entities=["榉溪饭店"],topics=["饮食"])])
    assert any(m["body"]==other_text for m in t.service.store.records(other,"memories").values())
    c=context("new-dialogue");p=t.story.prepare(c,"new-dialogue/u","上次在榉溪饭店点了什么？")
    q=t.story.rpc("memory.query",c,{"user_event_ref":"new-dialogue/u","query":{"entities":["榉溪饭店"],"topics":["饮食"]}})
    print(json.dumps([p,q],ensure_ascii=True))
finally:t.doCleanups()`;
  const cwd=fileURLToPath(new URL("../../../",import.meta.url));
  const [prepared,result]=JSON.parse(execFileSync(process.env.PERSONA_MEMORY_PYTHON||"python",["-B","-c",scenario],
    {cwd,encoding:"utf8",env:{...process.env,PERSONA_MEMORY_RETRIEVAL_ARM:"lexical"}}));
  const state={c:{session_id:"new-dialogue"},prepared};
  const shown=expressionContext(state,false)+"\n"+expressionQuery(state,result);
  assert.match(shown,/清汤面/);
  assert.doesNotMatch(shown,/静音哨兵|存封哨兵|跨角色哨兵/);
});

test("a freely published reply is tracked by the real SQLite service only for its own role",async()=>{
  const root=await mkdtemp(join(tmpdir(),"expression-basis-"));
  const service=new MemoryClient({command:process.env.PERSONA_MEMORY_PYTHON||"python",cwd:fileURLToPath(new URL("../../../",import.meta.url)),
    args:["-B","-m","persona_memory","serve","--db",join(root,"db.sqlite3"),"--workspace",join(root,"roles")]});
  const hooks=new Map();
  const ctx={on:(n,h)=>hooks.set(n,h),systemPrompt:{section(){},context(){}},commands:{register(){}},tools:{register(){}}};
  const agent={session:{id:"expression-basis",header:{audience_context:"private",local_judgment:"ok"}}};
  const message={id:"m",role:"user",source:{kind:"user"},content:[{type:"text",text:"你好"}]};
  try{
    attach(ctx,{call:(n,c,p)=>n==="job.prepare"?Promise.resolve({job:null}):service.call(n,c,p),close(){}},{topics:[],expressionGuard:false});
    hooks.get("agent/inbox/claimed")({agent,message,turn:1});
    await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
    hooks.get("session/event")(agent.session,{type:"assistant/message",seq:2,data:{message:{id:"answer",role:"assistant",content:[{type:"text",text:"你好呀。"}]}}});
    hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
    await hooks.get("session/flush")(agent.session);
    const query={session:agent.session.id,message:"answer"};
    const c={audience_context:"private",local_judgment:"ok",role_id:"role-a",session_id:"check",turn_id:"check/1",origin:"worker"};
    assert.equal((await service.call("reply.basis",c,query)).tracked,true);
    assert.equal((await service.call("reply.basis",{...c,role_id:"role-b"},query)).tracked,false);
  }finally{
    const closed=service.child?once(service.child,"close"):null;service.close();if(closed)await closed;
    await rm(root,{recursive:true,force:true});
  }
});

test("unguarded main stream keeps the exact provider frames, tools and appended reply",async()=>{
  const hooks=new Map(),tools=[],calls=[],allowed=[];
  let current;
  const ctx={on:(k,f)=>hooks.set(k,f),systemPrompt:{section(){},context(x){current=x.text;}},
    tools:{register(t){tools.push(t);}},commands:{register(){}},llm:{stream(){throw Error("unexpected second model call");}}};
  const a={ready:true,roleplay_active:true,profile_text:"珊珊 · 馆员",public_items:[],verified_answer:{kind:"identifier",subject:"展览",field:"编号",value:"0042"}};
  const client={async call(k,c,p){if(k==="ledger.privacy")return {locked:false,restricted_history:false};calls.push([k,p]); if(k==="turn.prepare")return a;
    if(k==="memory.query")return {public_items:[{text:"合法资料",speaker:"user",source_project:"default-workspace"}],raw:"PRIVATE"};
    return {state:"ready"};},close(){}};
  attach(ctx,client,{topics:["饮食"],autoDelayMs:100000});
  const agent={session:{id:"same",header:{audience_context:"private",local_judgment:"ok"}},ctx:{tools:{restrict(v){allowed.push(v);return ()=>{};}}}};
  hooks.get("agent/created")({agent});
  assert.deepEqual(allowed,[{allow:["persona_query","persona_action"]}]);
  const message={id:"1",role:"user",source:{kind:"user"},content:[{type:"text",text:"编号是什么？"}]};
  const signal=new AbortController().signal;
  hooks.get("agent/inbox/claimed")({agent,message,turn:1});
  const assembly=await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
  assert.match(assembly.sections.at(-1).text,/珊珊/);assert.match(current({agent}),/0042/);
  await hooks.get("agent/pre-step")({agent,messages:[message],turn:1,signal},async()=>({kind:"enter"}));
  const raw=[{type:"text-delta",text:"这就是原稿，"},{type:"text-delta",text:"我住在火星。"}];
  assert.deepEqual(await Array.fromAsync(hooks.get("llm/stream")({sessionId:"same",signal},()=>raw)),raw);
  const query=tools.find(t=>t.name==="persona_query");
  assert.deepEqual(query.parameters.properties.intent.enum,["open","exact","period","standing_rule"]);
  assert.deepEqual(query.parameters.properties.topics.items.enum,["饮食"]);
  assert.match(query.description,/闲聊.*无需调用/);
  assert.match(await query.execute({intent:"made_up",topics:["饮食","未发布"]},{agent}),/合法资料/);
  const dispatched=calls.find(([k])=>k==="memory.query")[1].query;
  assert.deepEqual(dispatched.topics,["饮食"]); assert.equal(dispatched.intent,undefined);
  hooks.get("session/event")(agent.session,{type:"assistant/message",seq:3,data:{message:{id:"r",role:"assistant",content:[{type:"text",text:"这就是原稿，我住在火星。"}]}}});
  hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
  await hooks.get("session/flush")(agent.session);
  assert.equal(calls.find(([k])=>k==="turn.append")[1].assistant_text,"这就是原稿，我住在火星。");
});

test("public constraints budget includes speaker, project, provenance and later tool materials",()=>{
  const s={c:{session_id:"s"},text:"你现在是什么心情？",prepared:{emotion_text:"平静",emotion_causes:[{label:"安心",quote:"谢谢",at:"14:09",session_id:"s",private:"SECRET"}],
    public_items:[{text:"原句",speaker:"assistant",source_project:"default-workspace",private:"SECRET"}],
    verified_answer:{kind:"speech",status:"found",records:[{project:"纸鸢",date:"2026-12-02",time:"14:09",user_sentence:"我的猫叫咕噜"}]},
    private:"SECRET",archive:{text:"SECRET",ref:"SECRET"}}};
  const content=expressionContext(s,false);
  assert.match(content,/纸鸢/);assert.match(content,/我的猫叫咕噜/);assert.match(content,/14:09/);assert.match(content,/助手/);
  assert.match(content,/谢谢/);assert.doesNotMatch(content,/SECRET|default-workspace|【原话】/);
  const materials=content.slice(content.indexOf("【已核实记忆约束】"),content.length).trim();
  const cause=content.split("\n").find(l=>l.startsWith('{"情绪"'));
  const extra=expressionQuery(s,{public_items:Array.from({length:20},(_,i)=>({text:"这是真实资料"+i,speaker:"user"}))});
  assert.ok(Buffer.byteLength([materials,cause,extra].join("\n"))<=600);
  for(let i=0;i<3;i++)assert.match(expressionQuery(s,{public_items:[{text:"过长资料".repeat(150)}]}),/预算/);
  const ambiguous=expressionContext({c:s.c,prepared:{verified_answer:{kind:"venue",status:"ambiguous",candidates:["纸鸢","夜航"]}}},false);
  assert.match(ambiguous,/需要分辨/);assert.match(ambiguous,/夜航/);assert.doesNotMatch(ambiguous,/回执|后台/);
  const none=expressionContext({c:s.c,prepared:{public_items:[],archive:{text:"SECRET"}}},false);
  assert.match(none,/没有核实到/);assert.doesNotMatch(none,/SECRET/);
});
