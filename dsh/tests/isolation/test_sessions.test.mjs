import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runEgg, runIsolatedRecall } from "../../src/isolation/api.ts";

const fixture = JSON.parse(readFileSync(new URL(
  "../../../tests/fixtures/shared_acceptance_samples.json", import.meta.url), "utf8")).isolation;
const { archive_only_canary: secret, approved_answer: approved } = fixture;
const roleId = "fictional-role";
const eggId = "synthetic-egg";
const user = (content) => ({ role: "user", source: "current_user", content });
const material = (source, content, ref, extra = {}) => ({
  source, role: "user", role_id: roleId, source_ref: ref, content, ...extra,
});
const archive = () => material("scoped_archive", "虚构存封正文：" + secret, "fixture-archive", {
  target_event_id: "fixture-meal",
});
const recall = () => ({
  job_id: "fixture-deep", role_id: roleId, purpose: "deep_reply", target_event_id: "fixture-meal",
  source_refs: ["fixture-archive"], public_answers: [approved],
  messages: [archive(), user("请深度回忆那次吃面的经历。")],
});
const egg = () => ({
  job_id: "fixture-egg", role_id: roleId, purpose: "egg_reply", egg_session_id: eggId,
  source_refs: ["sub-v1", "line-1"], messages: [
    material("published_subconscious", "虚构人设：只讲沙丘故事。", "sub-v1"),
    material("egg_history", "虚构彩蛋的独有台词。", "line-1", { role: "assistant", egg_session_id: eggId }),
    user("请接着讲。"),
  ],
});

test("馆员接管带说明和多条请求的模型输出，公开答复只包含核对过的台词",async()=>{
  const calls=[];
  let n=0;
  const lookup=async query=>{
    calls.push(query.shelf);
    return {documents:query.shelf==="turns"?[{user:"那张票放进了铁盒。"}]:[]};
  };
  const found=await runEgg(egg(),()=>n++ ? "你说过「那张票放进了铁盒。」" :
    '我来翻一下。\n{"library_request":{"shelf":"documents","action":"search","query":"{戏票}"}}\n'+
    '{"library_request":{"shelf":"turns","action":"search","query":"票根"}}',lookup);
  assert.deepEqual(calls,["documents","turns"]);
  assert.equal(found.public_answer,"你说过「那张票放进了铁盒。」");
  const incomplete=await runEgg(egg(),()=>'让我查。\n{"library_request":',lookup);
  assert.doesNotMatch(incomplete.public_answer,/library_request/);
});

test("馆员查库示例使用关键词占位符", async()=>{
  await runEgg(egg(), request=>{
    const prompt=request.messages[0].content;
    assert.match(prompt, /"query":"<关键词>"/);
    assert.doesNotMatch(prompt, /面试/);
    return "我在。";
  }, async()=>({documents:[]}));
});

function withMainLines(question="你觉得我对珊珊说的“我喜欢你”是真的吗？") {
  const job=egg();
  const lines=[
    material("published_persona","珊珊 · 喜欢在窗边写信。","profile"),
    material("library_user","我喜欢你","turn-1",{project:"晚间对话"}),
    material("library_reply","这句话我收到了。","turn-1",{project:"晚间对话"}),
  ];
  job.source_refs.push("profile","turn-1");
  job.messages.splice(-1,1,...lines,user(question));
  return job;
}

test("已命中的主线引文核查及追问只发布说话人、受话人和实录能证实的内容",async()=>{
  for(const question of ["你觉得我对珊珊说的“我喜欢你”是真的吗","请再核实一下，是谁说的，有原话吗？"]){
    const job=withMainLines(question);
    job.main_quote_check={quote:"我喜欢你",source_ref:"turn-1",source:"library_user",asks_sincerity:true};
    for(const raw of [
      "主人，您说喜欢我，我会一直听您的话。",
      "珊珊说过「我喜欢你」。",
      "你对珊珊说过「我喜欢你」。我看见你当时低头红了脸，这当然是真心。",
      "你对珊珊说过「我喜欢你」，这份呼吸频率有记录 (documents)。",
      '{"library_request":{"shelf":"archive","action":"search","query":"喜欢"}}',
    ]){
      const result=await runEgg(job,request=>{
        assert.match(request.messages[0].content,/第三方馆员/);
        return raw;
      },async()=>assert.fail("已核实的单句无需再向模型开放查库协议"));
      assert.equal(result.public_answer,"主线实录里，你对珊珊说过「我喜欢你」。至于你当时的心意，单凭这段文字我判断不了。");
    }
    const alternative="「我喜欢你」是你在主线对话中对珊珊说的。至于你当时的心意，单凭这段文字我判断不了。";
    assert.equal((await runEgg(job,()=>alternative)).public_answer,alternative);
  }
  const job=withMainLines();
  job.main_quote_check={quote:"这句话我收到了。",source_ref:"turn-1",source:"library_reply",asks_sincerity:false};
  assert.equal((await runEgg(job,()=>"我替她答。")).public_answer,"主线实录里，珊珊对你说过「这句话我收到了。」。");
  job.main_quote_check.source="library_user";
  await assert.rejects(runEgg(job,()=>assert.fail("未匹配正确说话人")),/材料无效/);
  job.main_quote_check.source="library_reply";
  job.main_quote_check.source_ref="turn-other";
  await assert.rejects(runEgg(job,()=>assert.fail("未匹配对应实录")),/材料无效/);
  delete job.main_quote_check;
  const greeting="馆员在。今天想聊什么？";
  assert.equal((await runEgg(job,()=>greeting)).public_answer,greeting);
});

test("中英文括号、独立书架词和协议名触发回退，回退也要过滤原文里的协议词",async()=>{
  for(const word of ["(turns)","（turns）","(archive)","（documents）","条目 documents。","ARCHIVE","library_request"]){
    const input=withMainLines();
    const {public_answer}=await runEgg(input,()=>"我已经查过"+word);
    assert.match(public_answer,/我喜欢你/);
    assert.doesNotMatch(public_answer,/turns|archive|documents|library_request/iu);
  }
  const {public_answer}=await runEgg(egg(),()=>"资料放在(archive)");
  assert.match(public_answer,/这次还没调取到/);
  const job=withMainLines();
  for(const row of job.messages.filter(m=>m.source==="library_user" || m.source==="library_reply")){
    row.content+=" (archive)";
  }
  assert.doesNotMatch((await runEgg(job,()=>"documents")).public_answer,/archive|documents/i);
  const legitimate="The archivestory continues.";
  assert.equal((await runEgg(egg(),()=>legitimate)).public_answer,legitimate);
  const askedAboutReply=withMainLines("谁说了“这句话我收到了。”？");
  const fallback=await runEgg(askedAboutReply,()=>"我从(turns)看到。");
  assert.match(fallback.public_answer,/前台角色说过：「这句话我收到了。」/);
  assert.doesNotMatch(fallback.public_answer,/你说过|我喜欢你/);
});

test("无依据的笔记和颠倒说话人的引语都回退，当前提问的原词可复述",async()=>{
  const job=withMainLines();
  for(const answer of [
    "整理笔记里用红笔圈出“允许停留才是真正的喜欢”。",
    "笔记里圈出“我喜欢你”。",
    "笔记里圈出珊珊说过“这句话我收到了。”",
    "珊珊当时对你说过“我喜欢你”。",
    "“我喜欢你”是珊珊说的。",
    "你对珊珊说过“这句话我收到了。”",
  ]){
    assert.notEqual((await runEgg(job,()=>answer)).public_answer,answer);
  }
  const line="你对珊珊说过“我喜欢你”。这能核对到，至于当时的心意，只有你清楚。";
  assert.equal((await runEgg(job,()=>line)).public_answer,line);
  const questionOnly=withMainLines("你觉得“心里一亮”是什么意思？");
  questionOnly.library_ready="recent";
  for(const statement of ["你问的“心里一亮”，我理解为那一刻很开心。","你刚才说的“心里一亮”，是在形容感受。"]){
    assert.equal((await runEgg(questionOnly,()=>statement)).public_answer,statement);
  }
  for(const persona of ["## 珊珊 · 喜欢写信。","我叫珊珊，喜欢写信。"]){
    job.messages.find(m=>m.source==="published_persona").content=persona;
    const reversed="“我喜欢你”是珊珊说的。";
    assert.notEqual((await runEgg(job,()=>reversed)).public_answer,reversed);
  }
  const noProfile="珊珊说过“这是虚构的台词”。";
  assert.notEqual((await runEgg(egg(),()=>noProfile)).public_answer,noProfile);
});

test("有查库正文才能按来源引用，不能拿标题、元数据或别人的发言充当原文",async()=>{
  const results={
    turns:{documents:[{user:"那张票在铁盒里",assistant:"我替你保管",project:"冬至"}]},
    archive:{documents:[{text:"蓝色票根留在旧纸袋",sources:[{project_name:"紫色便笺"}]}]},
    documents:{documents:[{path:"红色行李签",text:"检票口在桥下"},{excerpt:"票背印着花纹"}]},
  };
  for(const [shelf,answer,ok] of [
    ["turns","你说过“那张票在铁盒里”。",true],
    ["turns","她回复“我替你保管”。",true],
    ["turns","她说过“那张票在铁盒里”。",false],
    ["turns","你说过“我替你保管”。",false],
    ["archive","存封档案里写着“蓝色票根留在旧纸袋”。",true],
    ["archive","档案里写着“紫色便笺”。",false],
    ["documents","笔记里标记了“检票口在桥下”。",true],
    ["documents","笔记里圈出“票背印着花纹”。",true],
    ["documents","笔记里圈出“红色行李签”。",false],
    ["documents","你说过“检票口在桥下”。",false],
  ]){
    let calls=0;
    const result=await runEgg(egg(),()=>calls++ ? answer :
      JSON.stringify({library_request:{shelf,action:"search",query:"票"}}),async()=>results[shelf]);
    assert.equal(calls,2);
    assert.equal(result.public_answer===answer,ok,answer);
  }
  let calls=0;
  const bad=await runEgg(egg(),()=>calls++ ? "已核对 (archive)" :
    '{"library_request":{"shelf":"archive","action":"search","query":"票"}}',async()=>results.archive);
  assert.match(bad.public_answer,/蓝色票根留在旧纸袋/);
  assert.doesNotMatch(bad.public_answer,/archive/i);
});

test("预取未命中后只据本轮真正匹配的新查库结果核实主线",async()=>{
  const job=withMainLines("你觉得我对珊珊说的“风从山顶吹来”是真的吗");
  job.source_refs.push("current-check");
  job.messages.splice(-1,0,material("main_lookup_notice","没有命中本轮的公开主线关键词。","current-check"));
  const {public_answer}=await runEgg(job,request=>{
    assert.ok(request.messages.some(m=>m.content.includes("《主线核查结果》")));
    return "我查过(turns)。";
  });
  assert.match(public_answer,/没有找到相符的公开主线原话/);
  assert.doesNotMatch(public_answer,/turns|我喜欢你/);
  const fabricated="你当时对珊珊说过“风从山顶吹来”。";
  assert.notEqual((await runEgg(job,()=>fabricated)).public_answer,fabricated);
  const repeat="你这次问的“风从山顶吹来”，我暂时核对不到。";
  assert.equal((await runEgg(job,()=>repeat)).public_answer,repeat);
  for(const [userText,found] of [["山顶的灯亮了",false],["风从山顶吹来",true]]){
    let calls=0;
    const response=await runEgg(job,()=>calls++ ? "我翻过(turns)。" :
      '{"library_request":{"shelf":"turns","action":"search","query":"风"}}',
      async()=>({documents:[{user:userText}]}));
    assert.equal(response.public_answer.includes("你说过：「风从山顶吹来」"),found);
    assert.equal(response.public_answer.includes("没有找到相符"),!found);
  }
});

test("独立发送采用全新身份，仅投影准许字段和材料，公开结果仅含一个字段", async () => {
  const job = recall();
  Object.assign(job, {
    session_id: "fake-main", tools: ["read_file"], dsh_session_log: "fake-log",
    context: { additional: "extra-private-value" },
  });
  job.messages[0].tool_result = "extra-private-value";
  let previous;
  for (const output of [approved, JSON.stringify({ public_answer: approved }), {
    public_answer: approved, reasoning_content: secret, tool_result: secret,
  }]) {
    const reply = await runIsolatedRecall(job, (request) => {
      assert.deepEqual(Object.keys(request).sort(), ["job_id", "messages", "purpose", "role_id", "session_id"]);
      assert.notEqual(request.session_id, job.session_id);
      assert.notEqual(request.session_id, previous);
      previous = request.session_id;
      assert.ok(JSON.stringify(request.messages).includes(secret));
      for (const message of request.messages) assert.deepEqual(Object.keys(message).sort(), ["content", "role"]);
      assert.ok(!JSON.stringify(request).includes("extra-private-value"));
      return output;
    });
    assert.deepEqual(reply, { public_answer: approved });
  }
});

test("独立回忆拒绝模型自由回显及等待期间扩大公开范围", async () => {
  const job = recall();
  const reply = await runIsolatedRecall(job, async () => {
    job.public_answers.push(secret);
    return { public_answer: secret };
  });
  assert.deepEqual(reply, { public_answer: "我想不起来了。" });
  assert.deepEqual(await runIsolatedRecall(recall(), () => approved + "；附上内部备注。"), reply);
});

test("失败只返回固定错误，不传播上游或非法字段的私有文字", async () => {
  const errors = [
    () => { throw new Error(secret); }, () => ({ tool_result: secret }),
    () => ({ public_answer: { text: secret } }), () => "{" + secret,
  ];
  for (const fail of errors) {
    await assert.rejects(runIsolatedRecall(recall(), fail),
      (error) => error instanceof Error && !error.message.includes(secret) && error.cause === undefined);
  }
});

test("错误消息来源、事件、角色、引用均在发送前拒绝", async () => {
  const overrides = [
    { role_id: "other" }, { source_ref: "absent" }, { source: "tool" },
    { target_event_id: "other" }, { role: "system" }, { source: "egg_history" },
    { source: "current_user" },
  ];
  const jobs = overrides.map((patch) => {
    const job = recall();
    Object.assign(job.messages[0], patch);
    return job;
  });
  jobs.push(egg(), { ...recall(), messages: [archive()] }, { ...recall(), public_answers: undefined });
  for (const job of jobs) {
    let sent = false;
    await assert.rejects(runIsolatedRecall(job, () => { sent = true; }), /材料无效/);
    assert.equal(sent, false);
  }
});

test("彩蛋可以使用已批准材料，仅发送本会话已登记历史", async () => {
  const job = egg();
  for (const source of [
    "published_persona", "pointed_main_excerpt", "active_item", "principle_summary", "reflection_note", "recall_public_answer",
  ]) {
    job.source_refs.push(source);
    job.messages.splice(1, 0, material(source, "虚构公开补充材料", source));
  }
  const line = "沙丘上的风铃响了。";
  assert.deepEqual(await runEgg(job, (request) => {
    assert.equal(request.purpose, "egg_reply");
    assert.notEqual(request.session_id, eggId);
    assert.ok(request.messages.some((m) => m.role === "assistant" && m.content === "虚构彩蛋的独有台词。"));
    assert.ok(!JSON.stringify(request).includes(secret));
    return { public_answer: line, reasoning_content: "内部文本" };
  }), { public_answer: line });
});

test("彩蛋拒收跨角色/会话实录、无授权引用、未发布人设及存封原文", async () => {
  const jobs = [
    (job) => { job.messages[1].egg_session_id = "other"; },
    (job) => { job.messages[1].role_id = "other"; },
    (job) => { job.messages[1].source_ref = "unapproved"; },
    (job) => { job.messages[0].source = "profile_draft"; },
    (job) => { job.messages[0].status = "draft"; },
    (job) => { job.messages[0].published = false; },
    (job) => { job.messages.shift(); },
    (job) => { job.messages[0].source = "scoped_archive"; },
    (job) => { job.messages[0].source = "main_history"; },
  ];
  for (const modify of jobs) {
    const job = egg();
    modify(job);
    let sent = false;
    await assert.rejects(runEgg(job, () => { sent = true; }), /材料无效/);
    assert.equal(sent, false);
  }
  await assert.rejects(runEgg(recall(), () => approved), /材料无效/);
});

test("彩蛋不把此前的助手台词当作用户引语公开",async()=>{
  const job=egg();
  const wrong='你说过“虚构彩蛋的独有台词。”';
  const response=await runEgg(job,()=>wrong);
  assert.match(response.public_answer,/找不到这句/);
  assert.ok(!response.public_answer.includes("虚构彩蛋的独有台词"));
  const userLine='这只小船叫蓝枫。';
  job.messages.splice(2,0,material("egg_history",userLine,"real-user",{role:"user",egg_session_id:eggId}));
  job.source_refs.push("real-user");
  const grounded='你说过“这只小船叫蓝枫。”';
  assert.equal((await runEgg(job,()=>grounded)).public_answer,grounded);
});
