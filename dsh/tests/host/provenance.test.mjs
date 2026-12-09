import assert from "node:assert/strict";
import test from "node:test";
import { backfillProjects } from "../../dist/host/provenance.js";

test("fill only missing sessions with a unique matching host header", async () => {
  const calls = [];
  const client = {async call(method,c,p) {
    assert.equal(method,"project.backfill");
    assert.equal(c.origin,"worker");
    calls.push(p.sessions);
    return p.sessions.length ? {updated:3} : {missing_sessions:["found","cold","missing","conflict","egg-a","child"]};
  }};
  const header = (id,cwd,origin) => ({header:{id,cwd,origin}});
  const ctx = {
    sessionQuery:{listSessions:async () => [header("cold","D:/P/Archive"),header("conflict","C:/One"),
      header("conflict","C:/Two"),header("unrelated","C:/No"),header("egg-a","C:/Egg"),
      header("child","C:/Child","subagent")]},
    sessions:{get:id => id === "found" ? header("found","C:/Here") : undefined},
  };
  assert.equal(await backfillProjects(ctx,client,{origin:"main"}),3);
  assert.deepEqual(calls,[[],[{session_id:"cold",project_id:"D:/P/Archive"},{session_id:"found",project_id:"C:/Here"}]]);
});

test("no legacy IDs skips the registry; a failed lookup can retry", async () => {
  let requests = 0, logs = 0;
  const ctx = {logger:{warn:()=>logs++},sessionQuery:{async listSessions(){
    requests++;
    if(requests === 1) throw new Error("fixture");
    return [{header:{id:"old",cwd:"C:/Legacy"}}];
  }}};
  const empty = {call:async()=>({missing_sessions:[]})};
  assert.equal(await backfillProjects(ctx,empty,{}),0);
  assert.equal(requests,0);
  const work = {call:async (_m,_c,p) => p.sessions.length ? {updated:2} : {missing_sessions:["old"]}};
  assert.equal(await backfillProjects(ctx,work,{}),0);
  assert.equal(logs,1);
  assert.equal(await backfillProjects(ctx,work,{}),2);
});
