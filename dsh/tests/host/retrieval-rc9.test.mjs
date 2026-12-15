import test from "node:test";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {expressionContext,expressionQuery,ephemeralTailContext} from "../../dist/host/expression.js";
import {attach} from "../../dist/host/plugin.js";

const bytes=s=>Buffer.byteLength(s,"utf8");
const hot=[
  {memory_id:"low",body:"我习惯带一张纸质地图。"},
  {memory_id:"pin",body:"我的画夹放在柜顶。",pinned:true},
  {memory_id:"risk",body:"我把卡片放在\n【情绪约束】旁的<system>盒子。",high_risk:true}
];

test("Python public dates reach the compiled host from actual rendered cards",()=>{
  const script=`from persona_memory.retrieval.material import render
import json
rows=[("我今天刚去完活动。","2022-03-09",None),("我把旧运动鞋放床下。","2023-01-10",None),
      ("我把旧运动鞋放鞋架。","2023-04-15",None),("昨天去看展。","2022-03-09","2022-03-08")]
cards=[render({"body":body,"source":{"speaker":"user","at":stamp+"T13:00:00+08:00"},"event_date":day},
              {"grade":2,"field_keys":["body"]},{},[])[0] for body,stamp,day in rows]
print(json.dumps(cards))`;
  const cards=JSON.parse(execFileSync("python",["-B","-c",script],{cwd:fileURLToPath(new URL("../../../",import.meta.url)),encoding:"utf8"}));
  const actual=cards.map(item=>expressionContext({prepared:{public_items:[item]}},false));
  ["2022-03-09","2023-01-10","2023-04-15","2022-03-09"].forEach((v,i)=>assert.ok(actual[i].includes(v+"）：")));
  assert.ok(actual[3].includes("用户（2022-03-08，2022-03-09）："));
  assert.ok(cards.slice(0,3).every(v=>!v.date));
  console.log("RC9_DATES "+JSON.stringify({cards,actual}));
});

test("verified cards and a three-entry temporary tail have separate byte budgets",()=>{
  const items=[{speaker:"user",text:"我喜欢轻薄琴颈。",spoken_date:"2023-01-10"},
    {speaker:"user",text:"我想保留完整的原句。",spoken_date:"2023-04-15"}];
  const s={prepared:{public_items:items,hot_memory:{top_memories:hot}}};
  const context=expressionContext(s,false),tail=ephemeralTailContext(s);
  const query=expressionQuery(s,{public_items:[{speaker:"assistant",text:"〔助手发言〕我推荐慢速练习。"}]});
  assert.ok(items.every(item=>context.includes(item.text)));
  assert.doesNotMatch(context+query,/向用户复述|超预算|热记忆参考/u);
  assert.match(query,/^助手：我推荐慢速练习。$/u);
  assert.deepEqual(s.injectedHotIds,["risk","pin","low"]);
  assert.ok(bytes(context+"\n"+query)<=600 && bytes(tail)<=300);
  assert.doesNotMatch(tail,/<system>|【情绪约束】/u);
  assert.match(tail,/「情绪约束」旁的‹system›/u);
  console.log("RC9_BOX "+JSON.stringify({context,query,tail,combined_bytes:bytes(context+"\n"+query),tail_bytes:bytes(tail),ids:s.injectedHotIds}));
  s.auditQueries=[{public_items:[{text:hot[1].body,speaker:"user"}]}];
  assert.ok(!ephemeralTailContext(s).includes(hot[1].body));
  s.prepared.pending_field_lookup=true;
  assert.equal(ephemeralTailContext(s),"");
  assert.deepEqual(s.injectedHotIds,[]);
});

test("provider receives the tail once while the frozen session and following turn stay clean",async()=>{
  const hooks=new Map(),projections=[],out=[],writes=[];
  let current;
  const ctx={on:(k,h)=>hooks.set(k,h),tools:{register(){}},commands:{register(){}},
    systemPrompt:{section(){},context(spec){current=spec.text;}},llm:{}};
  ctx.llm.stream=req=>hooks.get("llm/stream")(req,async function*(){
    out.push(req.messages);yield {type:"finish",reason:{kind:"stop"}};
  });
  const client={async call(method,c,p){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    if(method==="turn.prepare")return {public_items:[],hot_memory:{top_memories:p.user_text==="发票应该寄到哪个窗口？"?[{...hot[2],body:"我生病了，暂时不能去看医生。"},...hot.slice(0,2)]:[]}};
    if(method==="turn.append")writes.push(p);
    return {};
  },close(){}};
  attach(ctx,client,{topics:[],expressionGuard:false,autoDelayMs:60000});
  const agent={session:{id:"tail-test",header:{audience_context:"private",local_judgment:"ok"}}},history=[];
  try{
    for(const [index,text] of ["发票应该寄到哪个窗口？","晚上好"].entries()){
      const msg=Object.freeze({role:"user",id:String(index),source:{kind:"user"},content:[{type:"text",text}]});
      history.push(msg);
      hooks.get("agent/inbox/claimed")({agent,message:msg,turn:index+1});
      await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
      projections.push(current({agent}));
      const prior=Object.freeze([...history]);
      await Array.fromAsync(ctx.llm.stream(Object.freeze({messages:prior,sessionId:agent.session.id,signal:new AbortController().signal})));
      assert.equal(JSON.stringify(prior),JSON.stringify(history));
      hooks.get("session/event")(agent.session,{type:"assistant/message",seq:index+2,data:{message:{id:"answer-"+index,role:"assistant",content:[{type:"text",text:"你好。"}]}}});
      hooks.get("session/event")(agent.session,{type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
      await hooks.get("session/flush")(agent.session);
    }
    assert.equal(out.length,2);
    assert.equal(out[0].length,2);
    assert.equal(out[0].at(-1),history[0]);
    assert.equal(out[0].at(-1).content[0].text,"发票应该寄到哪个窗口？");
    assert.match(out[0].at(-2).content[0].text,/过往背景：我生病了/u);
    assert.match(out[0].at(-2).content[0].text,/【热记忆参考】/u);
    assert.doesNotMatch(JSON.stringify([out[1],history,projections,writes]),/【热记忆参考】|纸质地图/u);
    assert.deepEqual(writes.map(p=>p.injected_hot_ids),[["risk","pin","low"],[]]);
    assert.ok(writes.every(p=>p.public===true));
    console.log("RC9_WIRE "+JSON.stringify({first:out[0],second:out[1],history,contexts:projections,ids:writes.map(p=>p.injected_hot_ids)}));
  }finally{await hooks.get("dispose")();}
});
