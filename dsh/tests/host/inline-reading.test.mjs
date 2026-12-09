import test from "node:test";
import {characterReply} from "../../dist/host/character-reply.js";
import {runEgg} from "../../dist/isolation/api.js";
import assert from "node:assert/strict";
import {expressionContext, attachmentReplyDirection, readingDirection} from "../../dist/host/expression.js";

test("a pasted passage gives a quotation boundary and leaves the character free to choose",async()=>{
  const unavailable={kind:"field_scope",scope:"shared_reading",status:"unverified",content:"眼下没有可核对的原文。"};
  const fabricated="「我为这个场景新写了一句对白。」";
  const reply=await characterReply(unavailable,"称呼亲切。","帮我选一句",async()=>fabricated);
  assert.ok(reply.includes(unavailable.content));
  assert.ok(!reply.includes(fabricated));
  const items=[{text:"〔长文本摘录：测试项目｜用户对话分享，非用户个人事实〕窗格上挂着水珠。"}];
  const state={c:{session_id:"reading"},prepared:{public_items:items}};
  const text=expressionContext(state,false);
  assert.ok(text.includes("窗格上挂着水珠。"));
  assert.ok(text.includes(readingDirection(items)));
  assert.match(readingDirection(items),/原文交代说话人/u);
  assert.ok(!text.includes(attachmentReplyDirection));
  assert.equal(readingDirection([{text:"普通发言"}]),"");
  assert.equal(readingDirection([{text:"〔附件来源：测试项目〕数据"}]),"");
});

test("mixed catalog pages retain both types when the generated inventory drops one",async()=>{
  const page="这页长期记忆目录里有以下条目。\n普通记忆（你的发言）：「我在河畔种了水仙。」\n长文本摘录：用户在对话中分享了长文本《芦边手记》，共四段。";
  const job={purpose:"egg_reply",job_id:"inventory",role_id:"fictional",egg_session_id:"reading",source_refs:["p","q"],catalog_inventory:true,
    messages:[{source:"published_subconscious",role:"user",role_id:"fictional",source_ref:"p",content:"温和地整理记忆。"},
      {source:"active_item",role:"user",role_id:"fictional",source_ref:"q",content:page},{source:"current_user",role:"user",content:"目录里有什么？"}]};
  let calls=0;
  assert.equal((await runEgg(job,()=>{calls++;return "你曾在河畔种了水仙。";})).public_answer,page);
  const both="你在河畔种了水仙，也分享过《芦边手记》。";
  assert.equal((await runEgg(job,()=>both)).public_answer,both);
  assert.equal(calls,1);
});
