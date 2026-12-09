import test from "node:test";
import assert from "node:assert/strict";
import {cleanProtocolStream} from "../../dist/host/protocol-text.js";
import {expressionContext} from "../../dist/host/expression.js";

async function see(chunks,whole=chunks.join("")){
  const call={type:"block-end",index:1,block:{type:"tool-call",name:"persona_query",arguments:'{"intent":"exact"}'}};
  const done={type:"finish",reason:{kind:"stop"},usage:{outputTokens:20}};
  const frames=[{type:"block-start",index:0,blockType:"text"},...chunks.map(text=>({type:"text-delta",index:0,text})),call,
    {type:"block-end",index:0,block:{type:"text",text:whole}},done];
  const output=await Array.fromAsync(cleanProtocolStream(frames));
  assert.ok(output.includes(call));assert.ok(output.includes(done));
  const text=output.filter(f=>f.type==="text-delta").map(f=>f.text).join("");
  assert.equal(output.find(f=>f.block?.type==="text").block.text,text);
  return text;
}
test("only host protocol material disappears at every chunk boundary and from the final frame",async()=>{
  const raw='嗯，İ。<persona_query>{"q":"</persona_query>","detail":"秘密"}</persona_query>（抬眼）<persona_action>{"x":2}</persona_action>好。';
  for(let i=0;i<=raw.length;i++)assert.equal(await see([raw.slice(0,i),raw.slice(i)]),"嗯，İ。（抬眼）好。");
  assert.equal(await see([],raw),"嗯，İ。（抬眼）好。");
  assert.equal(await see(["在default-","workspace。用 ",String.fromCharCode(96)+"persona_query"+String.fromCharCode(96)," 吧。"]),"在。用  吧。");
  assert.equal(await see(['甲<persona_action>{"x":"{字}"} 后续台词']),"甲 后续台词");
  for(const text of ["（我有点委屈。）","<person>不要动</person>","a_persona_query_suffix","default-workspaces","p","<persona_","普通 JSON：{\"操作\":\"闲聊\"}"]){
    assert.equal(await see([...text]),text);
  }
});
test("a new subject receives no stale clarification or write chatter, causes use local minutes",()=>{
  const at=new Date(2026,11,3,8,48,19,47).toISOString();
  const s={c:{session_id:"new"},text:"出个谜语",prepared:{question:"上次指哪件？",memory_write_status:"待整理",
    public_items:[{speaker:"user",source_project:"图书馆",text:"阿遥的饮品是燕麦奶。"}],emotion_causes:[{label:"安心",at,quote:"谢谢",session_id:"old"}]}};
  const ordinary=expressionContext(s,false);
  assert.doesNotMatch(ordinary,/上次指哪件|待整理|回执|谢谢|项目/);
  assert.match(ordinary,/【已核实记忆约束｜场景：图书馆】\n用户：阿遥/);
  const mood=expressionContext({...s,text:"你现在心情怎么样？"},false);
  assert.match(mood,/2026-12-03 08:48/);assert.doesNotMatch(mood,/T\d\d:|\.\d{3}/);
  assert.match(expressionContext({...s,memoryAction:{action:"correct",state:"pending",question:"指哪条？"}},false),/尚未生效.*指哪条/);
});
