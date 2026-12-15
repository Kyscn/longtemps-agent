import test from "node:test";
import assert from "node:assert/strict";
import {modelSender,runWorker} from "../../dist/host/models.js";

const tool=(args='{"proposals":[]}',name='return_json_object')=>({type:"block-end",block:{type:"tool-call",name,arguments:args}});
const finish=kind=>({type:"finish",reason:{kind}});
async function send(events) {
  let decl;
  const ctx={llm:{listProviders:()=>[{id:"local"}],stream(req){decl=req.tools[0];return events;}}};
  const text=await modelSender(ctx,{provider:"local",model:"mock"})({purpose:"extract",messages:[{role:"system",content:"extract"}]});
  return {text,props:decl.parameters.properties};
}
test("one complete tool accepts short introductions and exposes structured evidence",async()=>{
  const {text,props}=await send([{type:"text-delta",text:"Here is the structured result."},tool(),finish("tool-calls")]);
  assert.deepEqual(JSON.parse(text),{proposals:[]});
  assert.deepEqual(Object.keys(props.observations.items.properties).sort(),["kind","quote","ref"]);
  assert.equal(props.observations.items.additionalProperties,false);
  const row=props.proposals.items.anyOf[0].properties;
  assert.deepEqual(row.quotes.items.required,["ref","quote"]);
  for (const key of ["owner_role","event_date","entities","attributes","entry_role","event_time"])assert.ok(row.fields.properties[key]);
  for (const key of ["document_request","document_changes","memory_lookup"])assert.ok(props[key]);
});
test("invalid native JSON gets a durable retry receipt before the valid attempt commits",async()=>{
  let attempts=0,committed=false;
  const errors=[];
  const client={async call(method,c,p){
    if(method==="job.prepare")return {job:!committed && p.purpose==="extract"?{
      job_id:"fixture",role_id:"r",purpose:"extract",source_refs:["ref"],
      messages:[{role:"system",content:"extract"},{role:"user",content:JSON.stringify({candidates:[],writable:[{ref:"ref",text:"个人陈述"}]})}]}:null};
    if(method==="job.validation_failed"){errors.push(p.code);return {state:"retry"};}
    if(method==="job.complete"){committed=true;return {state:"complete"};}
    return {};
  }};
  await runWorker(client,{role_id:"r"},async()=>{
    if(++attempts===1)throw Object.assign(Error("structured output"),{code:"INVALID_JSON"});
    return '{"proposals":[]}';
  },"auto");
  assert.equal(attempts,2);assert.deepEqual(errors,["INVALID_JSON"]);assert.ok(committed);
});
test("wrong tool, duplicate calls, malformed objects and interrupted messages fail closed",async()=>{
  for(const [frames,code] of [[[tool(),tool(),finish("tool-calls")],"INVALID_JSON"],
    [[tool("{}", "other"),finish("tool-calls")],"INVALID_JSON"],[[tool("{"),finish("tool-calls")],"INVALID_JSON"],
    [[tool("[]"),finish("tool-calls")],"INVALID_JSON"],[[tool(),finish("max-tokens")],"TRUNCATED"]]){
    await assert.rejects(send(frames),e=>e.code===code);
  }
});