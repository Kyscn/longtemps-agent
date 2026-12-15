import test from "node:test";
import assert from "node:assert/strict";
import {once} from "node:events";
import {spawnSync} from "node:child_process";
import {existsSync, mkdtempSync, mkdirSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {fileURLToPath} from "node:url";
import {apply, MemoryClient} from "../../dist/index.js";
import {attach} from "../../dist/host/plugin.js";

const projectRoot=fileURLToPath(new URL("../../../",import.meta.url));
function host() {
  const hooks=new Map(), tools=new Map();
  return {hooks,tools:{register:t=>tools.set(t.name,t)},registeredTools:tools,
    on:(k,cb)=>hooks.set(k,cb),systemPrompt:{section(){},context(){}},commands:{register(){}},
    logger:{warn(){}},llm:{async *stream(){throw Error("offline fixture");}}};
}
async function until(predicate,timeout=6000) {
  const end=performance.now()+timeout;
  while (!predicate()) {
    assert.ok(performance.now()<end,"test handshake timed out");
    await delay(10);
  }
}
const worker={audience_context:"private",local_judgment:"ok",role_id:"role-a",user_id:"local-user",session_id:"jobs",turn_id:"w",origin:"worker"};
const control={...worker,session_id:"chat",turn_id:"turn",origin:"main"};
const prepare={user_event_ref:"ref",user_text:"以前的文件夹放在哪里",recent_public:[]};
const query={user_event_ref:"ref",query:{intent:"open",entities:["文件夹"]}};

test("apply splits real Python children, serves input during prewarm and recovers each channel independently",async t=>{
  const data=mkdtempSync(join(tmpdir(),"dual-host-")), shim=join(data,"fixtures");
  mkdirSync(shim);
  // Block the real stdio server inside the model adapter, leaving its SQLite
  // store, dispatch, parent process and the entire foreground handler intact.
  writeFileSync(join(shim,"sitecustomize.py"),`import os,sys,time
from pathlib import Path
sys.path.insert(0,os.environ["PM_TEST_ROOT"])
from persona_memory.retrieval.local_embedding import LocalEmbedding,MODEL,DIM
folder=Path(os.environ["PM_TEST_DATA"])
def request(self,path,body=None,timeout=1):
    if path=="/api/tags":return {"models":[{"name":MODEL,"digest":"fixture"}]}
    if body["input"]==["预热"] and (folder/"hold").exists():
        (folder/"entered").touch()
        end=time.monotonic()+12
        while (folder/"hold").exists() and time.monotonic()<end:time.sleep(.01)
    return {"embeddings":[[1.]+[0.]*(DIM-1) for _ in body["input"]]}
LocalEmbedding.request=request
`,"utf8");
  const ctx=host(), routes=[], clients={};
  const original=MemoryClient.prototype.call;
  t.mock.method(MemoryClient.prototype,"call",function(method,c,p) {
    const channel=this.options.env.PERSONA_MEMORY_ONLINE_QUERY_ONLY==="1"?"fg":"bg";
    clients[channel]=this;
    routes.push({method,channel});
    return original.call(this,method,c,p);
  });
  const hold=join(data,"hold"), entered=join(data,"entered");
  writeFileSync(hold,"");
  let disposed=false;
  try {
    let ready=false;
    const applying=apply(ctx,{startupPermissions:{audience_context:"private",local_judgment:"ok"},projectRoot,dataDir:data,recoveryDelayMs:60_000,
      pythonEnv:{PYTHONPATH:shim,PM_TEST_ROOT:projectRoot,PM_TEST_DATA:data,DSH_HOME:join(data,"isolated-home")}}).then(()=>{ready=true;});
    await until(()=>existsSync(entered));
    assert.ok(ready,"apply still waits for the model");
    await applying;
    const {fg,bg}=clients;
    assert.notEqual(fg.child.pid,bg.child.pid);
    assert.deepEqual(fg.options.args,bg.options.args);
    assert.deepEqual([fg.options.timeoutMs,bg.options.timeoutMs],[30000,90000]);
    const first={fg:fg.child.pid,bg:bg.child.pid};
    const agent={session:{id:"ordinary",header:{audience_context:"private",local_judgment:"ok",}},model:{current:()=>undefined}};
    const message={role:"user",id:"m",source:{kind:"user"},content:[{type:"text",text:"以前的文件夹放在哪里"}]};
    ctx.hooks.get("agent/inbox/claimed")({agent,message,turn:1});
    const start=performance.now();
    await ctx.hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
    const prepared=performance.now();
    await ctx.registeredTools.get("persona_query").execute({intent:"open",entities:["文件夹"]},{agent});
    const finish=performance.now();
    assert.ok(finish-start<1500,"foreground queued behind prewarm");
    assert.ok(existsSync(hold) && !routes.some(x=>x.method==="embedding.backfill"));
    for (const method of ["role.manage","ledger.privacy","turn.prepare","ledger.prepare_cue"])
      assert.ok(routes.some(r=>r.method===method && r.channel==="fg"),method);
    assert.ok(!routes.some(r=>r.method==="memory.query"));
    for (const method of ["emotion.refresh","embedding.prewarm"])
      assert.ok(routes.some(r=>r.method===method && r.channel==="bg"),method);
    assert.ok(!routes.some(r=>r.channel==="fg" && r.method==="embedding.sync"));
    rmSync(hold);
    await until(()=>routes.some(r=>r.method==="embedding.backfill" && r.channel==="bg"));
    await until(()=>routes.some(r=>r.method==="embedding.sync" && r.channel==="fg"));
    await until(()=>routes.some(r=>r.method==="ledger.sync_index" && r.channel==="bg"));
    const warm=await fg.call("job.status",worker,{});
    assert.equal(warm.embedding.prewarmed,true);
    await bg.call("job.status",worker,{});

    const emit=event=>ctx.hooks.get("session/event")(agent.session,event);
    emit({type:"assistant/message",seq:1,data:{message:{role:"assistant",id:"a",content:[{type:"text",text:"收到。"}]}}});
    emit({type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
    await until(()=>routes.some(r=>r.method==="ledger.ingest_turn" && r.channel==="fg"));
    await until(()=>routes.filter(r=>r.method==="ledger.sync_index" && r.channel==="bg").length>=2);

    const oldBg=bg.child, stoppedBg=once(oldBg,"close");
    const pendingFg=fg.call("turn.prepare",control,prepare);
    oldBg.kill(); await pendingFg; await stoppedBg;
    await fg.call("memory.query",control,query);
    await bg.call("job.status",worker,{});
    assert.equal(fg.child.pid,first.fg);assert.notEqual(bg.child.pid,first.bg);
    const replacementBg=bg.child.pid,oldFg=fg.child,stoppedFg=once(oldFg,"close");
    const pendingBg=bg.call("job.status",worker,{});
    oldFg.kill();await pendingBg;await stoppedFg;
    await fg.call("health",{},{});assert.notEqual(fg.child.pid,first.fg);assert.equal(bg.child.pid,replacementBg);
    const second={fg:fg.child.pid,bg:bg.child.pid};
    const children=[fg.child,bg.child];
    await ctx.hooks.get("dispose")();disposed=true;
    assert.ok(children.every(p=>p.exitCode!==null || p.signalCode!==null));
    console.log("DUAL_HOST "+JSON.stringify({first,second,prepare_ms:prepared-start,query_ms:finish-prepared,
      returned_while_prewarm_blocked:true,fg_space_synced:warm.embedding.prewarmed,shared_db:fg.options.args.at(-3)===bg.options.args.at(-3),
      dispose_exited:children.map(p=>p.exitCode??p.signalCode)}));
  } finally {
    rmSync(hold,{force:true});
    if (!disposed) await ctx.hooks.get("dispose")?.();
    await Promise.all(Object.values(clients).map(c=>c.close()));
    rmSync(data,{recursive:true,force:true});
  }
});

test("a timed-out backend is replaced while its peer remains usable",async()=>{
  const dir=mkdtempSync(join(tmpdir(),"dual-timeout-"));
  const script=join(dir,"echo.mjs");
  writeFileSync(script,`import {createInterface} from "node:readline";
for await (const line of createInterface({input:process.stdin})){
 const r=JSON.parse(line);if(r.method!=="hold")console.log(JSON.stringify({...r,type:"response",ok:true,result:process.pid}));
}`);
  const options={command:process.execPath,args:[script]};
  const fg=new MemoryClient(options),bg=new MemoryClient({...options,timeoutMs:300});
  try {
    const a=await fg.call("health"),b=await bg.call("health");
    const slow=assert.rejects(bg.call("hold"),{code:"TIMEOUT"});
    assert.equal(await fg.call("health"),a);
    await slow;assert.notEqual(await bg.call("health"),b);assert.equal(await fg.call("health"),a);
  } finally {
    await Promise.all([fg.close(),bg.close()]);rmSync(dir,{recursive:true,force:true});
  }
});

test("legacy single-client attach closes the shared client once",async()=>{
  const ctx=host();let closes=0;
  attach(ctx,{call:async()=>({}),close(){closes++;}},{topics:[]});
  await ctx.hooks.get("dispose")();
  assert.equal(closes,1);
});

test("a headless host awaits both child exits with no other event-loop handles",()=>{
  const clientURL=new URL("../../dist/host/client.js",import.meta.url).href;
  const echo=`process.stdin.once("data",s=>{
    const q=JSON.parse(s);console.log(JSON.stringify({type:"response",contract:"1.0",request_id:q.request_id,ok:true,result:{}}));
    process.stdin.resume();
  });`;
  const program=`import {MemoryClient} from ${JSON.stringify(clientURL)};
    const options={command:process.execPath,args:["-e",${JSON.stringify(echo)}]};
    const children=[new MemoryClient(options),new MemoryClient(options)];
    await Promise.all(children.map(c=>c.call("health")));
    const handles=children.map(c=>c.child);
    await Promise.all(children.map(c=>c.close()));
    if(!handles.every(c=>c.exitCode===0)) throw Error("child still running");
    console.log("drained");`;
  const result=spawnSync(process.execPath,["--input-type=module","-e",program],{encoding:"utf8",timeout:10000,windowsHide:true});
  assert.equal(result.status,0,result.stderr);
  assert.equal(result.stdout.trim(),"drained");
});
