import {test} from "node:test";
import assert from "node:assert/strict";
import {expressionContext,expressionQuery,ephemeralTailContext} from "../../dist/host/expression.js";

test("missing object uses the query language once directly below the evidence heading",()=>{
  for(const [text,anchor,warn] of [
    ["What color is my jug?","jug",'Note: verified records do not mention "jug"; do not substitute similar items.'],
    ["我的陶罐什么颜色？","陶罐","注意：已核实记录未出现「陶罐」，切勿用其他相近事物替代作答。"]]){
    for(const hot of [{},{hot_memory:{top_memories:[]}}]){
      const cards=[{speaker:"user",text:"The mixing bowl is pale green."},{speaker:"assistant",text:"The bowl has a blue rim."}];
      const s={text,prepared:{...hot,unmatched_anchors:[anchor],public_items:cards}};
      const block=expressionContext(s);
      assert.ok(block.includes("【已核实记忆约束】\n"+warn+"\n用户："));
      const more=expressionQuery(s,{public_items:[{speaker:"user",text:"Extra glaze."}],unmatched_anchors:[anchor]});
      assert.equal((block+"\n"+more).split(warn).length,2);
      assert.ok(Buffer.byteLength(block+"\n"+more)<=600);
      assert.doesNotMatch(block+more,/…/u);
      for(const c of cards)assert.ok(block.includes(c.text));
    }
  }
});

test("any displayed card or actual hot tail clears the warning, including plural forms",()=>{
  const pair={text:"What did we send to these towns?",prepared:{public_items:[{text:"A box."}],unmatched_anchors:["Norwick","Merrow","Caldon"]}};
  const line=expressionContext(pair).split("\n").find(value=>value.startsWith("Note:"));
  assert.equal(line,'Note: verified records do not mention "Norwick", "Merrow"; do not substitute similar items.');
  const text="How many jugs do I own?";
  for(const [cards,hot] of [[[],[]],[[{text:"One jug is chipped."}],[]],[[{text:"The jug's handle is chipped."}],[]],[[{text:"A bowl."}],[{memory_id:"k",body:"Large jugs are on the shelf."}]]]){
    const s={text,prepared:{unmatched_anchors:["jugs"],public_items:cards,hot_memory:{top_memories:hot}}};
    assert.doesNotMatch(expressionContext(s),/do not substitute/u);
    if(hot.length)assert.match(ephemeralTailContext(s),/Large jugs/u);
  }
});

test("tool-only warning preserves every supplied row inside the shared byte budget",()=>{
  const s={text:"What color is my jug?",prepared:{public_items:[],hot_memory:{top_memories:[]}}};
  const before=expressionContext(s);
  const cards=[{speaker:"user",text:"I glazed the bowl."},{speaker:"assistant",text:"The bowl is green."}];
  const more=expressionQuery(s,{unmatched_anchors:["jug"],public_items:cards});
  assert.match(more,/【已核实记忆约束】\nNote: verified records do not mention "jug"/u);
  for(const c of cards)assert.ok(more.includes(c.text));
  assert.ok(Buffer.byteLength(before+"\n"+more)<=600);
  assert.doesNotMatch(before+more,/…/u);
  const repeated=expressionQuery(s,{unmatched_anchors:["jug"],public_items:[{text:"A spare bowl."}]});
  assert.doesNotMatch(repeated,/do not substitute/u);
});
