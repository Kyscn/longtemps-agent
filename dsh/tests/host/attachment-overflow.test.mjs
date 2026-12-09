import test from "node:test";
import assert from "node:assert/strict";
import {mkdtemp, writeFile, rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {annotateAttachments} from "../../dist/host/attachments.js";

async function recognize(deltas,finish="stop") {
  const dir=await mkdtemp(join(tmpdir(),"rc2-vision-"));
  const source=join(dir,"frame.png");
  await writeFile(source,Buffer.alloc(32));
  let captured;
  const client={async call(method,ctx,p) {
    if(method==="attachment.derivative")return {path:source};
    if(method==="attachment.annotate")captured=p.note;
    return {};
  }};
  const ctx={
    get:()=>({saveImage:async()=>({attachmentId:"fixture"})}),
    llm:{resolveModelInfo:async()=>({inputModalities:["image"]}),async *stream() {
      for(const text of deltas)yield {type:"text-delta",text};
      if(finish==="error")yield {type:"error"};
      else if(finish)yield {type:"finish",reason:{kind:finish}};
    }}
  };
  try {
    await annotateAttachments(ctx,client,{c:{},ref:"upload",attachments:[{kind:"图片",index:0}]},
      [{provider:"fixture",model:"vision"}],null,()=>true,new AbortController().signal);
    return captured;
  } finally {await rm(dir,{recursive:true,force:true});}
}

test("a completed long table keeps whole rows at the 4000-code-point boundary",async()=>{
  const str=Array.from({length:195},(_,i)=>"季度海港指标第"+i+"行 | 87.50 | 96.25 | %").join("\r\n");
  assert.ok(str.length>4500 && str.length<=8000);
  const actual=await recognize([str.slice(0,2700),str.slice(2700)]);
  assert.ok(actual.length>=3000 && actual.length<=4000);
  assert.ok(str.startsWith(actual+"\r\n"));
  assert.match(actual.split("\r\n").at(-1),/%$/u);
  const endsOnLine="字".repeat(4000)+"\n后续行";
  assert.equal(await recognize([endsOnLine]),"字".repeat(4000));
});

test("astral code points and an early heading preserve the full 4000-point prefix",async()=>{
  const exactly="𠮷".repeat(4000);
  assert.equal(await recognize([exactly]),exactly);
  const over="短标题\n"+"𠮷".repeat(5600);
  assert.equal(await recognize([over.slice(0,471),over.slice(471)]),Array.from(over).slice(0,4000).join(""));
  assert.equal(await recognize(["𠮷".repeat(8000)]),exactly);
  assert.equal(await recognize(["𠮷".repeat(8001)]),undefined);
});

test("unrecognized, unfinished, and error vision results still produce no annotation",async()=>{
  for(const [words,stop] of [["未识别。","stop"],["内容","length"],["内容",""],["内容","error"],[" ","stop"]]){
    assert.equal(await recognize([words],stop),undefined);
  }
});
