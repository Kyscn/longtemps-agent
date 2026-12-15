import assert from "node:assert/strict";
import {readFileSync,mkdtempSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {resolve,join} from "node:path";
import {pathToFileURL} from "node:url";
import test from "node:test";
import net from "node:net";
net.Socket.prototype.connect=globalThis.fetch=()=>{throw Error("offline host")};
const packaged=!!process.env.F7_PACKAGE;
const root=process.env.F7_PACKAGE??process.cwd();
const entry=packaged?"dist/index.js":"dsh/src/index.ts";
const {MemoryClient,apply}=await import(pathToFileURL(resolve(root,entry)));
const open={audience_context:"private",local_judgment:"ok"};

test("isolated Python stdio, actual plugin, both channels drain before shutdown",async t=>{
  const dir=mkdtempSync(join(tmpdir(),"native-"));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const hooks={},children=new Set(),calls=[],clients=new Set();
  const metricsFile=join(dir,"metrics.jsonl");
  const raw=MemoryClient.prototype.call;
  t.mock.method(MemoryClient.prototype,"call",async function(method,c,p){
    clients.add(this);
    const request=raw.call(this,method,c,p);
    if(this.child)children.add(this.child);
    const response=await request;
    calls.push({method,turn:c?.turn_id,session:c?.session_id,status:response?.retrieval_status,ready:response?.ready});
    return response;
  });
  const ctx={on:(k,f)=>hooks[k]=f,commands:{register(){}},tools:{register(){}},
    systemPrompt:{section(){},context(){}},llm:{stream(){throw Error("no model transport")}},
    inject:(_,fn)=>fn({effect:f=>f(),connection:{fetch:{register(){}}}})};
  const real=process.env.F7_REAL==="1";
  try {
    await apply(ctx,{projectRoot:root,dataDir:dir,python:process.env.F7_PYTHON,metricsFile,
      startupPermissions:real?open:{...open,local_judgment:"uncertain"},recoveryDelayMs:86400000});
    await hooks["session/flush"]({id:"probe"});
    const startup=calls.filter(c=>c.session==="startup");
    assert.deepEqual(startup.map(c=>c.method),real?["embedding.prewarm","embedding.sync","embedding.backfill","ledger.sync_index"]:[]);
    for(const client of clients)assert.equal((await client.call("health")).ready,true);
    if(real){
      const rows=readFileSync(metricsFile,"utf8").trim().split("\n").map(s=>JSON.parse(s)).filter(r=>r.startup_run_id);
      assert.equal(rows.length,4);
      assert.equal(new Set(rows.map(r=>r.startup_run_id)).size,1);
      assert.ok(rows.every(r=>r.outcome==="COMPLETED"));
      assert.ok(startup[0].ready && startup[1].ready);
      assert.equal(children.size,2);
    }
    assert.ok(children.size>0);
  } finally {
    await hooks.dispose?.();
    assert.ok([...children].every(c=>c.exitCode!==null || c.signalCode!==null));
    if(packaged)for(const c of children){
      assert.equal(c.exitCode,0);
      assert.equal(c.signalCode,null);
    }
  }
  console.log("host",JSON.stringify({packaged,real,calls,closed:children.size,exits:[...children].map(c=>c.exitCode)}));
});
