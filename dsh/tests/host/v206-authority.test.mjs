import assert from "node:assert/strict";
import test from "node:test";
import {mkdtempSync,readFileSync,writeFileSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {resolve} from "node:path";
import {characters} from "../../dist/host/characters.js";
import {resolveTrustedPermissions,permitted} from "../../dist/host/permissions.js";
import {RuntimeAuthority} from "../../dist/host/runtime-authority.js";
import {fixture} from "./w1-fixture.mjs";

async function setup(t){
  const data=mkdtempSync(resolve(tmpdir(),"settings-"));
  t.after(()=>rmSync(data,{recursive:true,force:true}));
  const policy=new RuntimeAuthority(data);
  const service={call:async()=>({active:"one",roles:[{id:"one"},{id:"two"}],revision:1})};
  const {settings}=await characters(service,data,"one",policy);
  return {data,policy,settings};
}

test("global privacy and two per-role settings survive old saves and ignore foreign fields",async t=>{
  const {data,settings}=await setup(t);
  const initial=settings.read();
  assert.deepEqual([initial.privacyMode,initial.localOnlyMode,initial.autoConsolidate],[false,false,true]);
  const saved=settings.save({...initial,privacyMode:true,localOnlyMode:true,autoConsolidate:false});
  const {privacyMode,autoConsolidate,localOnlyMode,...legacy}=saved;
  settings.save(legacy);
  const role=resolve(data,"plugin-settings/one.json");
  const disk=JSON.parse(readFileSync(role));
  assert.equal("privacyMode" in disk,false);
  writeFileSync(role,JSON.stringify({...disk,privacyMode:false}));
  assert.equal(settings.flagsFor("one").privacyMode,true);
  assert.equal(settings.flagsFor("two").privacyMode,true);
  assert.equal(settings.flagsFor("one").localOnlyMode,true);
  assert.equal(settings.flagsFor("two").localOnlyMode,false);
  assert.equal(settings.flagsFor("one").autoConsolidate,false);
  assert.equal(settings.flagsFor("two").autoConsolidate,true);
  for(const field of ["privacyMode","localOnlyMode","autoConsolidate"])
    for(const v of [null,1,"false",[]])assert.throws(()=>settings.save({...settings.read(),[field]:v}));
  writeFileSync(role,"{");
  assert.equal(settings.flagsFor("one").enabled,false);
  assert.equal(settings.flagsFor("one").privacyMode,true);
  writeFileSync(resolve(data,"plugin-control/switches.json"),'{"privacyMode":"false"}');
  assert.equal(settings.flagsFor("two").privacyMode,true);
});

test("tightening revokes before persistence and failed saves cannot reopen",async t=>{
  const {policy,settings}=await setup(t);
  const c={role_id:"one",session_id:"s",turn_id:"a",...resolveTrustedPermissions()};
  c.runtime=policy.ticket(c);
  policy.check(c,"job.status");
  let revoked=false;
  policy.listeners.add(()=>{revoked=true;assert.throws(()=>policy.check(c,"job.status"));});
  assert.throws(()=>settings.save({...settings.read(),privacyMode:true,source:"file",path:"relative"}));
  assert.ok(revoked);
  assert.equal(settings.flags().privacyMode,true);
});

test("session restrictions are monotone and preserve other roles and sessions",async t=>{
  const {policy,settings}=await setup(t);
  const open=resolveTrustedPermissions({}, {audience_context:undefined});
  assert.ok(permitted(open));
  for(const v of [null,"","Private","private ",2,["private"],"bystander_present"])
    assert.ok(!permitted(resolveTrustedPermissions(open,{audience_context:v})));
  const ticket=(role_id,session_id)=>policy.ticket({role_id,session_id,turn_id:"a"});
  const initial=ticket("one","room"),peer=ticket("two","room"),background=ticket("one","other");
  policy.observe("one","room","a",open);
  policy.observe("one","room","b",open);
  assert.deepEqual(ticket("one","room"),initial);
  policy.observe("one","room","a",resolveTrustedPermissions({local_judgment:"offline"}));
  assert.ok(!permitted(policy.observe("one","room","a",open)));
  assert.notDeepEqual(ticket("one","room"),initial);
  assert.deepEqual(ticket("one","other"),background);
  settings.save({...settings.read(),autoConsolidate:false});
  assert.notDeepEqual(ticket("one","other"),background);
  assert.deepEqual(ticket("two","room"),peer);
  const doc=readFileSync(policy.file,"utf8");
  assert.doesNotMatch(doc,/room|other/);
});

test("a restricted assistant requires a durable parent",async t=>{
  const f=fixture(true,{"ledger.ingest_turn":()=>({recorded:false})});t.after(f.close);
  f.claim(1,"请保密。");await f.assemble();f.end();await f.flush();
  assert.deepEqual(f.calls.filter(x=>x.method==="ledger.ingest_turn").map(x=>x.p.speaker),["user"]);
});

test("credential values never reach a content call",async t=>{
  const f=fixture(true,{local:{provider:"local",model:"offline"}});t.after(f.close);
  f.claim(1,"sk-"+"x".repeat(20));await f.assemble();
  f.stream([{role:"assistant",content:"历史"}],()=>assert.fail());
  f.end();await f.flush();
  assert.equal(f.calls.length,0);
  assert.equal(f.streams[0].messages.length,1);
});
