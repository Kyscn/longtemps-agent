// Test-only DSH plugin. Dispatch the registered synthetic job instead of a front-end turn.
import { readFileSync, writeFileSync } from "node:fs";
import { modelSender } from "../../dsh/dist/host/models.js";

export const name = "t03-worker-replay";
export const inject = ["llm"];

export function apply(ctx) {
  ctx.on("agent/pre-step", async ({agent}) => {
    const job = JSON.parse(readFileSync(process.env.T03_SYNTHETIC_JOB, "utf8"));
    const model = agent.model.current();
    const report = {provider:model?.provider, model:model?.model};
    const originalFetch = globalThis.fetch;
    if (process.env.T03_LOOPBACK_KEY === "fixture-local-only") {
      globalThis.fetch = async (...args) => {
        const host = new URL(String(args[0])).hostname;
        if (!["localhost", "127.0.0.1", "[::1]"].includes(host)) throw new Error("loopback only");
        report.sent_loopback = true;
        try { return await originalFetch(...args); }
        catch (err) { report.socket_error = err?.cause?.code ?? "fetch_failed"; throw err; }
      };
    }
    const observed = {llm:{async *stream(input) {
      for await (const chunk of ctx.llm.stream(input)) {
        if (process.env.T03_LOOPBACK_KEY === "fixture-local-only") {
          report.frame_types ??= [];
          report.frame_types.push([chunk.type, chunk.reason]);
        }
        if (chunk.type === "error") {
          report.chunk_error_code = String(chunk.error?.code ?? chunk.code ?? "unknown");
          if (process.env.T03_LOOPBACK_KEY === "fixture-local-only")
            report.loopback_error = String(chunk.error?.message ?? chunk.message ?? chunk.error ?? "").slice(0,350);
        }
        yield chunk;
      }
    }}};
    try {
      report.reply = await modelSender(observed, model, m => {report.metric = m;})(job);
    } catch (error) {
      const details = String(error);
      const category = details.match(/ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ETIMEDOUT|fetch failed|timed out|timeout|401|403|429|unauthenticated|not authenticated|没有返回文本|credentials?/i);
      report.error = category?.[0] ?? "model_request_failed";
    } finally {
      globalThis.fetch = originalFetch;
    }
    writeFileSync(process.env.T03_TEST_RESULT, JSON.stringify(report), "utf8");
    throw new Error("T03 worker-only replay finished");
  });
}
