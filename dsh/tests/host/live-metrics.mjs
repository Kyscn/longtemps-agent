import {appendFileSync} from "node:fs";
export const name="synthetic-wire-metrics";
export function apply(ctx) {
 const original=globalThis.fetch;
 globalThis.fetch=function(url,options) {
   const path=new URL(url?.url ?? String(url)).pathname;
   if(path.endsWith("/messages") && options?.method==="POST" && typeof options.body==="string") {
     const body=JSON.parse(options.body);
     const system = JSON.stringify(body.system ?? "");
     const row={nickname_in_request:options.body.includes("小松"),manual_example_in_request:options.body.includes("手算例子"),
       tool_names:(body.tools??[]).map(t=>t.name),session_log_present:Object.hasOwn(body,"dsh_session_log"),
       character_in_system:system.includes("沈棠"),stock_coder_in_system:system.includes("You are a coding agent"),
       acting_direction_in_system:system.includes("角色扮演对话")};
     appendFileSync(process.env.PERSONA_TEST_WIRE,JSON.stringify(row)+"\n");
   }
   return original.call(this,url,options);
 };
 ctx.on("dispose",()=>{globalThis.fetch=original;});
}
