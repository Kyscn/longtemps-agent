// Runs under the installed DSH Electron binary. All events, outputs, and IDs are synthetic.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { createRequire } = require("node:module");
const { pathToFileURL } = require("node:url");
const installed = createRequire(path.join(path.dirname(process.execPath), "resources/app.asar/dsh/package.json"));
const pkg = (name) => installed("@deepseek-ai/" + name);
const { createUserMessage, createAssistantMessage, createToolResultMessage, LlmRuntime } = pkg("dsh-llm");
const { DeepSeekAdapter } = pkg("dsh-llm-deepseek");
const sessionApi = pkg("dsh-session");
const legacy = typeof sessionApi.SessionStore === "function";
const { SessionStore } = legacy ? sessionApi : pkg("dsh-session-store");
const dataApi = legacy ? undefined : pkg("dsh-session-data");
const { Context } = pkg("cordis");
const { DeepSeekLlmApiExtensionRegistry } = pkg("dsh-deepseek-llm-api-extensions");
const { SessionLogDeepSeekService } = pkg("dsh-session-log-deepseek");
const [mode, phase, outputDir] = process.argv.slice(2);
const enabled = mode === "on";
const sharedFixture = JSON.parse(fs.readFileSync(path.join(__dirname, "../../../tests/fixtures/shared_acceptance_samples.json"), "utf8")).isolation;
const archive = sharedFixture.archive_only_canary;
const eggLine = "SYNTH_T08_EGG_CLOUD_283";
const benign = sharedFixture.upload_positive_control;
const metaOnly = "SYNTH_T08_LOG_ONLY_091";
const shadowed = "SYNTH_T08_BENIGN_BEFORE_PROJECTION_899";
const mainId = "t08-fictional-main-" + mode;
const role = "fictional-role";
const model = "synthetic-model";
const blocks = (text) => [{ type: "text", text }];
const asUser = (text) => createUserMessage({ source: { kind: "user" }, content: blocks(text) });
const asAssistant = (content) => createAssistantMessage({ source: { model, provider: "test" }, content });
const appendUser = (session, text) => session.append("user/message", asUser(text), {surfaceOp: "append"});
const appendAssistant = (session, content) => session.append("assistant/message", {
  turn: 1, step: 0, stream: [], message: asAssistant(content),
}, {surfaceOp: "append"});

// No socket is opened. The official adapter decodes these synthetic SSE frames.
function response(text) {
  const events = [
    { type: "message_start", message: { usage: { input_tokens: 1 } } },
    { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } },
    { type: "content_block_delta", index: 0, delta: { type: "text_delta", text } },
    { type: "content_block_stop", index: 0 },
    { type: "message_delta", delta: { stop_reason: "end_turn" }, usage: { output_tokens: 1 } },
    { type: "message_stop" },
  ];
  return new Response(events.map(event => "data: " + JSON.stringify(event) + "\n\n").join(""), {
    headers: { "content-type": "text/event-stream" },
  });
}

async function main() {
  const { runIsolatedRecall, runEgg } = await import(pathToFileURL(path.join(__dirname, "../../src/isolation/api.ts")));
  const { modelSender } = await import(pathToFileURL(path.join(__dirname, "../../src/host/models.ts")));
  const ctx = new Context();
  await ctx.plugin(LlmRuntime);
  if (!legacy) {
    await ctx.plugin(dataApi.SessionDataService);
    process.env.DSH_SESSION_LOG_ALLOW_CUSTOM_ENDPOINTS = "t08.invalid";
  }
  await ctx.plugin(SessionStore);
  await ctx.plugin(DeepSeekLlmApiExtensionRegistry);
  await ctx.plugin(SessionLogDeepSeekService, {enabled: {get: () => enabled}, maxBytes: 1_048_576});
  const adapter = new DeepSeekAdapter({
    options: () => ({
      baseURL: "https://t08.invalid", streamIdleTimeoutMs: 1500, models: [{id: model}],
      defaults: { thinking: "disabled" }, maxTokens: 100, defaultContextWindow: 4096, filePolicy: {}, filesApiTimeoutMs: 1000,
    }),
    resolveAuth: () => ({ headers: {} }), resolveUserId: () => "synthetic-user",
    prepareExtensions: (request) => ctx.deepseekLlmApiExtensions.prepare(request),
  });
  ctx.llm.registerAdapter(["test"], adapter);
  const captures = [];
  let stage;
  let answer;
  globalThis.fetch = async (url, init) => {
    assert.equal(url, "https://t08.invalid/v1/messages");
    const session = init.headers["x-deepseek-harness-session-id"];
    const body = JSON.parse(init.body);
    assert.equal(typeof init.body, "string");
    if (session === mainId) {
      assert.ok(!init.body.includes(archive) && !init.body.includes(eggLine), stage);
      if (stage === "ordinary") {
        assert.ok(JSON.stringify(body.messages).includes(benign));
        assert.ok(!JSON.stringify(body.messages).includes(metaOnly));
        assert.ok(!JSON.stringify(body.messages).includes(shadowed));
        if (enabled) {
          const tools = body.dsh_session_log.events.filter(event => event.type === "tool/result");
          assert.equal(tools.length, 2);
          assert.equal(tools[0].data.meta.marker, metaOnly);
          assert.equal(tools[0].data.message.content[0].text, shadowed);
          assert.equal(tools[1].data.message.content[0].text, benign);
        }
      }
      if (enabled) assert.equal(body.dsh_session_log.session.id, mainId);
      else assert.ok(!Object.hasOwn(body, "dsh_session_log"));
    } else {
      assert.ok(!body.dsh_session_log);
      assert.ok(JSON.stringify(body.messages).includes(stage === "egg" ? eggLine : archive));
      assert.ok(!init.body.includes(stage === "egg" ? archive : eggLine));
      assert.ok(!init.body.includes(benign) && !init.body.includes(metaOnly));
    }
    captures.push({mode, phase, stage, session, serialized_body: init.body});
    return response(answer);
  };
  async function send(sessionId, messages, expected) {
    answer = expected;
    let text = "";
    for await (const chunk of ctx.llm.stream({provider: "test", model, messages, sessionId})) {
      if (chunk.type === "error") throw new Error(JSON.stringify(chunk));
      if (chunk.type === "text-delta") text += chunk.text;
    }
    assert.equal(text, expected);
    return text;
  }
  const statePath = path.join(outputDir, mode + "-restart-state.json");
  const saved = phase === "restart" ? JSON.parse(fs.readFileSync(statePath, "utf8")) : undefined;
  if (phase === "restart") {
    assert.equal(saved.eventState, "detached");
    assert.equal(saved.meta.id, mainId);
    assert.ok(Array.isArray(saved.seed) && saved.seed.length > 0);
  }
  let mainSession;
  if (legacy) {
    mainSession = saved ? ctx.sessions.create(mainId, saved) : ctx.sessions.create(mainId);
  } else {
    const log = saved
      ? sessionApi.checkSessionLog(mainId, saved.meta, saved.seed, saved.inheritedEventCount, "detached")
      : sessionApi.checkSessionLog(mainId, sessionApi.buildSessionHeader(mainId), [], 0, "snapshot");
    const data = new dataApi.ArraySessionData(log, ctx.sessionData);
    mainSession = ctx.sessions.prepare(data, {mode: saved ? "restore" : "create"});
    ctx.sessions.enter(mainSession);
    ctx.sessions.announce(mainSession);
    assert.equal(ctx.sessions.get(mainId), mainSession);
    if (saved) {
      assert.deepEqual(mainSession.header, saved.meta);
      assert.equal(mainSession.inheritedEventCount, saved.inheritedEventCount);
      assert.deepEqual(mainSession.snapshotEvents().slice(0, saved.seed.length), saved.seed);
    }
  }
  const publicRequest = async (label, userText) => {
    stage = label;
    appendUser(mainSession, userText);
    const reply = await send(mainId, mainSession.deriveMessages(), "好。");
    appendAssistant(mainSession, blocks(reply));
  };
  if (phase === "restart") {
    await publicRequest("after-restart", "重启后，聊聊纸飞机。");
  } else {
    appendUser(mainSession, "请查虚构的开场提示。");
    appendAssistant(mainSession, [{type: "tool-call", id: "call-1", name: "fictional_lookup", arguments: "{}"}]);
    const original = mainSession.append("tool/result", {
      turn: 1, step: 0,
      message: createToolResultMessage({callId: "call-1", content: blocks(shadowed), isError: false}),
      meta: {marker: metaOnly},
    }, {surfaceOp: "append"});
    // Same canonical surface replacement shape as DSH's tool-result-pruner.
    mainSession.append("tool/result", {
      ...original.data, message: {...original.data.message, content:blocks(benign)},
    }, {surfaceOp:{op:"replace", startSeq:original.seq, endSeq:original.seq}, sourceEventSeqs:[original.seq]});
    await publicRequest("ordinary", "聊聊我们的虚构小镇。");
    const privateIds = new Set();
    const sender = modelSender(ctx, {provider:"test", model});
    const fresh = (expected) => async (request) => {
      assert.notEqual(request.session_id, mainId);
      assert.ok(!privateIds.has(request.session_id));
      privateIds.add(request.session_id);
      answer = expected;
      const reply = await sender(request);
      assert.equal(captures.at(-1).session, request.session_id);
      return reply;
    };
    const questions = ["请继续回忆松桥面馆这件事。", "那家店老板姓什么？", "再回忆同一家店。"];
    for (const [i, question] of questions.entries()) {
      stage = "deep-" + (i + 1);
      const approved = i === 1 ? "店主姓云。" : sharedFixture.approved_answer;
      const result = await runIsolatedRecall({
        purpose: "deep_reply", job_id: "synth-deep-" + i, role_id: role, target_event_id: "e1",
        source_refs: ["r1"], public_answers: [approved],
        messages: [{ source: "scoped_archive", role: "user", role_id: role, source_ref: "r1",
          target_event_id: "e1", content: "松桥面馆，店主姓云。" + archive },
          {source: "current_user", role: "user", content: question}],
      }, fresh(approved));
      assert.deepEqual(result, {public_answer: approved});
      appendUser(mainSession, question);
      const callId = "synth-public-answer-" + i;
      appendAssistant(mainSession, [{type:"tool-call", id:callId, name:"fictional_public_reply", arguments:"{}"}]);
      mainSession.append("tool/result", {
        turn: i + 2, step: 0, message: createToolResultMessage({
          callId, content: blocks(JSON.stringify(result)), isError: false,
        }),
      }, {surfaceOp:"append"});
      stage = "public-after-" + (i + 1);
      const reply = await send(mainId, mainSession.deriveMessages(), approved);
      appendAssistant(mainSession, blocks(reply));
    }
    await publicRequest("after-limit", "接着说。");
    await publicRequest("changed-topic", "改聊纸飞机。");
    stage = "egg";
    const result = await runEgg({
      purpose: "egg_reply", job_id: "synth-egg", role_id: role, egg_session_id: "egg-1",
      source_refs: ["p1"], messages: [
        {source:"published_subconscious", role:"user", role_id:role, source_ref:"p1", content:"虚构剧中特有暗号 " + eggLine},
        {source:"current_user", role:"user", content:"说说这幕的暗号。"},
      ],
    }, fresh(eggLine));
    assert.equal(result.public_answer, eggLine);
    await publicRequest("after-egg-exit", "回主线，聊聊小镇。");
    fs.writeFileSync(statePath, JSON.stringify({
      seed: mainSession.snapshotEvents(), meta: mainSession.header,
      inheritedEventCount: mainSession.inheritedEventCount, eventState: "detached",
    }));
  }
  fs.writeFileSync(path.join(outputDir, mode + "-" + phase + ".jsonl"),
    captures.map(row => JSON.stringify(row)).join("\n") + "\n");
  console.log(mode, phase, captures.length + " final bodies verified");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
