import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {createHash} from "node:crypto";
import {syncBuiltinESMExports} from "node:module";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {RuntimeAuthority} from "../../dsh/dist/host/runtime-authority.js";
import {MemoryClient} from "../../dsh/dist/host/client.js";

const methods=["emotion.refresh","role.manage","ledger.ingest_turn"];
const key=(...ids)=>createHash("sha256").update(JSON.stringify(ids)).digest("hex");
const denied={code:"denied"};

function fixture(t) {
  const dir=fs.mkdtempSync(join(tmpdir(),"f6-authority-"));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const a=new RuntimeAuthority(dir);
  const c={role_id:"r",session_id:"s",turn_id:"t",audience_context:"private",local_judgment:"ok"};
  a.configure("r",{enabled:true});
  a.doc.sessions[key("r","s")]={session_generation:0};
  a.doc.turns[key("r","s","t")]={turn_generation:0};
  a.publish();
  c.runtime=a.ticket(c);
  return {a,c};
}

function probe(t,{a,c},method,{errors=[],waits=[],reject=false,change,platform="win32",oversleep=false,
                              late=false,reads=errors.length+1}={}) {
  const original=Object.getOwnPropertyDescriptor(process,"platform");
  const read=fs.readFileSync, delays=[];
  let attempts=0,now=0,clocks=0;
  try {
    Object.defineProperty(process,"platform",{...original,value:platform});
    t.mock.method(fs,"readFileSync",(file,...args)=>{
      if(file===a.file) {
        const code=errors[attempts++];
        if(late && attempts===2)now=21;
        if(code)throw Object.assign(Error(code),{code});
      }
      return read(file,...args);
    });
    t.mock.method(performance,"now",()=>{clocks++;return now;});
    t.mock.method(Atomics,"wait",(_a,_i,_v,ms)=>{
      delays.push(ms);
      now+=oversleep?21:ms;
      change?.(a);
      return "timed-out";
    });
    syncBuiltinESMExports();
    if(reject)assert.throws(()=>a.check(c,method),denied);
    else assert.equal(a.check(c,method),undefined);
    assert.equal(attempts,reads);
    assert.deepEqual(delays,waits);
    if(!errors.length)assert.equal(clocks,0);
  } finally {
    Object.defineProperty(process,"platform",original);
    t.mock.restoreAll();
    syncBuiltinESMExports();
  }
}

for(const method of methods) {
  test("A01–A05 successful reads for "+method,t=>{
    const f=fixture(t);
    for(const code of ["EPERM","EACCES","EBUSY"])probe(t,f,method,{errors:[code],waits:[2]});
    probe(t,f,method,{errors:["EBUSY","EBUSY","EBUSY"],waits:[2,4,8]});
    probe(t,f,method);
  });
  test("B01–B03 deletion, corruption, runtime and full document mismatch for "+method,t=>{
    const f=fixture(t),{a}=f;
    fs.unlinkSync(a.file);
    probe(t,f,method,{reject:true});
    for(const data of ["{",JSON.stringify({...a.doc,runtime_id:"other"}),JSON.stringify(a.doc)+" "]) {
      fs.writeFileSync(a.file,data);
      probe(t,f,method,{reject:true});
    }
  });
  test("B04 stale generations for "+method,t=>{
    const f=fixture(t),{a,c}=f;
    for(const [entry,field] of [[a.doc,"global"],[a.doc.roles[key("r")],"role"],
        [a.doc.sessions[key("r","s")],"session"],[a.doc.turns[key("r","s","t")],"turn"]]) {
      entry[field+"_generation"]++;
      a.publish();
      probe(t,f,method,{reject:true});
      c.runtime=a.ticket(c);
      probe(t,f,method);
    }
    a.configure("r",{enabled:true,privacyMode:true});
    probe(t,f,method,{reject:true});
    c.runtime=a.ticket(c);
    probe(t,f,method,{reject:method!=="role.manage"});
  });
  test("B05–B07 authorization changes during backoff for "+method,t=>{
    const f=fixture(t);
    for(const change of [
      a=>fs.writeFileSync(a.file,JSON.stringify({...a.doc,global_generation:1})),
      a=>fs.unlinkSync(a.file),
      a=>fs.writeFileSync(a.file,"{")
    ]) {
      f.a.publish();
      probe(t,f,method,{errors:["EBUSY"],waits:[2],reject:true,change});
    }
  });
  test("C01–C04 bounded waits and exclusions for "+method,t=>{
    const f=fixture(t);
    probe(t,f,method,{errors:Array(4).fill("EACCES"),reads:4,waits:[2,4,8],reject:true});
    probe(t,f,method,{errors:["EBUSY"],reads:1,waits:[2],oversleep:true,reject:true});
    probe(t,f,method,{errors:["EBUSY","EBUSY"],reads:2,waits:[2],late:true,reject:true});
    for(const code of ["ENOENT","ENOTDIR","EIO","EINVAL","denied"])
      probe(t,f,method,{errors:[code],reads:1,reject:true});
    probe(t,f,method,{errors:["EPERM"],reads:1,reject:true,platform:"linux"});
  });
}

test("D01 MemoryClient rechecks the file before releasing a successful response",async t=>{
  const {a,c}=fixture(t);
  const client=new MemoryClient({authority:a,command:process.execPath,args:["-e",
    'require("node:readline").createInterface({input:process.stdin}).on("line",line=>'+
    'console.log(JSON.stringify({type:"response",contract:"1.0",request_id:JSON.parse(line).request_id,ok:true,result:"private"})))']});
  try {
    assert.equal(await client.call("emotion.refresh",c),"private");
    const response=client.call("emotion.refresh",c);
    assert.equal(client.pending.size,1);
    fs.writeFileSync(a.file,JSON.stringify({...a.doc,global_generation:1}));
    await assert.rejects(response,denied);
    assert.equal(client.pending.size,0);
  } finally {await client.close();}
});
