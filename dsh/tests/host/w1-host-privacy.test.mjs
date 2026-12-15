import test from "node:test";
import assert from "node:assert/strict";
import {fixture,modes,open} from "./w1-fixture.mjs";
import {resolveAudience,resolveLocalJudgment} from "../../dist/host/plugin.js";

test("only missing trusted signals receive defaults",()=>{
  assert.equal(resolveAudience({},{}),"private");
  assert.equal(resolveLocalJudgment({},{local_judgment:undefined}),"ok");
  for(const invalid of ["Private"," private",null,"",true,1,{}]) {
    assert.equal(resolveAudience(open,{audience_context:invalid}),"bystander_present");
    assert.equal(resolveLocalJudgment(open,{local_judgment:invalid}),"error");
  }
  assert.equal(resolveLocalJudgment({local_judgment:"offline"},open),"offline");
});
for(const mode of modes) {
  test("tighten a prepared turn, invalidate both layers, never re-open "+mode,async t=>{
    const f=fixture(mode);t.after(f.close);
    f.claim(1,"今天晴。",{paragraph_boundary:true});
    await f.assemble();
    assert.match(f.context(),/旧版正文/);
    await f.step({audience_context:"bystander_present"});
    await f.step(open);
    assert.equal(f.context(),"");
    assert.doesNotMatch(await f.query(),/旧版正文|账本证据/);
    const checks=f.calls.filter(r=>r.method==="ledger.privacy");
    assert.equal(checks.length,2);
    assert.equal(checks.at(-1).c.audience_context,"bystander_present");
    assert.equal(checks.at(-1).c.paragraph_boundary,true);
    assert.equal(f.calls.filter(r=>r.method==="turn.prepare").length,1);
    f.end();await f.flush();
    assert.ok(!f.calls.some(x=>x.method==="turn.append"));
  });
  test("claimed invalidates immediately and judgment cannot be upgraded "+mode,async t=>{
    const f=fixture(mode);t.after(f.close);
    f.claim(1,"早安。");await f.assemble();
    f.claim(2,"午安。",{local_judgment:"offline"});
    assert.equal(f.context(),"");
    await f.assemble();await f.step(open);
    assert.equal(f.context(),"");
    assert.throws(()=>f.claim(3,"问候",{paragraph_boundary:"true"}),/标记/);
  });
}
test("tool cannot downgrade on v2 errors or incomplete evidence",async t=>{
  let answer;
  const f=fixture(true,{"ledger.prepare_cue":(_,p)=>{
    if(!p.force_recall)return {mode:"SURFACED_WITH_PROOF",text:"authorized",proof_ids:["a"]};
    if(answer instanceof Error)throw answer;
    return answer;
  }});t.after(f.close);
  f.claim(1,"我问过什么？");await f.assemble();
  for(answer of [new Error("timeout"),null,{}, {mode:"COMPLY_SILENT"},{mode:"RECALL_SILENT"},
      {mode:"SURFACED_WITH_PROOF",text:"hidden",proof_ids:["a"],evidence_status:"NO_CONFIRMED_RECORD"}])
    assert.doesNotMatch(await f.query(),/hidden/);
  assert.ok(!f.calls.some(r=>r.method==="memory.query"));
});

import {MemoryClient} from "../../dist/host/client.js";
import {mkdtemp,rm} from "node:fs/promises";
import {fileURLToPath} from "node:url";
import {join} from "node:path";
import {DatabaseSync} from "node:sqlite";

test("same message tightening reaches the real service, no legacy body or extraction queue",async t=>{
  const root=fileURLToPath(new URL("../../../",import.meta.url));
  const dir=await mkdtemp(join(root,".runtime-w1-host-"));
  const db=join(dir,"test.sqlite");
  const service=new MemoryClient({cwd:root,args:["-B","-m","persona_memory","serve","--db",db,
    "--workspace",join(dir,"roles")],env:{PYTHONDONTWRITEBYTECODE:"1",PERSONA_MEMORY_RETRIEVAL_ARM:"lexical"}});
  const f=fixture(false,{service});
  t.after(async()=>{await f.close();await service.close();await rm(dir,{recursive:true,force:true});});
  f.claim(1,"测试蓝斑护照套。");
  await f.assemble();
  const prepared=f.calls.find(r=>r.method==="turn.prepare");
  assert.ok(prepared);
  await f.step({audience_context:"bystander_present"});
  assert.equal(f.context(),"");
  await assert.rejects(service.call("turn.prepare",prepared.c,prepared.p),{code:"denied"});
  await assert.rejects(service.call("memory.query",prepared.c,{user_event_ref:prepared.p.user_event_ref,query:{}}),
    {code:"denied"});
  f.end();
  await f.flush();
  const con=new DatabaseSync(db,{readOnly:true});
  try {
    assert.equal(con.prepare("SELECT count(*) AS n FROM versions WHERE collection IN ('turns','evidence','extraction_queue')").get().n,0);
    assert.equal(con.prepare("SELECT count(*) AS n FROM v2_raw_spans").get().n,2);
    const logs=con.prepare("SELECT scope_rule FROM v2_sovereignty_log").all();
    assert.equal(logs.filter(row=>JSON.parse(row.scope_rule).op==="turn_privacy").length,2);
    assert.doesNotMatch(JSON.stringify(logs),/护照套/);
  } finally {con.close();}
});
