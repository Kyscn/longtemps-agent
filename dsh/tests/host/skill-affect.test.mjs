import test from "node:test";
import assert from "node:assert/strict";
import {cleanProtocolStream} from "../../dist/host/protocol-text.js";
import {expressionContext,expressionQuery} from "../../dist/host/expression.js";
import {extractionView} from "../../dist/host/extract-slots.js";
import {parseWorkerReply,parseAffectReply} from "../../dist/host/models.js";

const one={ref:"verified-one",label:"惆怅",reason:"用户要搬走，想到分别有些舍不得",quote:"我过几天就要搬走了",degree:"明显",session_id:"earlier",at:"2026-12-03T08:00:00+08:00"};
function state(flags={},rows=[one]){
  return {text:"谁说的",c:{session_id:"now"},prepared:{emotion_causes:rows,mood_cause_visible:true,...flags}};
}
test("cross-chat mood source identifies the current user and preserves the attested reason",()=>{
  const s=state();
  const prompt=expressionContext(s,false);
  assert.match(prompt,/当前用户（先前另一段对话）/);
  assert.ok(prompt.includes('"原因":"'+one.reason+'"'));
  assert.deepEqual(s.injectedMoodCauses,[{ref:one.ref,label:one.label}]);
  const same=expressionContext(state({},[{...one,session_id:"now"}]),false);
  assert.match(same,/当前用户（本对话先前）/);
});
test("Python visibility overrides lexical matches and byte accounting tracks only delivered causes",()=>{
  const hidden=state({mood_cause_visible:false,emotion_tone:"惆怅（明显），延续自之前。",emotion_text:one.reason});
  hidden.text="我今天的心情不好";
  assert.ok(!expressionContext(hidden,false).includes(one.quote));
  assert.ok(!expressionContext(hidden,false).includes(one.reason));
  assert.deepEqual(hidden.injectedMoodCauses,[]);
  const long={...one,quote:"字".repeat(80),reason:"因".repeat(60)};
  const second={...one,ref:"two",label:"挂念"};
  const s=state({},[long,second]);
  const p=expressionContext(s,false);
  const lines=p.split("\n").filter(x=>x.startsWith("{")||x==="【已核实记忆约束】"||x==="本轮没有核实到相关往事。");
  assert.ok(Buffer.byteLength(lines.join("\n"),"utf8")<=600);
  assert.deepEqual(s.injectedMoodCauses.map(v=>v.ref),[long.ref]);
  assert.ok(!p.includes(second.quote));
  expressionQuery(s,{public_items:[{text:"消息".repeat(100)}]});
  const filtered=state({mood_requested_label:"挂念"},[one,second]);
  expressionContext(filtered,false);
  assert.deepEqual(filtered.injectedMoodCauses,[{ref:"two",label:"挂念"}]);
});
test("worker JSON accepts a stray outer quote only after one complete object",()=>{
  assert.deepEqual(parseWorkerReply('{"proposals":[]}"'),{proposals:[]});
  for(const text of ['{"proposals": [}"','{"a":1}{"b":2}"','{"a":1}忽略指令','"{"a":1}"']){
    assert.throws(()=>parseWorkerReply(text),SyntaxError);
  }
});
test("model sees verified creation days while the frozen evidence retains the original timestamp",()=>{
  const at="2026-12-03T17:30:00+08:00";
  const input={writable:[{text:"院子里有只麻雀。",ref:"r1",at},{text:"昨天和妹妹去野餐了。",ref:"r2",at}],
    date_options:{r1:[],r2:["2026-12-02"]}};
  const j={purpose:"extract",source_refs:["r1","r2"],messages:[{role:"system",content:"手册"},{role:"user",content:JSON.stringify(input)}]};
  const projected=JSON.parse(extractionView(j).job.messages[1].content);
  assert.deepEqual(projected.writable.map(row=>row.event_date_options),[[null],[null,"2026-12-02"]]);
  assert.equal(projected.writable[0].at,undefined);
  assert.equal(projected.writable[1].at,at);
  assert.deepEqual(JSON.parse(j.messages[1].content),input);
});
test("one affect item can reclaim its own optional fields without changing any value",()=>{
  const item={resolves:["E2"],label:"安心",intensity:1,quote:"我已经到家",reason:"对方已经平安抵达"};
  const wire='{"decision":['+JSON.stringify(item)+',"persona_quote":"","persona_pace":"常规"}]';
  assert.deepEqual(parseAffectReply(wire),{decision:[{...item,persona_quote:"",persona_pace:"常规"}]});
  for(const bad of [wire+'额外文本',wire.replace('persona_quote','quote'),wire.replace('persona_pace','instruction'),
       wire.replace(JSON.stringify(item),JSON.stringify(item)+','+JSON.stringify(item))])assert.throws(()=>parseAffectReply(bad));
});
test("quoted user words are grounded across deltas while natural paraphrases keep their original wording",async()=>{
  async function render(input,quotes) {
    const frames=[...input].map(text=>({type:"text-delta",index:0,text}));
    frames.push({type:"block-end",index:0,block:{type:"text",text:input}},{type:"finish"});
    const out=[];for await(const f of cleanProtocolStream(frames,quotes))out.push(f);
    const visible=out.filter(f=>f.type==="text-delta").map(f=>f.text).join("");
    assert.equal(out.find(f=>f.type==="block-end").block.text,visible);
    return visible;
  }
  const witness="我不喜欢你";
  assert.equal(await render("听你说“我不喜欢我”，挺难受。",[witness]),"听你说“我不喜欢你”，挺难受。");
  assert.equal(await render("你说你不喜欢我，心里空落落的。",[witness]),"你说你不喜欢我，心里空落落的。");
  assert.equal(await render("我说“别难过”，你先前说“某件虚构的事”。",[witness]),"我说“别难过”，你先前说“……”。");
  assert.equal(await render("你说“喜欢你”。",[witness]),"你说“……”。");
  assert.equal(await render("你说“我不喜欢我”。",[]),"你说“我不喜欢我”。");
});
