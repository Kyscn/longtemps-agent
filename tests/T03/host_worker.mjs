// Exercise T07's production worker and request builder with a recorded model stream.
// Run from 原型 with: node tests/T03/host_worker.mjs
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { modelSender, runWorker } from "../../dsh/src/host/models.ts";

const folder = fileURLToPath(new URL(".", import.meta.url));
const replay = (...args) => JSON.parse(execFileSync("python", ["-B", join(folder, "replay.py"), ...args], {encoding:"utf8"}));
const fixture = JSON.parse(readFileSync(join(folder, "noodle.json"), "utf8"));
const job = replay("--job");
const requests = [];
const schedule = [];
const host = {role_id:job.role_id, session_id:"synthetic-main", turn_id:"s007/12"};
const leases = [];
let completed;
const client = {
  async call(method, context, payload) {
    assert.equal(context.origin, "worker");
    schedule.push(method);
    if (method === "job.prepare") {
      const selected = payload.purpose === "extract" && !completed ? job : null;
      if (selected) leases.push(selected.job_id);
      return {job:selected};
    }
    if (method === "job.complete") {
      assert.equal(payload.job_id, job.job_id);
      completed = payload.output;
    }
    return {};
  },
};
const ctx = { llm: {
  async *stream(request) {
    requests.push(request);
    yield {type:"text-delta", text:JSON.stringify(fixture.recorded_output)};
  },
}};
const timeout = {llm:{async *stream() { throw new DOMException("synthetic timeout", "TimeoutError"); }}};
await assert.rejects(runWorker(client, host, modelSender(timeout, {provider:"fixture", model:"timeout"}), "manual"),
  {name:"TimeoutError"});
assert.equal(completed, undefined);
assert.ok(!schedule.includes("job.complete"));
await runWorker(client, host,
  modelSender(ctx, {provider:"fixture", model:"recorded-noodle"}), "manual");
assert.deepEqual(leases, [job.job_id, job.job_id]);
assert.equal(requests.length, 1);
const [request] = requests;
assert.notEqual(request.sessionId, "synthetic-main");
assert.equal(request.purpose, "extract");
assert.equal(request.tools, undefined);
assert.deepEqual(request.messages.map(m => ({role:m.role, content:m.content[0].text})), job.messages);
assert.deepEqual(completed, fixture.recorded_output);
const temp = mkdtempSync(join(tmpdir(), "t03-worker-"));
const response = join(temp, "response.json");
try {
  writeFileSync(response, JSON.stringify(completed), "utf8");
  const {result} = replay("--response", response);
  assert.equal(result.job_id, job.job_id);
  assert.equal(result.proposals.length, 1);
  assert.equal(result.proposals[0].fields.event_date, "2026-11-24");
  console.log(JSON.stringify({
    execution:"T07 modelSender + runWorker, injected recorded stream", job_id:job.job_id,
    purpose:request.purpose, messages:request.messages.length, tools:request.tools?.length ?? 0,
    separate_session:true, same_job_after_timeout:true, rpc:schedule, proposals:result.proposals.map(p=>({
      action:p.action, proposal_id:p.proposal_id, evidence_refs:p.evidence_refs, event_date:p.fields.event_date,
    })),
  }));
} finally {
  rmSync(response, {force:true});
  rmdirSync(temp);
}
