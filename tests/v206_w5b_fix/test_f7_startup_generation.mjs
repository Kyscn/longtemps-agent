import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {syncBuiltinESMExports} from "node:module";
import {join} from "node:path";
import {tmpdir} from "node:os";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import {once} from "node:events";
import {startupCoordinator} from "../../dsh/src/index.ts";
import {RuntimeAuthority} from "../../dsh/src/host/runtime-authority.ts";
import {attach} from "../../dsh/src/host/plugin.ts";

const open={audience_context:"private",local_judgment:"ok"};
const steps=["embedding.prewarm","embedding.sync","embedding.backfill","ledger.sync_index"];
const zero={stale_submission:0,revoked_commit:0,revoked_delivery:0,unattributed:0,
  unexpected_denied:0,after_close:0,children:0,duplicates:0};
const checkZero=()=>assert.ok(Object.values(zero).every(n=>!n),JSON.stringify(zero));
const switches=["enabled","privacyMode","autoConsolidate","localOnlyMode","allowHostTools","role","dispose"];
function setup(dir,opts={}) {
  const a=new RuntimeAuthority(dir);
  const flags={enabled:true,privacyMode:false,autoConsolidate:true,localOnlyMode:false,allowHostTools:false};
  let role="alpha";
  a.configure(role,flags);a.configure("beta",flags);
  const roles={active:()=>role,settings:{flags:()=>({...flags})}};
  const x={a,roles,config:{startupPermissions:open,...opts},calls:[],log:[],closed:false};
  x.change=k=>{
    if(k==="role"){role="beta";x.run.restart();}
    else if(k==="dispose"){x.closed=true;x.run.stop();}
    else {flags[k]=!flags[k];a.configure(role,flags);}
  };
  const client={call:async(m,c)=>{
    if(x.closed)zero.after_close++;
    if(role!==c.role_id || JSON.stringify(c.runtime)!==JSON.stringify(a.ticket(c)))zero.stale_submission++;
    a.check(c,m);
    x.calls.push([m,c]);
    await x.during?.(m,c);
    return {ready:true,model_space:["local"]};
  }};
  x.run=startupCoordinator(a,roles,x.config,client,client,r=>{x.log.push(r);x.after?.(r);},Promise.resolve());
  return x;
}

test("all switch boundaries with controlled outstanding calls",async()=>{
  let races=0;
  for(let i=0;i<steps.length;i++)for(const timing of ["before","during","after"])
    for(const key of switches)for(let repeat=0;repeat<20;repeat++){
      const x=setup();
      let injected=false;
      function flip(){
        if(!injected){injected=true;x.change(key);}
      }
      if(timing==="before" && i===0)flip();
      x.after=r=>{
        if(r.outcome==="COMPLETED" && r.step===steps[i-(timing==="before"?1:0)] && timing!=="during")flip();
      };
      x.during=async(m,c)=>{
        if(timing==="during" && m===steps[i] && !injected){
          flip();
          try{x.a.check(c,m);zero.revoked_commit++;}catch(err){assert.equal(err.code,"denied");}
          throw Object.assign(new Error(),{code:"denied"});
        }
      };
      await x.run.drain();
      assert.ok(injected);
      const prefix=i+Number(timing!=="before");
      const restart=!["enabled","privacyMode","dispose"].includes(key);
      const expected=[...steps.slice(0,prefix),...(restart?steps:[])];
      if(x.calls.length>expected.length)zero.duplicates++;
      assert.deepEqual(x.calls.map(c=>c[0]),expected);
      const stale=x.log.filter(r=>r.rpc_error_code==="denied");
      if(timing==="during" && stale.length!==1)zero.unattributed++;
      if(stale.some(r=>!r.outcome.startsWith("CANCELLED_")))zero.unexpected_denied++;
      if(timing==="during" && x.log[prefix-1]?.outcome==="COMPLETED")zero.revoked_delivery++;
      x.run.stop();x.run.restart();await x.run.drain();races++;
    }
  checkZero();
  console.log("matrix",JSON.stringify({races,eachStep:races/steps.length,repeat:20,zero}));
});

test("coalescing, unrelated sessions, no grant, sync switch, cold-start order",async()=>{
  for(const permissions of [undefined,{}, {...open,local_judgment:"uncertain"},{...open,audience_context:"bystander_present"}]){
    const x=setup(undefined,{startupPermissions:permissions});
    await x.run.drain();assert.equal(x.calls.length,0);x.run.stop();
  }
  for(const v2LedgerSync of [true,false]){
    const x=setup(undefined,{v2LedgerSync});
    x.change("localOnlyMode");x.change("autoConsolidate");
    await x.run.drain();
    x.a.configure("beta",{enabled:true,allowHostTools:true});
    x.a.observe("alpha","chat","t",{...open,local_judgment:"uncertain"});
    x.run.restart();await x.run.drain();
    assert.deepEqual(x.calls.map(row=>row[0]),steps.slice(0,v2LedgerSync?4:3));
    assert.deepEqual(x.calls.map(row=>row[1].turn_id),["prewarm","sync","backfill","ledger-sync"].slice(0,x.calls.length));
    x.run.stop();
  }
});

test("same-generation corruption, lock exhaustion, provider and RPC failures",async t=>{
  const dir=fs.mkdtempSync(join(tmpdir(),"startup-"));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  for(const mode of ["corrupt","lock","denied","rpc","provider"]){
    const x=setup(dir);
    const read=fs.readFileSync;
    let attempts=0;
    x.during=()=>{
      if(mode==="corrupt")fs.writeFileSync(x.a.file,"{");
      if(mode==="lock"){
        t.mock.method(fs,"readFileSync",(file,...args)=>{
          if(file===x.a.file){attempts++;throw Object.assign(Error(),{code:"EBUSY"});}
          return read(file,...args);
        });
        syncBuiltinESMExports();
      }
      if(["denied","rpc","provider"].includes(mode))
        throw Object.assign(Error(),{code:mode==="provider"?"provider_unavailable":mode});
    };
    try{await x.run.drain();}
    finally{t.mock.restoreAll();syncBuiltinESMExports();}
    if(mode==="lock")assert.ok(attempts>=1 && attempts<=4);
    assert.deepEqual(x.log.map(r=>r.outcome),[mode==="rpc"?"FAILED_RPC":mode==="provider"?"FAILED_PROVIDER":"FAILED_AUTHORITY"]);
    x.run.stop();
  }
});

test("host flush drains successor and disposal cancels before closing",async()=>{
  const x=setup(),hooks={};
  const entered=Promise.withResolvers(),release=Promise.withResolvers();
  let closed=false;
  const client={close(){closed=true;}};
  const ctx={on:(key,fn)=>hooks[key]=fn,commands:{register(){}},tools:{register(){}},
    systemPrompt:{section(){},context(){}},llm:{stream(){}}};
  attach(ctx,client,{topics:[],embeddingStartup:x.run,authority:x.a});
  x.during=async(m)=>{
    if(x.calls.length===1)x.change("autoConsolidate");
    else if(m===steps[2]){entered.resolve();await release.promise;}
  };
  let flushed=false;
  const wait=hooks["session/flush"]({id:"x"}).then(()=>flushed=true);
  await entered.promise;assert.equal(flushed,false);
  const end=hooks.dispose();assert.equal(closed,false);
  release.resolve();await Promise.all([wait,end]);
  assert.ok(flushed && closed);
  assert.equal(x.log.at(-1).outcome,"CANCELLED_DISPOSE");
});

test("real Python write lease revoked before transaction commit",async t=>{
  const dir=fs.mkdtempSync(join(tmpdir(),"lease-"));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const x=setup(dir);
  const script=[
    "import sys,json","from persona_memory.app.runtime_authority import bind,RuntimeDenied",
    "from persona_memory.store.api import Store","s=Store(':memory:')",
    "for line in sys.stdin:"," c,m=json.loads(line)"," try:","  with bind(c,m),s._transaction(True) as db:",
    "   db.execute(\"insert into roles values ('probe',1)\")","   print('staged',flush=True)","   input()",
    " except RuntimeDenied: print(s._db.execute('select count(*) from roles').fetchone()[0],flush=True)"
  ].join("\n");
  const child=spawn(process.env.F7_PYTHON??"python",["-B","-X","utf8","-c",script],
    {windowsHide:true,env:{...process.env,...x.a.env()},stdio:["pipe","pipe","inherit"]});
  const exited=once(child,"close");
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const results=[];
  x.during=async(m,c)=>{
    child.stdin.write(JSON.stringify([c,m])+"\n");
    results.push((await lines.next()).value);
    x.change("privacyMode");
    child.stdin.write("continue\n");
    results.push((await lines.next()).value);
  };
  try{await x.run.drain();}
  finally{child.stdin.end();await exited;x.run.stop();}
  if(child.exitCode===null)zero.children++;
  assert.equal(child.exitCode,0);
  assert.deepEqual(results,["staged","0"]);
  zero.revoked_commit+=Number(results[1]);
  checkZero();
  console.log("errors",JSON.stringify(zero));
});
