import { createHash } from "node:crypto";

const memoryTools = new Set(["persona_query","persona_action"]);

function outputText(value:any):string {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.filter(b=>b?.type==="text" && typeof b.text==="string").map(b=>b.text).join("\n");
  if (!value || typeof value!=="object") return "";
  if (value.type==="text") return outputText(value.text ?? value.value);
  if (value.type==="json") return JSON.stringify(value.value) ?? "";
  if ("content" in value) return outputText(value.content);
  if (value.type==="image" || value.type==="file" || value.type==="audio" || "data" in value && "mimeType" in value) return "";
  return JSON.stringify(value);
}

// DSH's canonical result message can contain only a callId. The assistant's
// tool-call carries its name. Keep both forms inside this one main turn.
export class TurnToolResults {
  names = new Map<string,string>();
  rows = new Map<string,{text:string,source_domain:string}>();

  observe(event:any) {
    const data=event.data ?? {};
    const message=data.message;
    const blocks=Array.isArray(message?.content) ? message.content : [];
    if (event.type==="assistant/message" && message?.role==="assistant") {
      for (const block of blocks) {
        if (block?.type==="tool-call" && block.id && typeof block.name==="string") this.names.set(block.id,block.name);
      }
    }
    const results=blocks.filter((b:any)=>b?.type==="tool-result");
    if (!results.length && (event.type==="tool/result" || event.type==="tool/message" && message?.role==="tool")) {
      results.push(message ?? data);
    }
    for (const [i,result] of results.entries()) {
      const callId=result.callId ?? result.toolCallId ?? message?.toolCallId ?? message?.source?.callId ?? data.callId ?? data.toolCallId;
      const name=this.names.get(callId) ?? result.toolName ?? result.name ?? data.toolName ?? data.name ??
        (typeof data.tool==="string" ? data.tool : data.tool?.name);
      if (typeof name!=="string" || !name || memoryTools.has(name)) continue;
      const text=outputText(result.output ?? result.result ?? result.content ?? result.text);
      if (!text) continue;
      const identity=callId ?? [message?.id ?? event.seq ?? text,i,name];
      const key=createHash("sha256").update(JSON.stringify(identity)).digest("hex");
      this.rows.set(key,{text,source_domain:/web|search|fetch|browse|http|url|crawl/i.test(name) ? "external_web" : "tool_output"});
    }
  }
}
