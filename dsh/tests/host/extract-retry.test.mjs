import assert from "node:assert/strict";
import test from "node:test";
import { runWorker } from "../../dist/host/models.js";

test("rc21 content decisions finish after one model call and format repair is bounded",async()=>{
  for(const [kind,limit] of [["semantic_rejected",1],["downgraded",1],["retryable_format",2]]){
    let calls=0, reports=0, closed=false;
    const job={job_id:"decision",role_id:"r",purpose:"extract",source_refs:["one"],messages:[
      {role:"system",content:"抽取"},{role:"user",content:JSON.stringify({writable:[{ref:"one",text:"我去了花展"}],candidates:[]})}]};
    const client={async call(method,_ctx,p){
      if(method==="job.prepare")return {job:!closed && p.purpose==="extract"?job:null};
      if(method==="job.complete"){
        if(kind==="retryable_format")throw Object.assign(new Error(),{code:"invalid_input",
          validationKind:kind,diagnostic:"expected proposals array"});
        closed=true;
        return {state:"complete",validation_kind:kind==="downgraded"?"complete":kind,validator_downgrades:Number(kind==="downgraded")};
      }
      if(method==="job.validation_failed"){
        assert.equal(p.validation_kind,"retryable_format");
        reports++;
        closed=reports===2;
        return {state:closed?"quarantined":"retry"};
      }
    }};
    await runWorker(client,{role_id:"r"},async()=>{calls++;return "{}";},"auto");
    assert.equal(calls,limit);
    assert.equal(reports,kind==="retryable_format"?2:0);
  }
});

test("attribute and evidence diagnostics give distinct instructions on the normal retry path", async () => {
  for (const diagnostic of ["proposals[0].fields.attributes[0].value: value absent from its quoted evidence",
    "tags: expected up to four short words","reference outside writable","target not in scoped current candidates","expected nonempty quotes array"]) {
    const attempts = [];
    let committed = false;
    const client = {async call(method, _context, payload) {
      if (method === "job.prepare") return {job:!committed && payload.purpose === "extract" ? {
        job_id:"j",role_id:"r",purpose:"extract",source_refs:["s/2"],messages:[{role:"system",content:"提取"},
          {role:"user",content:JSON.stringify({candidates:[],writable:[{ref:"s/2",text:"我喜欢木椅。"}]})}]
      } : null};
      if (method === "job.validation_failed") return {state:"retry"};
      if (method === "job.complete") {
        if (attempts.length === 1) throw Object.assign(new Error(),{code:"invalid_input",diagnostic});
        committed = true;
      }
    }};
    await runWorker(client,{role_id:"r"},async job => { attempts.push(job); return "{}"; },"auto");
    const hint = attempts[1].messages.at(-1).content;
    if (diagnostic.includes("attributes[")) {
      assert.match(hint,/保留来自 writable 的原提案/);
      assert.match(hint,/body.*quotes.*不要返回空数组/);
      assert.match(hint,/attributes: \[\]/);
      assert.doesNotMatch(hint,/删除无本行|无可记内容/);
    } else if (diagnostic.startsWith("tags:")) {
      assert.match(hint,/0 至 4 个.*\[\]/u);
      assert.match(hint,/body 和 quotes 逐字抄/u);
      assert.match(hint,/普通事实可省略 canonical_text/u);
    } else {
      assert.match(hint,/不要为 overlap/);
      assert.match(hint,/candidates 为空时禁止 correct/);
      assert.match(hint,/W 编号/);
    }
  }
});

test("only repeatable validation errors in an automatic habit or subconscious review close its evidence window",async()=>{
  for(const [reason,kind,problem,shouldRecord] of [
    ["auto","habit","invalid_input",true],["auto","habit","INVALID_JSON",true],
    ["auto","subconscious","invalid_input",true],["auto","subconscious","INVALID_JSON",true],
    ["manual","subconscious","invalid_input",false],["auto","subconscious","TIMEOUT",false],
    ["manual","habit","invalid_input",false],["auto","initial","invalid_input",false],
    ["auto","habit","TIMEOUT",false]]){
    const receipts=[];let sends=0;
    const client={async call(method,c,p){
      if(method==="job.prepare") return {job:p.purpose==="profile" && !receipts.length?
        {purpose:"profile",role_id:"r",profile_kind:kind,job_id:"j",messages:[]}:null};
      if(method==="job.complete") throw Object.assign(new Error(),{code:"invalid_input",diagnostic:"字段未通过"});
      if(method==="job."+kind+"_failed") receipts.push(p);
    }};
    const promise=runWorker(client,{role_id:"r"},async()=>{
      sends++;
      if(problem==="TIMEOUT") throw Object.assign(new Error(),{code:problem});
      return problem==="INVALID_JSON"?"{":"{}";
    },reason);
    if(shouldRecord) await promise;
    else await assert.rejects(promise);
    assert.equal(receipts.length,Number(shouldRecord));
    assert.equal(sends,problem==="TIMEOUT"?1:2);
    if(shouldRecord) assert.equal(receipts[0].code,problem);
  }
});

test("worker follows persisted validation budgets through split, quarantine and a healthy sibling",async()=>{
  const ids=["batch","bad","good"], calls=[], failed=[], completed=[];
  let index=0;
  const client={async call(method,c,p){
    if(method==="job.prepare"){
      if(p.purpose!=="extract" || index===ids.length) return {job:null};
      const id=ids[index];
      const refs=id==="batch"?["s/4","s/5"]:[id==="bad"?"s/4":"s/5"];
      return {job:{job_id:id,role_id:"r",purpose:"extract",source_refs:refs,
        messages:[{role:"system",content:"抽取"},{role:"user",content:JSON.stringify({
          writable:refs.map(ref=>({ref,text:"同一份可写来源"})),overlap:[],candidates:[]})}],
        ...(id==="bad"?{validation_attempts:1,retry_diagnostic:"已持久化的诊断：agreement_mode: expected one of ordinary, standing"}:{})}};
    }
    if(method==="job.validation_failed"){
      failed.push(p);
      if(p.attempt===1) return {state:"retry"};
      index++;
      return {state:p.job_id==="batch"?"split":"quarantined"};
    }
    if(method==="job.complete"){
      assert.equal(p.job_id,"good");
      completed.push(p.output);
      index++;
    }
  }};
  await runWorker(client,{role_id:"r"},async job=>{
    calls.push(job);
    if(job.job_id!=="good") return "{";
    return JSON.stringify({proposals:[{evidence_refs:["W1"]}]});
  },"auto");
  assert.deepEqual(calls.map(j=>j.job_id),["batch","batch","bad","good"]);
  assert.match(calls[2].messages.at(-1).content,/已持久化的诊断/);
  assert.match(calls[2].messages.at(-1).content,/fields 内填 agreement_mode="ordinary"/);
  assert.match(calls[2].messages.at(-1).content,/假设句移出 proposals/);
  assert.doesNotMatch(calls[1].messages.at(-1).content,/假设句移出 proposals/);
  assert.deepEqual(failed.map(p=>[p.job_id,p.attempt,p.code]),[
    ["batch",1,"INVALID_JSON"],["batch",2,"INVALID_JSON"],["bad",2,"INVALID_JSON"]]);
  assert.equal(new Set(failed.map(p=>p.op_id)).size,3);
  assert.deepEqual(completed,[{proposals:[{evidence_refs:["s/5"]}]}]);
});
