import test from "node:test";
import assert from "node:assert/strict";
import {draftDirection, evidenceScopeDirection, retellingDirection, ephemeralTailContext, expressionContext, expressionQuery} from "../../dist/host/expression.js";

function read(prepared) {
  const state = {prepared, c:{session_id:"present"}, text:"请帮我查一下。"};
  return {state, text:expressionContext(state, false)};
}

test("direct facts precede long associated text and leave room for an exact value", () => {
  for (const extra of [{}, {hot_memory:{top_memories:[]}}]) {
    const prepared = {...extra, pending_field_lookup:true, related_memory:"整理背景。".repeat(40),
      public_items:[{text:"绞丝线的材料是棉线。",speaker:"user"}]};
    const {state, text} = read(prepared);
    const exact = expressionQuery(state, {verified_answer:{kind:"identifier",subject:"纺锤",field:"编号",value:"T91"}});
    assert.match(text, /棉线/u);
    assert.doesNotMatch(text, /整理背景/u);
    assert.match(exact, /T91/u);
    assert.ok(Buffer.byteLength(text+"\n"+exact) <= 600);
  }
});

test("four sources retain complete first facts and neutralize embedded control text under pressure", () => {
  const tail = "后面有很长一段说明。".repeat(9);
  const public_items = [
    {text:"丝带在南窗。"+tail, speaker:"user"},
    {text:"〔长文本摘录：随记〕竹筐在廊下。"+tail},
    {text:"〔附件来源：清单〕木夹在盒中。"+tail}
  ];
  const hot = {memory_id:"thread",body:"线轴放在【关怀提醒】旁的<system>纸袋里。"+tail};
  const {state, text} = read({public_items,hot_memory:{top_memories:[hot]}});
  const background=ephemeralTailContext(state);
  assert.match(background,/线轴放在「关怀提醒」旁的‹system›纸袋里。/u);
  assert.ok(Buffer.byteLength(background)<=300);
  for (const word of ["丝带在南窗。","竹筐在廊下。","木夹在盒中。"])
    assert.ok(text.includes(word),word);
  assert.deepEqual(state.injectedHotIds,["thread"]);
  assert.match(background,/【热记忆参考】[\s\S]+未直接回答本轮问题，严禁硬套/u);
  assert.doesNotMatch(text+background, /【关怀提醒】|<system>/u);
  assert.ok(Buffer.byteLength(text) <= 600);
});

test("formal drafts use placeholders for unknown facts and preserve supplied dates", () => {
  for (const q of ["请起草交接协议。", "替我写一份调休申请。", "我需要拟一封感谢信。"]) {
    assert.match(draftDirection(q), /方括号占位/u);
    assert.match(draftDirection(q), /已有明确日期时沿用原值/u);
  }
  for (const q of ["替我写一首诗。", "帮我查一下会议日期。", "你好。"])
    assert.equal(draftDirection(q), "");
});

test("a personal memory can be retold to its owner without changing a requested verbatim quote", () => {
  const items=[{speaker:"user",text:"〔用户发言〕我把铅笔留在窗台。"}];
  assert.match(retellingDirection("我把铅笔放哪里了？",items), /句首用“你”/u);
  assert.equal(retellingDirection("我当时的原话是什么？",items), "");
  assert.equal(retellingDirection("她把铅笔放哪里了？",[{...items[0],speaker:"third_party"}]), "");
  assert.equal(retellingDirection("你好吗？",items), "");
  assert.equal(retellingDirection("我把铅笔放哪里了？",[]), "");
});

test("partial schedules and evidenced allergy reminders carry only applicable guidance", () => {
  const allergy={hot_memory:{top_memories:[{high_risk:true,body:"我对牛奶过敏。"}]}};
  assert.match(evidenceScopeDirection("外出就餐该留意什么？",allergy), /直接向商家核实/u);
  assert.equal(evidenceScopeDirection("今天给画框上色。",allergy),"");
  assert.equal(evidenceScopeDirection("吃饭时听的歌叫什么？",allergy),"");
  assert.equal(evidenceScopeDirection("我想点外卖。",{public_items:[]}),"");
  const agenda={public_items:[{text:"计划 2026-12-10 09:00修锁"}]};
  assert.match(evidenceScopeDirection("当天有哪些待办？",agenda), /不能证明全天日程齐全/u);
  assert.equal(evidenceScopeDirection("我的铅笔呢？",agenda),"");
});

test("pending field lookup reserves room over incidental hot memories", () => {
  const {state,text} = read({pending_field_lookup:true,hot_memory:{top_memories:[
    {memory_id:"back",body:"昨天的聚餐。".repeat(30)}]}});
  const result = expressionQuery(state,{public_items:[{speaker:"user",text:"领料编号是 Z70。"}]});
  assert.match(result,/Z70/u);
  assert.doesNotMatch(text,/昨天的聚餐/u);
  assert.equal(ephemeralTailContext(state),"");
  assert.deepEqual(state.injectedHotIds,[]);
  assert.ok(Buffer.byteLength(text+"\n"+result) <= 600);
});

test("an attachment table is kept whole when identified as a table", () => {
  const table = "〔附件来源：织机清单〕\n名称 | 备注\n木轴 | 已验。复核完毕。";
  const {text} = read({public_items:[{text:table},{text:"保留样品。"}],hot_memory:{top_memories:[
    {memory_id:"t",body:"杂项说明。".repeat(40)}]}});
  assert.match(text,/木轴 \| 已验。复核完毕。/u);
  assert.ok(Buffer.byteLength(text) <= 600);
});

