import test from "node:test";
import assert from "node:assert/strict";
import {fixture,modes} from "./w1-fixture.mjs";

for(const mode of modes) {
  test("restricted turns use only local ledger writes "+mode,async t=>{
    const f=fixture(mode);t.after(f.close);
    f.claim(1,"请保密，夜色样本。");
    await f.assemble();
    f.emit({type:"tool/result",data:{toolName:"web_fetch",callId:"x",text:"网页正文"}});
    f.end();await f.flush();
    assert.deepEqual(f.calls.map(r=>r.method),["ledger.privacy","ledger.ingest_turn","ledger.ingest_turn"]);
    assert.deepEqual(f.calls.slice(1).map(r=>r.p.speaker),["user","assistant"]);
    assert.doesNotMatch(JSON.stringify(f.calls),/网页正文/);
  });
  test("pending save precedes next turn and a failed marker isolates only its own turn "+mode,async t=>{
    const wait=Promise.withResolvers();
    const f=fixture(mode,{"ledger.ingest_turn":()=>wait.promise});t.after(f.close);
    f.claim(1,"受限普通文本。",{audience_context:null});await f.assemble();f.end();
    f.claim(2,"换个话题。");
    const ready=f.assemble();
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(f.calls.filter(r=>r.method==="ledger.privacy").length,1);
    wait.reject(new Error("write failed"));await ready;
    assert.ok(f.calls.some(r=>r.method==="turn.prepare"));
    assert.ok(!f.calls.some(r=>r.p.speaker==="assistant"));
    f.claim(3,"查询明天。");await f.assemble();
    assert.doesNotMatch(f.context(),/受限普通文本/);
  });
}
test("recall silence suppresses old injection but permits daily recording",async t=>{
  const f=fixture(true,{"ledger.prepare_cue":()=>({mode:"RECALL_SILENT"})});t.after(f.close);
  f.claim(1,"午饭吃好了。");await f.assemble();
  assert.equal(f.context(),"");
  await f.query();
  f.end();await f.flush();
  assert.ok(f.calls.some(r=>r.method==="turn.append"));
  assert.ok(!f.calls.some(r=>r.method==="memory.query"));
});
