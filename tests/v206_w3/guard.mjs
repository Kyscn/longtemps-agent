import assert from "node:assert/strict";
import {fixture} from "../../dsh/tests/host/w1-fixture.mjs";
import {auditSources} from "../../dsh/dist/host/ordinary-reply.js";
import {yellowRedStream} from "../../dsh/dist/host/yellow-red-guard.js";
const proof={mode:"SURFACED_WITH_PROOF",proof_ids:["u7"],text:"[用户原文]我给猫买过竹篮。",evidence_status:"EVIDENCE_PRESENT"};
const sample={text:"你还记得我以前说过什么吗？",ledgerCue:proof,prepared:{public_items:[],profile_text:"设定".repeat(2200)}};
assert.ok(auditSources(sample).some(s=>s.id.includes("u7") && s.text.includes("竹篮")));
const answer="你以前说过给猫买过竹篮。";
async function* stream(){yield {type:"text-delta",text:answer};yield {type:"finish",reason:{kind:"stop"}};}
async function check(s){
  let text="";
  for await(const v of yellowRedStream(stream(),s,{count(){},config:{},request:{},local:true}))
    if(v.type==="text-delta")text+=v.text;
  return text;
}
assert.equal(await check(sample),answer);
assert.notEqual(await check({...sample,ledgerCue:{...proof,text:"[助手原文｜非用户陈述]我给猫买过竹篮。"}}),answer);
assert.notEqual(await check({...sample,ledgerCue:{...proof,proof_ids:[]}}),answer);
for(const trial of [proof,{...proof,text:"不可信的材料",proof_ids:[],evidence_status:"NO_CONFIRMED_RECORD"}]){
  const f=fixture(true,{
    "ledger.privacy":()=>({locked:false,recall_gate:{version:1,intent:"RECALL"}}),
    "turn.prepare":()=>({...sample.prepared,roleplay_active:true,hot_memory:{mood:{emotion_tone:"平和"},top_memories:[{text:"失效材料"}]}}),
    "ledger.prepare_cue":()=>trial
  });
  try{
    f.claim(1,sample.text);
    const prompt=await f.assemble();
    const material=prompt.sections.find(s=>s.name==="persona-memory:ledger").text+"\n"+f.context();
    assert.ok(Buffer.byteLength(material)<=600);
    assert.doesNotMatch(material,/不可信|失效|往事检索/);
    assert.match(material,trial.proof_ids.length?/竹篮/:/没有可以确认/);
    assert.match(material,/平和/);
    assert.ok(prompt.sections.findIndex(s=>s.name==="persona-memory:ledger")<prompt.sections.findIndex(s=>s.name==="persona-memory:character"));
  }finally{await f.close();}
}
