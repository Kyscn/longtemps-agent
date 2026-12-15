// Run explicitly from dsh with node tests/isolation/integration.mjs.
// Only the host event bus and model text deltas are synthetic.
import { execFileSync } from "node:child_process";
import { once } from "node:events";
import { mkdtempDisposable } from "node:fs/promises";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { MemoryClient } from "../../src/host/client.ts";
import { attach } from "../../src/host/plugin.ts";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const helper = fileURLToPath(new URL("integration_fixture.py", import.meta.url));
const fixture = JSON.parse(readFileSync(join(root, "tests/fixtures/shared_acceptance_samples.json"), "utf8"));
const deepUtterance = process.argv.includes("--quoted-target")
  ? "请连续回忆「松桥面馆」那件事，那家店叫什么？" : "请连续回忆松桥面馆，那家店叫什么？";
const overlap = process.argv.includes("--overlap");
const earlyEgg = process.argv.includes("--early-egg");
const concurrentWorker = process.argv.includes("--concurrent-worker");
const eggRecall = process.argv.includes("--egg-recall");
const secret = fixture.isolation.archive_only_canary;
const eggLine = "虚构彩蛋台词：银沙港的风铃响了。";
const env = { ...process.env, PYTHONDONTWRITEBYTECODE: "1", PYTHONPATH: root, PYTHONUTF8: "1" };
const python = process.env.PERSONA_MEMORY_PYTHON || "python";
const scratch = await mkdtempDisposable(join(tmpdir(), "T08-integration-"));
const db = join(scratch.path, "memory.sqlite3");
const helperCall = (action) => execFileSync(python, [helper, action, db], { cwd: root, env, encoding: "utf8" });
const report = { fixture: "共享虚构样例，测试库一次性新建", deep_utterance: deepUtterance,
  overlap, early_egg: earlyEgg, concurrent_worker: concurrentWorker, egg_recall: eggRecall,
  events: [], streams: [], checks: [] };
const results = [];
const handlers = new Map(), commands = new Map(), agents = new Map(), tools = new Map();
let currentStep, contextSection;
let workerCycle;
let ranConcurrentWorker = false;
const makeAgent = (id) => {
  let selected = { model: "fixture", provider: "local-delta" };
  return { session: { id, header: {audience_context:"private",local_judgment:"ok"} },
    model: { current: () => selected, select: (value) => { selected = value; } },
    ctx: { tools: { restrict() {} } } };
};
const ctx = {
  on(name, fn) { handlers.set(name, fn); },
  tools: { register(def) { tools.set(def.name, def); } },
  commands: { register(def) { commands.set(def.name, def); } },
  systemPrompt: { section() {}, context(def) { contextSection = def; } },
  agents: { get: (id) => agents.get(id), async resume({ resumeSessionId }) {
    if (!agents.has(resumeSessionId)) throw new Error("虚构会话尚未创建");
    return { agent: agents.get(resumeSessionId) };
  }, async create({ sessionId }) {
    if (!agents.has(sessionId)) agents.set(sessionId, makeAgent(sessionId));
    return { agent: agents.get(sessionId) };
  } },
  llm: { async *stream(req) {
    const all = JSON.stringify(req);
    const counter = (marker) => all.split(marker).length - 1;
    report.streams.push({ step: currentStep, purpose: req.purpose, session: req.sessionId,
      private_marker_count: counter(secret), egg_line_count: counter(eggLine),
      approved_answer_count: counter(fixture.isolation.approved_answer) });
    if (concurrentWorker && !ranConcurrentWorker && req.purpose === "deep_reply") {
      ranConcurrentWorker = true;
      report.concurrent_command = await command("remember", main, "", "fixture-concurrent-worker");
    }
    const replies = { deep_reply: fixture.isolation.approved_answer, egg_reply: eggLine,
      profile: '{"fields":{},"evidence_refs":[]}' };
    const text = replies[req.purpose] ?? '{"proposals":[]}';
    yield { type: "text-delta", text };
    yield { type: "finish", reason: { kind: "stop" } };
  } },
};
const transport = new MemoryClient({ command: python, cwd: root, env,
  args: ["-m", "persona_memory", "serve", "--db", db, "--workspace", join(scratch.path, "roles")] });
const client = { async call(method, context, payload) {
  const entry = { method, origin: context.origin, session: context.session_id, turn: context.turn_id };
  if (context.origin === "worker") workerCycle ??= Promise.withResolvers();
  const cycleDone = () => { workerCycle?.resolve(); workerCycle = undefined; };
  try {
    const result = await transport.call(method, context, payload);
    if (method === "session.transition") Object.assign(entry, result);
    if (method === "turn.prepare" && context.origin === "egg") {
      entry.recall_available = result.recall_available;
      entry.recall_material = (result.egg_job?.messages ?? [])
        .filter((m) => m.source === "recall_public_answer")
        .map((m) => m.content);
    }
    if (method === "recall.prepare") {
      entry.source_count = result.job?.source_refs?.length ?? null;
      entry.target_event_id = result.job?.target_event_id;
    }
    if (method === "recall.complete") entry.answer = result.public_answer;
    results.push(entry);
    if (method === "maintenance.run") cycleDone();
    return result;
  } catch (error) {
    results.push({ ...entry, error: error.code || error.message });
    if (context.origin === "worker") cycleDone();
    throw error;
  }
}, close: () => transport.close() };
const check = (name, passed) => report.checks.push({ name, passed: Boolean(passed) });
let seq = 0;
let main = makeAgent("s007");
async function step(label, fn) {
  currentStep = label;
  const start = results.length;
  try { report.events.push({ label, ...await fn(), rpc: results.slice(start) }); }
  catch (error) { report.events.push({ label, error: error.code ?? error.message, rpc: results.slice(start) }); }
}
async function turn(text, id, tool = false) {
  const n = ++seq;
  const message = { id, role: "user", source: { kind: "user" }, content: [{ type: "text", text }] };
  await handlers.get("agent/pre-step")({ agent: main, turn: n, messages: [message] }, async () => {});
  const visible = contextSection.text({ agent: main });
  let toolResult = null;
  if (tool) toolResult = await tools.get("persona_query").execute(
    { topics: ["饮食"], entities: ["松桥面馆"], asked_key: "venue_name", mode: "deep", scope: "archive_scoped" },
    { agent: main });
  const textReply = visible.includes(fixture.isolation.approved_answer) ? fixture.isolation.approved_answer : "收到。";
  await handlers.get("session/event")(main.session, { type: "assistant/message", seq: 300 + n,
    data: { message: { role: "assistant", content: [{ type: "text", text: textReply }] } } });
  await handlers.get("session/event")(main.session, { type: "turn/end", time: Date.now(),
    data: { reason: { kind: "completed" } } });
  await handlers.get("session/flush")(main.session);
  if (!overlap && workerCycle) await workerCycle.promise;
  return { main_material: visible, tool_result: toolResult, answer: textReply };
}
async function command(name, agent, input, id) {
  const result = await commands.get(name).handler({ agent, rawInput: input, commandId: id });
  return { command_status: result.kind, text: result.text };
}
try {
  helperCall("seed");
  attach(ctx, client, { roleId: "role-a", topics: ["饮食"] });
  await handlers.get("agent/created")({ agent: main });
  await step("普通", () => turn("我上周二在松桥面馆吃饭，汤太咸。", "124", true));
  await step("深度", () => turn(deepUtterance, "125"));
  await step("同题", () => turn("那家店老板姓什么？", "126"));
  await step("歧义", () => turn("那个人呢？", "127"));
  await step("换题", () => turn("换个话题，聊聊画画。", "128"));
  if (earlyEgg) {
    main = makeAgent("fictional-new-main");
    await handlers.get("agent/created")({ agent: main });
  }
  await step("进入彩蛋", () => command("egg", main, "", "egg-enter"));
  const eggAgent = [...agents.values()][0];
  if (eggAgent) {
    await step("彩蛋台词", () => command("dream", eggAgent, "沙丘有什么声音？", "line1"));
    const text = eggRecall ? "请深度回忆「在松桥面馆吃饭」那件事，那家店叫什么？" : "再讲一句吧。";
    await step("彩蛋续聊", () => command("dream", eggAgent, text, "line2"));
  }
  await step("退出彩蛋", () => command("egg", main, "exit", "egg-exit"));
  await step("返回主线", () => turn("继续聊画画。", "129", true));
  transport.child?.ref();
  const closed = transport.child && once(transport.child, "close");
  await handlers.get("dispose")();
  if (closed) await closed;
  report.sqlite = JSON.parse(helperCall("inspect"));
  const row = (label) => report.events.find((entry) => entry.label === label);
  const stream = (step, purpose) => report.streams.find((entry) => entry.step === step && entry.purpose === purpose);
  check("普通主线可发言，伪造权限的工具查询未获存封内容",
    row("普通").answer && !row("普通").tool_result?.includes("松桥面馆") && !stream("普通", "deep_reply"));
  if (concurrentWorker) {
    const deep = row("深度");
    check("后台实际提交后拒绝过期公开句，已读私有材料不泄漏且本轮正常完成",
      report.concurrent_command?.command_status === "success" &&
      stream("深度", "deep_reply")?.private_marker_count > 0 &&
      deep.rpc.some((e) => e.method === "recall.complete" && e.error === "conflict") &&
      deep.rpc.some((e) => e.method === "turn.append" && !e.error) &&
      typeof deep.main_material === "string" && !deep.main_material.includes(fixture.isolation.approved_answer) &&
      Boolean(deep.answer) && !deep.answer.includes(fixture.isolation.approved_answer));
  } else {
    check("目标事件授权送达同一条私有材料，回主线只有获准公开句",
      stream("深度", "deep_reply")?.private_marker_count > 0 && row("深度").answer === fixture.isolation.approved_answer);
  }
  const target = (label) => row(label).rpc.find((e) => e.method === "recall.prepare")?.target_event_id;
  check("同题追问保有同一目标的授权", target("深度") === "s007/124" && target("同题") === target("深度")
    && stream("同题", "deep_reply") && row("同题").answer);
  check("歧义暂停读取且主线继续作答", !stream("歧义", "deep_reply") && row("歧义").answer);
  check("换题关闭读取且主线继续作答", !stream("换题", "deep_reply") && row("换题").answer);
  check("进入独立彩蛋", row("进入彩蛋").command_status === "success" && eggAgent?.session.id !== main.session.id);
  check("两条彩蛋发言，第二轮可见本彩蛋历史",
    row("彩蛋台词")?.text === eggLine && stream("彩蛋续聊", "egg_reply")?.egg_line_count > 0);
  check("返回原主线后可继续发言", row("退出彩蛋").command_status === "success" && row("返回主线").answer);
  check("所有主线的公开注入、工具结果和回复均无两个标记", report.events.every((e) =>
    ![e.main_material, e.tool_result, e.answer].some((v) => v?.includes(secret) || v?.includes(eggLine))));
  check("SQLite 彩蛋实录单列，主线证据及人设未收到彩蛋台词",
    report.sqlite.egg_turns.count === 2 && report.sqlite.egg_turns.egg_line === 2 &&
    ["evidence","turns","profiles","policies","batches"].every((k) => report.sqlite[k].egg_line === 0));
  if (eggRecall) {
    const deep = stream("彩蛋续聊", "deep_reply"), egg = stream("彩蛋续聊", "egg_reply");
    const calls = row("彩蛋续聊")?.rpc.filter((r) => r.origin === "egg") ?? [];
    const route = calls.map((r) => r.method).join(" ");
    check("本次 /dream 明确授权，已确认并独立执行再取回公开句",
      route === "turn.prepare recall.prepare recall.complete turn.prepare turn.append" &&
      calls[0].recall_available === true && calls[1].target_event_id === "s007/124" &&
      calls[3].recall_available === false && calls[3].recall_material.length === 1 &&
      calls[3].recall_material[0] === fixture.isolation.approved_answer);
    check("彩蛋回忆使用不同请求身份，私有标记仅在 deep 请求，彩蛋台词请求只见获准句",
      deep?.private_marker_count > 0 && deep.session !== egg?.session &&
      egg?.approved_answer_count === 1 && !stream("彩蛋台词", "deep_reply") &&
      report.streams.every((item) => item.purpose === "deep_reply" || item.private_marker_count === 0));
  }
  report.passed = report.checks.every((item) => item.passed);
  process.stdout.write(JSON.stringify(report, null, 2) + "\n");
  if (!report.passed) process.exitCode = 1;
} finally {
  transport.child?.ref();
  const closed = transport.child && once(transport.child, "close");
  transport.close();
  if (closed) await closed;
  await scratch.remove();
}
