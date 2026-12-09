import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expressionContext, expressionQuery } from "../../dist/host/expression.js";
import { annotateAttachments } from "../../dist/host/attachments.js";

test("the vision route admits a complete table longer than 700 characters from the user image", async () => {
  const dir = await mkdtemp(join(tmpdir(), "table-"));
  const text = ["航次测量", "航次 | 里程 | 单位", ...Array.from({length:60}, (_,i) => "试航 "+i+" | 17.75 | 海里")].join("\n");
  const notes=[];
  const ctx = {
    get: () => ({saveImage: async () => ({attachmentId:"frame"})}),
    llm: {
      resolveModelInfo: async () => ({inputModalities:["image"]}),
      async *stream(req) {
        const [prompt,image]=req.messages[0].content;
        assert.equal(image.type,"image");
        assert.match(prompt.text,/普通场景/);
        assert.match(prompt.text,/列名、行名、数值和单位/);
        assert.match(prompt.text,/严禁猜测/);
        yield {type:"text-delta",text};
        yield {type:"finish",reason:{kind:"stop"}};
      }
    }
  };
  const client={async call(method,context,params) {
    if(method==="attachment.annotate"){notes.push(params);return {};}
    const path=join(dir,"frame.png");
    await writeFile(path,Buffer.alloc(32));
    return {path};
  }};
  try {
    await annotateAttachments(ctx,client,{c:{},ref:"upload",attachments:[{index:0,kind:"图片"}]},
      [{provider:"fixture",model:"vision"}],null,()=>true,new AbortController().signal);
    assert.equal(notes.length,1);
    assert.equal(notes[0].basis,"视觉模型识别");
    assert.equal(notes[0].note,text);
  } finally {
    await rm(dir,{recursive:true,force:true});
  }
});

test("default foreground preserves labelled table rows and the local time of an unfiled utterance", () => {
  const part="〔附件来源：港口｜视觉模型识别〕〔验收表·1/2〕\n指标 | 基准 | 本次 | 单位\n"
    +Array.from({length:11},(_,i)=>"指标"+i+" | 28.26 | 95.60 | %").join("\n");
  const s={c:{session_id:"fresh"},text:"验收效果怎么样",prepared:{public_items:[{text:part}]}};
  const rendered=expressionContext(s,false);
  assert.ok(rendered.includes(part));
  assert.ok(rendered.includes("不能从版本号"));
  assert.doesNotMatch(rendered,/说话人.*未标注/u);
  assert.ok(Buffer.byteLength(rendered.slice(rendered.indexOf("【已核实记忆约束】")),"utf8")<=600);
  const day={c:s.c,text:"昨天我说过什么",prepared:{verified_answer:{kind:"speech",status:"activity_only",
    day:"2026-12-02",period:"全天",activity_times:["07:47"]}}};
  assert.match(expressionContext(day,false),/07:47/);
  assert.match(expressionQuery({...s,prepared:{}},{public_items:[{text:part}]}),/95\.60/);
});
