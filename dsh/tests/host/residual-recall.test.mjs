import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { MemoryClient } from "../../dist/host/client.js";
import { ephemeralTailContext } from "../../dist/host/expression.js";
import { attach } from "../../dist/host/plugin.js";

const statement = "好，你记住，有一只可爱的小猫咪，叫做“咕噜”。还有一只可爱的小狗狗，叫做“呼呼”";
const question = "我和你说过一只可爱的小猫咪，同时我还说起另一个生物，那是什么，叫什么名字";
const context = (sid, origin = "main") => ({
  audience_context:"private",local_judgment:"ok",role_id: "role-a", session_id: sid, turn_id: sid + "/r1/1", origin,
});

test("new chat with a carried feeling uses the real service and the first host prompt", async t => {
  const root = await mkdtemp(path.join(tmpdir(), "dsh-residual-recall-"));
  const client = new MemoryClient({
    cwd: fileURLToPath(new URL("../../../", import.meta.url)),
    args: ["-B", "-m", "persona_memory", "serve", "--db", path.join(root, "memory.sqlite3"), "--workspace", root],
  });
  t.after(async () => {
    if (client.child) {
      const closed = once(client.child, "close");
      client.close();
      await closed;
    }
    await rm(root, {recursive: true, force: true});
  });
  const worker = context("worker", "worker");
  const jobSpec = {purpose: "profile"};
  await client.call("job.prepare", worker, jobSpec);
  const profile = "我叫珊珊，称呼对方为主人。";
  await writeFile(path.join(root, "角色资料/role-a/人设/初始设定/初始人设.md"), profile);
  const {job} = await client.call("job.prepare", worker, jobSpec);
  await client.call("job.complete", worker, {job_id: job.job_id, op_id: "profile",
    output: {fields: {text: profile, directions: []}, evidence_refs: job.source_refs}});

  const append = (sid, text, reply, extra = {}) => client.call("turn.append", context(sid), {
    op_id: "finish-" + sid, user_event_ref: sid + "/1", user_text: text,
    assistant_event_ref: sid + "/reply", assistant_message_id: "reply",
    assistant_text: reply, completed_at: new Date().toISOString(), ...extra,
  });
  await append("names", statement, "听到了。");
  const source = "走廊里摆着一盆兰花。";
  const mood = await client.call("turn.prepare", context("mood"), {
    user_event_ref: "mood/1", user_text: source, recent_public: [], with_inner_state: true,
  });
  await append("mood", source, "嗯。", {emotion_review: {job_id: mood.emotion_review_job.job_id,
    output: {decision: [{cue: "互动", label: "委屈", intensity: 2}]}}});

  const hooks = new Map();
  const projections = new Map();
  const calls = [];
  let current;
  attach({on: (name, handler) => hooks.set(name, handler), commands: {register() {}}, tools: {register() {}},
    systemPrompt: {section() {}, context(spec) {if (spec.name === "persona-current") current = spec.text;}}},
  {async call(method, ctx, payload) {
    calls.push([method, ctx.session_id]);
    const result = await client.call(method, ctx, payload);
    if (method === "turn.prepare") projections.set(ctx.session_id, result);
    return result;
  }}, {topics: []});

  async function firstPrompt(sid, text) {
    const agent = {session: {id: sid,header:{audience_context:"private",local_judgment:"ok"}}};
    const message = {id: "1", role: "user", source: {kind: "user"}, content: [{type: "text", text}]};
    hooks.get("agent/inbox/claimed")({agent, message, turn: 1});
    const assembly = {sections: [], contexts: []};
    await hooks.get("system-prompt/assemble")(assembly, {agent}, async () => assembly);
    assert.deepEqual(calls.filter(([method, session]) => session === sid &&
      ["turn.prepare", "memory.query"].includes(method)), [["turn.prepare", sid]]);
    const prompt = current({agent});
    const prepared = projections.get(sid);
    t.diagnostic(JSON.stringify({session: sid, prompt, items: prepared.public_items, budget: prepared.budget}));
    assert.match(prompt, /委屈（明显）/u);
    assert.doesNotMatch(prompt, /用户在这轮对话里说起了这件事|用哭腔/u);
    return {prompt, prepared};
  }
  await t.test("A — past co-mentioned fact is available before any tool call and can be cited", async () => {
    const {prompt, prepared} = await firstPrompt("recall", question);
    const material = prepared.public_items.map(item => item.text).join("\n");
    assert.match(material, /小狗狗/u);
    assert.match(material, /呼呼/u);
    assert.match(prompt, /呼呼/u);
    assert.ok(prepared.budget.used_tokens > 0 && prepared.budget.used_tokens <= 600);
    assert.ok(prepared.budget.used_items > 0 && prepared.budget.used_items <= 4);
    await append("recall", question, "还有一只小狗狗，叫呼呼。");
    const basis = await client.call("reply.basis", worker, {session: "recall", message: "reply"});
    assert.ok(basis.items.some(item => item.kind === "长期记忆" && item.ref === "names/1" && item.quote === statement));
  });
  await t.test("B — a weather remark keeps unrelated hot items outside verified answers", async () => {
    const {prompt, prepared} = await firstPrompt("weather", "今天天气不错");
    assert.deepEqual(prepared.public_items, []);
    assert.equal(prepared.budget.used_tokens, 0);
    const verified=prompt, background=ephemeralTailContext({prepared});
    assert.ok(Buffer.byteLength(background)<=300);
    assert.doesNotMatch(verified, /咕噜|呼呼|兰花/u);
    assert.match(background, /若未直接回答本轮问题，严禁硬套/u);
    assert.match(background, /咕噜/u);
    assert.match(background, /呼呼/u);
    assert.doesNotMatch(prompt, /兰花/u);
    assert.ok(Buffer.byteLength(prompt, "utf8") <= 600);
  });
});
