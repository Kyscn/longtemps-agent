import { appendFileSync } from "node:fs";
import { MemoryClient } from "../../dist/host/client.js";
export const name="persona-dsh-synthetic-commands";
export const inject=["agents","commands"];
// This test plugin is mounted only in a dedicated temporary headless profile.
export function apply(ctx) {
  let running,owner;
  const log=(kind,out)=>appendFileSync(process.env.PERSONA_TEST_STEPS,JSON.stringify({kind,out})+"\n");
  log("registered",true);
  const original=MemoryClient.prototype.call;
  MemoryClient.prototype.call=async function(method,c,p) {
    try {
      const r=await original.call(this,method,c,p);
      if (method==="job.complete") log("worker_commit",{result:r,output:p.output});
      return r;
    } catch(e) {
      if (method==="job.complete") log("worker_rejected",{code:e.code,output:p.output});
      throw e;
    }
  };
  ctx.on("dispose",()=>{MemoryClient.prototype.call=original;});
  ctx.on("session/flush", session=>{
    if(running) return session.id===owner ? running : undefined;
    if(!session.snapshotEvents().some(e=>e.type==="turn/end" && e.data.reason.kind==="completed")) return;
    owner=session.id;
    running=drive(session);
    return running;
  });
  async function drive(session) {
    await new Promise(resolve=>setImmediate(resolve));
    const main=ctx.agents.get(session.id); log("live_agent",Boolean(main)); if(!main)return;
    const invoke=async(agent,line)=> (await ctx.commands.execute(agent,line,[],AbortSignal.timeout(120000)))?.result;
    if(process.env.PERSONA_TEST_LIBRARY==="1"){
      const route=await invoke(main,"/egg");
      const id=route?.text?.match(/egg-[a-z0-9]+/i)?.[0],egg=ctx.agents.get(id);
      if(!egg)throw Error("No independent library session");
      for(const [kind,text] of [
        ["name","我该怎么称呼你？"],["character","云岚的角色设定怎么样？谈谈你的感受。"],
        ["conversation","我刚刚在「橙湾」项目和云岚聊了什么，票根放哪儿了？"]]){
        log("library-"+kind,await invoke(egg,"/dream "+text));
      }
      log("egg_exit",await invoke(main,"/egg exit"));return;
    }
    const remember=await invoke(main,"/remember"); log("manual", remember);
    const enter=await invoke(main,"/egg"); log("egg_enter",enter);
    const eggId=enter?.text?.match(/egg-[a-z0-9]+/i)?.[0];
    if(eggId && ctx.agents.get(eggId)) log("egg_reply",await invoke(ctx.agents.get(eggId),"/dream 我在想象中的庭院里看见一片蓝叶子。你看见了什么？"));
    log("egg_exit",await invoke(main,"/egg exit"));
  }
}
