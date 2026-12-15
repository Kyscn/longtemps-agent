import test from "node:test";
import assert from "node:assert/strict";
import {cloud,host,local} from "./egg-routing-fixture.mjs";

test("online egg uses the current conversation model; localOnly requires local chat",async()=>{
  const catalog=[{provider:"ollama",id:"embed-only"},{provider:"ollama",id:local.model}];
  for(const [offline,models,expected] of [[false,[],cloud],[true,[],null],[true,catalog,local]]){
    const h=host({},models,cloud,offline);
    try{
      const opened=await h.enter();
      const spoken=await h.speak();
      if(expected){
        assert.equal(opened.kind,"success");assert.equal(spoken.kind,"success");
        assert.deepEqual(h.wire,[{...expected,purpose:"egg_reply"}]);
      }else{
        assert.equal(opened.kind,"error");assert.match(spoken.text,/LOCAL_MODEL_REQUIRED/);
        assert.deepEqual(h.wire,[]);
      }
    }finally{await h.close();}
  }
});
test("native egg raw envelopes propagate privacy to the isolated provider request",async()=>{
  for(const [words,envelope,models,expected] of [
    ["早安","早安",[],cloud],["早安","请检查 .env",[local],local],["请查看 .credentials.yaml","早安",[],null]]){
    const h=host({},models.map(m=>({provider:m.provider,id:m.model})),cloud,false);
    try{
      await h.enter();
      const replying=h.nativeReply(words,envelope);
      if(expected){await replying;assert.deepEqual(h.wire,[{...expected,purpose:"egg_reply"}]);}
      else{await assert.rejects(replying,/LOCAL_MODEL_REQUIRED/);assert.deepEqual(h.wire,[]);}
    }finally{await h.close();}
  }
});
test("sensitive egg input across modes reaches only the local mock transport",async()=>{
  for(const text of ["请解释 .env","请检查 .credentials.yaml","api_key="+["synthetic","fixture"].join("-")]){
    for(const found of [false,true]){
      const h=host({},found?[{provider:"ollama",id:local.model}]:[],cloud,false);
      try{
        await h.enter();
        const spoken=await h.speak(text);
        if(text.startsWith("api_key=")){
          assert.match(spoken.text,/凭证/);
          assert.deepEqual(h.wire,[]);
        } else if(found)assert.deepEqual(h.wire,[{...local,purpose:"egg_reply"}]);
        else {assert.match(spoken.text,/LOCAL_MODEL_REQUIRED/);assert.deepEqual(h.wire,[]);}
      }finally{await h.close();}
    }
  }
});
