import test from "node:test";
import assert from "node:assert/strict";
import {runEgg} from "../../dist/isolation/api.js";
import {host,job,cloud,local,voice} from "./egg-routing-fixture.mjs";

test("egg opens and speaks on a configured, current or discoverable local chat model",async()=>{
  const catalog=[{provider:"ollama",id:"embed-fixture",name:"embedding"},
    {provider:"ollama",id:"remote:cloud",name:"remote"},
    {provider:"ollama",id:"vision",name:"vision",inputModalities:["image"]},
    {provider:"ollama",id:local.model,name:"chat",inputModalities:["text"]}];
  for(const [config,models,current,expected,discovered] of [
    [{localWorkerModel:local,localModel:{...local,model:"other"}},[],cloud,local,false],
    [{localModel:local},[],cloud,local,false],[{workerModel:local},[],cloud,local,false],
    [{},[],local,local,false],[{},catalog,cloud,local,true]]){
    const h=host(config,models,current);
    try{
      assert.equal((await h.enter()).kind,"success");
      assert.deepEqual(h.selection(),expected);
      assert.deepEqual(await h.speak(),{kind:"success",text:voice});
      assert.deepEqual(h.wire,[{...expected,purpose:"egg_reply"}]);
      assert.deepEqual(h.listed,discovered?["ollama"]:[]);
    }finally{await h.close();}
  }
});
test("no local conversation model gives actionable LOCAL_MODEL_REQUIRED and zero provider calls",async()=>{
  const h=host({localModel:cloud},[{provider:"ollama",id:"embedding-only",name:"embedding"}]);
  try{
    for(const result of [await h.enter(),await h.speak()]){
      assert.equal(result.kind,"error");assert.match(result.text,/LOCAL_MODEL_REQUIRED/);assert.match(result.text,/本地.+localModel/);
    }
    assert.deepEqual(h.wire,[]);
  }finally{await h.close();}
});
test("isolated failures expose only allowed error codes",async()=>{
  for(const code of ["LOCAL_MODEL_REQUIRED","NO_SELECTION","DISCONNECTED","TIMEOUT","TRANSPORT","SERVER","ABORTED","EMPTY_RESPONSE",
    "TRUNCATED","NO_ADAPTER","UNKNOWN_MODEL","MODEL_UNSUPPORTED","CONTEXT_WINDOW_EXCEEDED","secret-fixture"]){
    await assert.rejects(runEgg(job(),()=>{throw Object.assign(Error("private upstream detail"),{code});}),error=>{
      assert.equal(error.code,code==="secret-fixture"?undefined:code);
      assert.equal(error.message,"独立请求暂时无法完成。");assert.equal(error.cause,undefined);
      return true;
    });
  }
});
