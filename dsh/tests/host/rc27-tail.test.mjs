import assert from "node:assert/strict";
import test from "node:test";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {ephemeralTailContext} from "../../dist/host/expression.js";
const root=fileURLToPath(new URL("../../../",import.meta.url));
const rule="跟你说个严肃的，一直算数：任何数据、结论、复盘的对外版本，你都不许替我起草，也不许建议我发给谁；就算我口头说“帮我弄一下”，也必须等我文字二次确认才算数。";
const samples=[[{memory_id:"a",body:rule,tail_class:"interaction"}],
  [{memory_id:"p",body:"我喜欢苹果。",pinned:true},{memory_id:"s",body:"我对花生油过敏。",high_risk:true}],
  [{memory_id:"a",body:"很长的叙述".repeat(18)+"；不要再问。",tail_class:"interaction"}],
  [{memory_id:"s",body:"有用药禁忌。"+"详细背景".repeat(20),high_risk:true}],
  [{memory_id:"a",body:"先听我说完。",tail_class:"interaction"},{memory_id:"b",body:"先听我说完。"}]];
test("host and Python expose identical UTF-8 tail packets",()=>{
 const py=spawnSync("python",["-B","-c",`import sys,json
from persona_memory.app.hot_memory import _compact_rule
from persona_memory.retrieval.answer_value import hot_text
samples=json.load(sys.stdin)
for group in samples:
 for row in group:
  if row.get("tail_class")=="interaction":row["compact_body"]=_compact_rule(row["body"])
print(json.dumps([[rows,hot_text(rows,[])] for rows in samples]))`],
  {cwd:root,input:JSON.stringify(samples),encoding:"utf8",env:{...process.env,PYTHONUTF8:"1",PYTHONDONTWRITEBYTECODE:"1"}});
 assert.equal(py.status,0,py.stderr);
 for(const [rows,expected] of JSON.parse(py.stdout)){
   const actual=ephemeralTailContext({prepared:{hot_memory:{top_memories:rows}}});
   assert.equal(actual,expected); assert.ok(Buffer.byteLength(actual)<=300);
 }
});

test("zero-hit slow fixture retains d,c,b in 238 bytes",()=>{
  const rows=[
    {memory_id:"a",body:"整理画册。"},{memory_id:"b",body:"约好读书。",pinned:true},
    {memory_id:"c",body:"沾一点花生油都不行。",high_risk:true},
    {memory_id:"d",body:"必须避开指定药物。",high_risk:true,pinned:true},
    {memory_id:"e",body:"常去散步。",pinned:true}
  ];
  const state={prepared:{route:"slow",public_items:[],hot_memory:{top_memories:rows}}};
  assert.equal(Buffer.byteLength(ephemeralTailContext(state)),238);
  assert.deepEqual(state.injectedHotIds,["d","c","b"]);
});
