import test from "node:test";
import assert from "node:assert/strict";
import {fixture,modes} from "./w1-fixture.mjs";

const history=[{role:"user",content:"历史受限正文"},{role:"assistant",content:"历史受限回答"}];
const forbidden=()=>assert.fail("cloud path was used");
for (const mode of modes) {
  test("no local route blocks restricted input and the next request discards history "+mode,async t=>{
    const f=fixture(mode);t.after(f.close);
    f.claim(1,"请保密。");await f.assemble();
    assert.throws(()=>f.stream(history,forbidden),/本机模型/);
    f.claim(2,"换个话题。");await f.assemble();
    f.stream(history,forbidden);
    assert.equal(f.streams.length,1);
    assert.doesNotMatch(JSON.stringify(f.streams),/历史受限/);
    assert.match(JSON.stringify(f.streams),/换个话题/);
    if(mode===true)assert.match(JSON.stringify(f.streams),/账本证据/);
  });
  test("only local routing until trusted boundary, then rebuild current input "+mode,async t=>{
    const f=fixture(mode,{local:{provider:"local",model:"chat",baseURL:"http://127.0.0.1:9000"}});t.after(f.close);
    f.claim(1,"受限正文。",{local_judgment:"uncertain"});await f.assemble();
    f.stream(history,forbidden);
    assert.equal(f.streams[0].provider,"local");
    assert.equal(f.streams[0].headers,undefined);
    f.end();await f.flush();
    f.claim(2,"普通新输入。",{paragraph_boundary:true});await f.assemble();
    f.stream(history,forbidden);
    assert.equal(f.streams[1].provider,"openai");
    assert.match(JSON.stringify(f.streams[1].messages),/普通新输入/);
    assert.doesNotMatch(JSON.stringify(f.streams[1]),/受限/);
  });
}
test("host history after restart cannot override the ledger",async t=>{
  const f=fixture(false,{"ledger.privacy":()=>({locked:false,restricted_history:true})});t.after(f.close);
  f.claim(1,"新的普通问题。");await f.assemble();
  f.stream(history,forbidden);
  assert.doesNotMatch(JSON.stringify(f.streams),/受限/);
});
