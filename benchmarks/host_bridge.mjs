import { createInterface } from "node:readline";
import { runWorker, modelSender } from "../dsh/dist/host/models.js";
import * as ex from "../dsh/dist/host/expression.js";

const io = createInterface({input: process.stdin});
const input = io[Symbol.asyncIterator]();
const read = async () => JSON.parse((await input.next()).value);
const send = obj => process.stdout.write(JSON.stringify(obj) + "\n");

async function ask(packet) {
  send(packet);
  const {result, error} = await read();
  if (error) throw Object.assign(new Error(error.message), error, {validationKind: error.validation_kind});
  return result;
}

async function extract(p) {
  const client = {async call(method, context, payload) {
    if (method === "maintenance.run") return {}; // Real maintenance follows vector synchronization.
    if (method === "job.prepare") {
      if (payload.purpose !== "extract") return {job:null};
      payload = {...payload, source_session_id:p.context.session_id};
    }
    return ask({type:"rpc", method, context, payload});
  }};
  const llm = {listProviders: () => [{id:"bailian"}], async *stream(request) {
    if (request.tools?.length !== 1 || request.tools[0].name !== "return_json_object")
      throw Error("Missing native structured tool declaration");
    const messages = request.messages.map(m => ({role:m.role, content:m.content.map(b => b.text).join("\n")}));
    const r = await ask({type:"model", messages, tools:request.tools});
    if (r.text) yield {type:"text-delta", text:r.text};
    for (const t of r.tool_calls || [])
      yield {type:"block-end", block:{type:"tool-call", name:t.function.name, arguments:t.function.arguments}};
    yield {type:"finish", reason:{kind:r.finish_reason === "length" ? "max-tokens" : r.tool_calls?.length ? "tool-calls" : "stop"}};
  }};
  const sender = modelSender({llm}, {provider:"bailian", model:p.model});
  await runWorker(client, p.context, (job, used) => { used(p.model); return sender(job); }, "auto", {});
  return {};
}

function pack(p) {
  const state = {c:p.context, text:p.question, prepared:p.prepared};
  const first = ex.expressionContext(state, false);
  state.auditQueries = [p.query];
  const more = !ex.hasRecall(p.prepared) || ex.hasRecall(p.query) ? ex.expressionQuery(state, p.query) : "";
  const material = [first, more].filter(Boolean).join("\n");
  const tail = ex.ephemeralTailContext(state);
  if (Buffer.byteLength(material) > 600 || Buffer.byteLength(tail) > 300) throw Error("BYTE_LIMIT");
  // Keep renderer-selected IDs distinct from source cards reconstructed from turn evidence.
  const items = [p.prepared, p.query].flatMap(r => r.public_items ?? []);
  const lines = material.split("\n");
  const renderer_fragments = [];
  for (const [line_index, line] of lines.entries()) {
    const part = /^(用户|助手)(?:（([^）]*)）)?：(.*)$/u.exec(line);
    if (!part) continue;
    const words = part[3].split("（向用户复述：",1)[0].replace(/…$/u,"").trim();
    if (!words) continue;
    const ids = new Set();
    for (const item of items) {
      if (!item.memory_id || item.speaker !== (part[1] === "用户" ? "user" : "assistant")) continue;
      const rawText = String(item.text ?? item.body ?? "").replace(/^〔[^〕]+〕/u,"").replace(/\s+/gu," ").trim();
      if (rawText.includes(words)) ids.add(item.memory_id);
    }
    renderer_fragments.push({line_index,visible:words,possible_card_ids:[...ids]});
  }
  const box_ids = [...new Set(renderer_fragments.filter(f=>f.possible_card_ids.length===1).flatMap(f=>f.possible_card_ids))];
  return {material,tail,box_ids,renderer_fragments};
}

try {
  const packet = await read();
  if (!["pack","extract"].includes(packet.action)) throw Error("Unknown action");
  send({type:"done", result:packet.action === "pack" ? pack(packet) : await extract(packet)});
} catch (error) {
  send({type:"failure", message:error.message});
} finally {
  io.close();
  process.stdin.destroy();
}
