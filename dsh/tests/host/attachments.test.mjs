import test from "node:test";
import assert from "node:assert/strict";
import {mkdtemp,writeFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {userAttachments,annotateAttachments} from "../../dist/host/attachments.js";

test("only admitted references from a real user message reach attachment capture",()=>{
  const ref={attachmentId:"sha256:"+"a".repeat(64),name:"test.wav",bytes:12};
  const u={id:"message",role:"user",source:{kind:"user"},content:[
    {type:"text",text:"F:/fake.wav"},{type:"file",attachment:{...ref,path:"F:/ignore"}},
    {type:"image",data:"unadmitted",mediaType:"image/png"}]};
  assert.deepEqual(userAttachments(u),[{type:"file",attachment:ref}]);
  assert.deepEqual(userAttachments({...u,source:{kind:"tool"}}),[]);
});

test("a still receives an isolated visual note; audio can only go to the ready local transcriber",async()=>{
  const temp=await mkdtemp(join(tmpdir(),"dsh-media-routes-"));
  try {
    const frames=[],notes=[],signals=[],reads=[];
    let offline=true;
    const stt={snapshot(){return {providers:offline?[]:[
      {id:"remote",location:"remote",preparation:{phase:"ready"}},
      {id:"local",location:"host-local",preparation:{phase:"ready"}}],selection:{providerId:"remote"}};},
      resolve({providerId,audio}){assert.equal(providerId,"local");assert.equal(audio.length,128);
        return {provider:{info:{location:"host-local"}},audio};},
      async transcribe(_,signal){signals.push(signal);return {text:"红雨衣挂在墙上。"};}};
    const ctx={get(k){return k==="attachments"?{saveImage:async v=>{
      assert.equal(v.mediaType,"image/png");return {attachmentId:"still",bytes:v.data.length};}}:stt;},
      llm:{resolveModelInfo:async()=>({inputModalities:["text","image"]}),stream:async function*(r){
        frames.push(r);
        yield {type:"text-delta",text:"灰蓝色背景前撑着一把红伞。"}; yield {type:"finish",reason:{kind:"stop"}};
      }}};
    const client={async call(method,c,p){
      if(method==="attachment.annotate"){notes.push(p);return {};}
      reads.push(p.format);
      const path=join(temp,p.format);
      await writeFile(path,Buffer.alloc(p.format==="pcm"?128:16));return {path};}};
    const state={c:{},ref:"session/message",attachments:[{kind:"图片",index:0},{kind:"音频",index:1}]};
    const selected=[{provider:"test",model:"synthetic"}], signal=new AbortController().signal;
    const send=()=>{throw Error("unsolicited textual model request");};
    await annotateAttachments(ctx,client,state,selected,send,()=>true,signal);
    assert.deepEqual(reads,["frame"]);
    assert.equal(frames.length,1);
    assert.deepEqual(frames[0].messages[0].content.map(b=>b.type),["text","image"]);
    assert.equal(notes[0].basis,"视觉模型识别");
    offline=false;
    state.attachments=state.attachments.slice(1);
    await annotateAttachments(ctx,client,state,selected,send,()=>true,signal);
    assert.equal(frames.length,1);assert.equal(notes[1].basis,"本地语音转写");
    assert.equal(signals.length,1);
  } finally {await rm(temp,{recursive:true,force:true});}
});
