import test from "node:test";
import assert from "node:assert/strict";
import { extractionView } from "../../dist/host/extract-slots.js";

function fixture() {
  const input = {
    writable:[{ref:"session-long/1", session_id:"session-long", text:"我的代号是 W1。", at:"now"},
              {ref:"session-long/2", text:"书在架上。", at:"later"}],
    greeting_refs:["session-long/0"],
    overlap:[{ref:"read-only/3", session_id:"read-only", text:"之前的事", at:"then"}],
    readonly_replies:[{in_reply_to:"session-long/1", reply:"明白了"}],
    candidates:[{memory_id:"old-id",revision:2,attributes:[{value:"蓝",evidence:"read-only/3"}],
                 quotes:[{ref:"read-only/3",quote:"蓝色"}]}],
    association_candidates:[{ref:"session-long/2",entity:"书",previous_ref:"old/7"}]
  };
  return {purpose:"extract",source_refs:["session-long/0","session-long/1","session-long/2"],
    messages:[{role:"system",content:"规则"},{role:"user",content:JSON.stringify(input)}]};
}

test("extract view separates writable slots, previous links and unnumbered read-only context", () => {
  const registered=fixture(), view=extractionView(registered), text=view.job.messages[1].content;
  const sent=JSON.parse(text);
  assert.deepEqual(sent.writable.map(r=>r.ref),["W1","W2"]);
  assert.deepEqual(sent.overlap,[{text:"之前的事",at:"then"}]);
  assert.deepEqual(sent.readonly_replies,[{reply:"明白了"}]);
  assert.deepEqual(sent.association_candidates,[{ref:"W2",entity:"书",previous_ref:"P1"}]);
  assert.doesNotMatch(text,/session-long|old\/7|read-only\/3|greeting_refs/);
  assert.match(registered.messages[1].content,/session-long/);
  const row={evidence_refs:["W1","session-long/2","W9","P1"],quotes:[{ref:"W1",quote:"我的代号是 W1。"}],
    fields:{body:"W1",attributes:[{evidence:"W1",value:"W1"}]},
    association_links:[{ref:"W2",entity:"书",previous_ref:"P1"}]};
  const restored=view.restore({proposals:[row],observations:[{ref:"W2"}],
    document_changes:[{entries:[{ref:"W1",text:"W1"}]}]});
  assert.deepEqual(row.evidence_refs,["session-long/1","session-long/2","W9","P1"]);
  assert.deepEqual(row.quotes,[{ref:"session-long/1",quote:"我的代号是 W1。"}]);
  assert.deepEqual(row.fields,{body:"W1",attributes:[{evidence:"session-long/1",value:"W1"}]});
  assert.deepEqual(row.association_links,[{ref:"session-long/2",entity:"书",previous_ref:"old/7"}]);
  assert.deepEqual(restored.observations,[{ref:"session-long/2"}]);
  assert.deepEqual(restored.document_changes[0].entries,[{ref:"session-long/1",text:"W1"}]);
});

test("short slots avoid collisions with genuine refs, and never restore from a different request", () => {
  const job=fixture(), input=JSON.parse(job.messages[1].content);
  input.writable[1].ref="W1"; input.overlap[0].ref="W2";
  input.association_candidates=[];
  job.source_refs=[input.writable[0].ref,"W1"];
  job.messages[1].content=JSON.stringify(input);
  const view=extractionView(job);
  assert.deepEqual(JSON.parse(view.job.messages[1].content).writable.map(r=>r.ref),["W3","W4"]);
  assert.deepEqual(view.restore({observations:[{ref:"W1"},{ref:"W2"},{ref:"W3"},{ref:"W4"}]}).observations,
    [{ref:"W1"},{ref:"W2"},{ref:"session-long/1"},{ref:"W1"}]);
});

test("serialized writable evidence goes first even when the registered order starts with overlap", () => {
  const job = fixture();
  const registered = {overlap:[{ref:"s/2",text:"把例会改成周六，按新时间来。"}], candidates:[],
    policy:{}, readonly_replies:[{reply:"好"}], writable:[{ref:"s/3",text:"我习惯先理好桌面再开始工作。"}]};
  job.messages[1].content = JSON.stringify(registered);
  const projected = JSON.parse(extractionView(job).job.messages[1].content);
  assert.equal(Object.keys(projected)[0], "writable");
  assert.deepEqual(projected.writable, [{ref:"W1",text:registered.writable[0].text}]);
  assert.deepEqual(projected.overlap,[{text:registered.overlap[0].text}]);
  assert.deepEqual(JSON.parse(job.messages[1].content), registered);
});

test("target token attests the frozen target and version; stale or contradictory explicit versions fail closed", () => {
  const view=extractionView(fixture());
  const candidate=JSON.parse(view.job.messages[1].content).candidates[0];
  assert.equal(candidate.target_token,"T1v2");
  assert.equal(candidate.memory_id,undefined);
  function restore(fields) {
    return view.restore({proposals:[{action:"correct",...fields}]}).proposals[0];
  }
  assert.deepEqual(restore({target_token:"T1v2"}),{action:"correct",target_id:"old-id",expected_revision:2});
  assert.deepEqual(restore({target_id:"T1v2",expected_revision:null}),{action:"correct",target_id:"old-id",expected_revision:2});
  // Invalid tokens and conflicting values must still be visible to interpret's strict field/target checks.
  assert.equal(restore({target_token:"T1v2",expected_revision:3}).target_token,"T1v2");
  assert.equal(restore({target_token:"T1v2",target_id:"other"}).target_id,"other");
  assert.equal(restore({target_token:"T1v1"}).target_token,"T1v1");
  assert.deepEqual(restore({target_id:"old-id",expected_revision:3}),{action:"correct",target_id:"old-id",expected_revision:3});
});
