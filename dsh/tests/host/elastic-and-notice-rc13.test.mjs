import {readback,literal} from "./compact-readback.mjs";
import test from "node:test";
import {spawnSync} from "node:child_process";
import {fileURLToPath} from "node:url";

test("I9c actual Python windows reach neutral hot and cold contexts intact",()=>{
  const code=[
    "import sys,json;sys.path.insert(0,'tests/RC060')",
    "from test_selection_invariants import card,select_rows",
    "rows=[card(str(i),'assistant' if i%2 else 'user','Amber spindle. '+'Copper is in storage. '*14+str(i)) for i in range(4)]",
    "print(json.dumps(select_rows(rows)['public_items']))"
  ].join("\n");
  const p=spawnSync("python",["-B","-c",code],{cwd:fileURLToPath(new URL("../../../",import.meta.url)),encoding:"utf8"});
  assert.equal(p.status,0,p.stderr);
  const items=JSON.parse(p.stdout);
  assert.ok(items.length>=2);
  for(const hot of [undefined,{top_memories:[]}]){
    const block=expressionContext({c:{},text:"Display the records.",prepared:{emotion_text:"平静",hot_memory:hot,public_items:items}});
    assert.ok(Buffer.byteLength(block)<=600);
    const lines=readback(block).map(r=>r.body);
    assert.deepEqual(lines,items.map(i=>literal(i.text)));
  }
});
test("I9c a tool can deliver long and short cards after empty prefetch",()=>{
  // Exact tool results can also arrive after an empty prefetch, without Python windowing.
  const plain=["a".repeat(56),"b".repeat(103),"c".repeat(77)].map(text=>({
    text,speaker:"user",spoken_date:"2027-08-25",source_project:"public-study"}));
  const state={c:{},text:"Display the records.",prepared:{public_items:[],hot_memory:{}}};
  const initial=expressionContext(state);
  const extra=expressionQuery(state,{public_items:plain});
  assert.match(initial,/没有核实到相关往事/u);
  assert.ok(Buffer.byteLength(initial+"\n"+extra)<=600);
  assert.deepEqual(readback(extra).map(r=>r.body),plain.map(i=>i.text));
  for(const repeat of [3,14]){
    const code=[
      "import sys,json;sys.path.insert(0,'tests/RC060')",
      "from test_selection_invariants import card,select_rows",
      `rows=[card(str(i),'assistant' if i%2 else 'user','Amber spindle. '+'Copper is in storage. '*${repeat}+str(i)) for i in range(3)]`,
      "for row in rows:row['memory']['source']['project_name']='Workshop'",
      "from persona_memory.retrieval.material import prepared_wire",
      "prepared={'hot_memory':{},'public_items':[],'emotion_text':'平静'}",
      "print(json.dumps(select_rows(rows,prepared_delivery=prepared,prepared_shell_bytes=len(prepared_wire(prepared,'Display the records.').encode()))['public_items']))"
    ].join("\n");
    const p=spawnSync("python",["-B","-c",code],{cwd:fileURLToPath(new URL("../../../",import.meta.url)),encoding:"utf8"});
    assert.equal(p.status,0,p.stderr);
    const items=JSON.parse(p.stdout);
    assert.ok(items.length>=2);
    for(const hot of [undefined,{top_memories:[]}]){
      const s={c:{},text:"Display the records.",prepared:{emotion_text:"平静",hot_memory:hot,public_items:[]}};
      const first=expressionContext(s), tool=expressionQuery(s,{public_items:items});
      assert.ok(Buffer.byteLength(first+"\n"+tool)<=600);
      assert.deepEqual(readback(tool).map(r=>r.body),items.map(i=>literal(i.text)));
    }
  }
});
import assert from "node:assert/strict";
import {expressionContext, expressionQuery, ephemeralTailContext, emptyRecallNotice} from "../../dist/host/expression.js";

const count=text=>text.split("\n").filter(row=>row===emptyRecallNotice).length;

test("I8 emits exactly one real empty recall notice per turn, including empty verified receipts",()=>{
  for(const hot of [undefined,{top_memories:[]}]){
    for(const result of [{public_items:[]},{public_items:[],verified_answer:{status:"not_found",content:"尚缺核实材料。"}}]){
      const s={c:{},text:"你还记得我上次提过的木偶吗？",prepared:{public_items:[],hot_memory:hot}};
      const first=expressionContext(s);
      assert.equal(count(first),1);
      const parts=[first,expressionQuery(s,result),expressionQuery(s,{public_items:[]})];
      assert.equal(count(parts.join("\n")),1);
      assert.ok(Buffer.byteLength(parts.filter(Boolean).join("\n"))<=600);
      const other={c:{},text:"今天风挺大。",prepared:{public_items:[],hot_memory:hot}};
      assert.equal(count(expressionContext(other)),0);
      assert.equal(count(expressionQuery(other,result)),1);
      expressionContext(other); // Reassembling the same turn must retain a tool-emitted notice.
      assert.equal(count(expressionQuery(other,result)),0);
    }
  }
});

test("both render paths keep attributed cards visible inside the shared byte budget",()=>{
  for(const hot of [undefined,{top_memories:[]}]){
    const items=[{speaker:"assistant",spoken_date:"2026-08-01",text:"〔助手发言〕"+"纸板收好。".repeat(15)},
      {speaker:"user",spoken_date:"2026-06-01",text:"〔用户发言〕"+"木箱带走。".repeat(11)},
      {speaker:"user",spoken_date:"2026-09-01",text:"第三张短卡。"}];
    const s={c:{},text:"展示材料。",prepared:{public_items:items,hot_memory:hot}};
    const main=expressionContext(s);
    assert.ok(Buffer.byteLength(main)<=600);
    for(const day of ["2026-08-01","2026-06-01","2026-09-01"])assert.ok(main.includes(day));
    assert.ok(main.includes("第三张短卡。"));
    assert.ok(Buffer.byteLength(ephemeralTailContext(s))<=300);
  }
});

test("host byte fitting preserves English words and compound numeric values in ordinary cards",()=>{
  const original="〔用户发言〕Compass 2026-05-07 windward measurement 31.75 metres. ".repeat(9);
  const ends=new Set(Array.from(original.matchAll(/〔用户发言〕|[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|[\s\S]/gu),m=>m.index+m[0].length));
  const items=Array.from({length:4},(_,i)=>({text:original,speaker:"user",spoken_date:"2026-11-0"+(i+1)}));
  for(const hot of [undefined,{top_memories:[]}]){
    const s={c:{},text:"Display the evidence.",prepared:{public_items:items,hot_memory:hot}};
    const block=expressionContext(s);
    const rows=readback(block);
    assert.equal(rows.length,4);
    for(const row of rows){
      const body="〔用户发言〕"+row.body.replace(/…$/u,"");
      assert.ok(original.startsWith(body));
      assert.ok(body.trim().length>"〔用户发言〕".length);
      assert.ok(ends.has(body.length),body);
    }
  }
});

