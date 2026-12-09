// Isolated DSH profile. No Agent, Session, tools, workspace content or chat log
// is passed to llm. The installed provider manages its own account credential.
import { readFileSync, writeFileSync } from "node:fs";

export const name = "persona-evaluation-model";
export const inject = ["llm", "deepseekAccount"];

export function apply(ctx) {
  setTimeout(async () => {
    const request = JSON.parse(readFileSync(process.env.T09_INPUT, "utf8"));
    const start = performance.now();
    try {
      const route = {provider: request.provider, model: request.model};
      const system = request.messages.filter(m => m.role === "system").map(m => m.content).join("\n\n");
      const messages = request.messages.filter(m => m.role !== "system").map((m, i) => ({
        role: m.role, content: [{type: "text", text: m.content}], id: "fiction-" + i,
        source: {kind: "t09-fiction"}, timestamp: Date.now(),
      }));
      const signal = AbortSignal.timeout(90000);
      const call = await ctx.llm.prepareCall({...route, maxTokens: request.max_tokens}, signal);
      const options = {...call.config, messages, system, tools: [], signal, purpose: "t09-evaluation"};
      let text = "", usage = null, first = null, finish;
      for await (const chunk of call.stream(options)) {
        if (chunk.type === "usage") usage = chunk.usage;
        if (chunk.type === "finish") finish = chunk.reason;
        if (chunk.type === "text-delta" && chunk.text) {
          if (first === null) first = performance.now() - start;
          text += chunk.text;
        }
      }
      if (!["stop", "max-tokens"].includes(finish?.kind)) {
        const error = new Error("INCOMPLETE_RESPONSE");
        error.code = "INCOMPLETE_" + (finish?.failure?.code || finish?.kind || "NO_FINISH");
        throw error;
      }
      writeFileSync(process.env.T09_OUTPUT, JSON.stringify({text, model: route.model, provider: route.provider,
        finish, elapsed_ms: performance.now() - start, first_token_ms: first, usage: usage && {
          prompt_tokens: usage.inputTokens + (usage.cacheReadTokens || 0) + (usage.cacheWriteTokens || 0),
          uncached_prompt_tokens: usage.inputTokens, cache_read_tokens: usage.cacheReadTokens,
          cache_write_tokens: usage.cacheWriteTokens, completion_tokens: usage.outputTokens,
          total_tokens: usage.totalTokens, reasoning_tokens: usage.reasoningTokens,
        }}));
    } catch (error) {
      // Provider messages may contain request data. Retain only a stable code.
      const known = ["fetch failed","aborted","not found","no model","sign in","timed out","unknown model",
        "no provider","no adapter","unavailable","invalid","network","did not offer","model listing"]
        .find(fragment => String(error.message).toLowerCase().includes(fragment));
      const code = String(error.code || error.cause?.code || known?.replaceAll(" ", "_") || error.name || "DSH_ERROR");
      const location = String(error.stack).split("\n").slice(1, 4).map(line =>
        line.match(/(?:[\w-]+\/lib\/[\w.-]+\.js|service_dsh\.mjs):\d+:\d+/)?.[0]).filter(Boolean);
      writeFileSync(process.env.T09_OUTPUT, JSON.stringify({error: /^[\w-]{1,80}$/.test(code) ? code : "DSH_ERROR", location}));
    }
    process.exit(0);
  }, 50);
}
