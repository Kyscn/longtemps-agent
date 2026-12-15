import {runEgg, runIsolatedRecall} from "../isolation/api.ts";
import {stageFailure, textContent, WorkerFailure} from "./models.ts";
import {containsSensitiveMaterial,credentialValue} from "./privacy.ts";

export const isEggSession = (id: string) => /^egg[-_]/u.test(id);
const disabled = "彩蛋已关闭，可在插件设置中启用。";
const reopen = "这个彩蛋当前没有开启。请在原聊天输入 /egg，再继续发言。";
const enterNotice = (id: string) => "彩蛋会话 "+id+"\n在「记忆彩蛋」直接聊天，也可以输入 /dream 加台词。输入 /egg exit 返回原聊天。";

export function attachEgg(ctx: any, client: any, {flags,trusted,sender,addCommand,roles,selectEgg,allowEgg,control}: any) {
  const enabled = () => flags().enabled && flags().eggEnabled;
  const replies = new Map<string,Promise<string>>();
  const openings = new Map<string,Promise<any>>();
  const native = new WeakMap<AbortSignal,{sid:string,answer:(sensitive:boolean)=>Promise<string>}>();

  async function openAgent(parent: any, sid: string) {
    let agent = ctx.agents.get(sid);
    if (!agent) {
      let handle;
      try { handle = await ctx.agents.resume({resumeSessionId:sid}); }
      catch { handle = await ctx.agents.create({sessionId:sid,meta:{cwd:parent.session.header.cwd}}); }
      agent = handle.agent;
    }
    const selection=await selectEgg(agent,false,parent);
    agent.model.select({provider:selection.provider,model:selection.model});
    const titles = ctx.get?.("sessionTitle");
    if (titles && !titles.get(agent.session)) titles.rename(agent.session,"记忆彩蛋");
    const workspaces = ctx.get?.("workspaceRegistry")?.list() ?? [];
    const workspace = workspaces.find((item:any) => item.sessionIds.includes(parent.session.id)) ??
      workspaces.find((item:any) => item.path === parent.session.header.cwd);
    if (workspace && !workspace.sessionIds.includes(sid)) await workspace.attachSession(sid);
    return agent;
  }

  function ensureAgent(parent: any, sid: string) {
    if (!isEggSession(sid) || sid === parent.session.id) throw new WorkerFailure("无法定位独立的彩蛋会话。");
    const opening = openings.get(sid);
    if (opening) return opening;
    const ready = openAgent(parent,sid).catch(error=>{throw stageFailure("打开独立彩蛋会话",error);})
      .finally(() => openings.delete(sid));
    openings.set(sid,ready);
    return ready;
  }

  async function route(i: any, action: string) {
    const sid = String(i.agent.session.id);
    const c = trusted(sid,String(i.commandId),isEggSession(sid) ? "egg" : "main",i.agent);
    if(c.audience_context!=="private" || c.local_judgment!=="ok")throw new WorkerFailure("彩蛋需要独处授权。");
    try {
      if(roles && !isEggSession(sid)) await roles.bind(i.agent.session,c.role_id);
      return await client.call("session.egg",c,{action,...(action==="locate" ? {} : {op_id:sid+"/"+i.commandId+"-egg"})});
    } catch (error:any) {
      if (error.code==="denied") throw new WorkerFailure(reopen);
      if (error.code==="conflict") throw new WorkerFailure("当前角色与这段聊天的归属不一致，请切回原角色或新建聊天。");
      throw stageFailure("切换彩蛋会话",error);
    }
  }

  async function speak(agent: any, turn: string, text: string, signal?: AbortSignal, sensitive=false) {
    if (!enabled()) throw new WorkerFailure(disabled);
    signal?.throwIfAborted();
    const sid = String(agent.session.id), ref = sid+"/"+turn;
    const c = trusted(sid,turn,"egg",agent);
    if(credentialValue(text))throw new WorkerFailure("彩蛋不能记录凭证。");
    const revocation=control?.(c.role_id,sid)?.signal;
    if(revocation)signal=signal?AbortSignal.any([signal,revocation]):revocation;
    if(c.audience_context!=="private" || c.local_judgment!=="ok")throw new WorkerFailure("彩蛋需要独处授权。");
    const p = {user_event_ref:ref,user_text:text,recent_public:[]};
    const send = sender(agent,true,signal,{isEgg:true,sensitive:sensitive || containsSensitiveMaterial(text)});
    let stage = "准备彩蛋对话";
    try {
      let prepared = await client.call("turn.prepare",c,p);
      if (prepared.recall_available===true) {
        stage = "读取本轮获准的回忆";
        const {job} = await client.call("recall.prepare",c,{user_event_ref:ref,query:{}});
        if (job) {
          const answer = await runIsolatedRecall(job,send);
          await client.call("recall.complete",c,{op_id:ref+"-recall",job_id:job.job_id,output:answer});
          prepared = await client.call("turn.prepare",c,p);
        }
      }
      stage = "生成彩蛋答复";
      const lookup=async (query:any)=>{
        signal?.throwIfAborted();
        if(!enabled() || roles && c.role_id!==roles.active()) throw new WorkerFailure(reopen);
        const {action,shelf,path,id,offset}=query;
        try {return await client.call("egg.library",c,{user_event_ref:ref,action,shelf,path,id,offset,query:query.query});}
        catch(error:any){if (["invalid_input","not_found"].includes(error.code)) return {documents:[]};throw error;}
      };
      const public_answer = prepared.egg_verified_answer ?? (await runEgg(prepared.egg_job,send,lookup)).public_answer;
      signal?.throwIfAborted();
      if (!enabled() || roles && c.role_id!==roles.active()) throw new WorkerFailure("角色或彩蛋开关已经切换，请返回当前角色的对话。");
      stage = "保存彩蛋对话";
      await client.call("turn.append",c,{...p,assistant_event_ref:ref+"-reply",assistant_text:public_answer,
        op_id:ref+"-append",completed_at:new Date().toISOString()});
      return public_answer;
    } catch (error:any) {
      if (error instanceof WorkerFailure) throw error;
      if (error.code==="denied" && stage!=="读取本轮获准的回忆") throw new WorkerFailure(reopen);
      throw stageFailure(stage,error);
    }
  }

  function reply(agent: any, turn: string, text: string, signal?: AbortSignal, sensitive=false) {
    const sid = String(agent.session.id);
    // Commands and regular messages can overlap in DSH. Each registered user
    // event must finish before another supersedes its authorization to append.
    const previous = replies.get(sid) ?? Promise.resolve();
    const current = previous.catch(()=>{}).then(()=>speak(agent,turn,text,signal,sensitive)).finally(()=>{
      if (replies.get(sid)===current) replies.delete(sid);
    });
    replies.set(sid,current);
    return current;
  }

  addCommand("egg","打开记忆彩蛋，或用 exit 返回原聊天",async (i:any)=>{
    if (!allowEgg(i.agent,i))throw new WorkerFailure("彩蛋需要独处授权。");
    const arg = i.rawInput.trim();
    if (arg && arg!=="exit") throw new WorkerFailure("输入 /egg 进入彩蛋，或输入 /egg exit 返回原聊天。");
    if (!arg && !enabled()) return disabled;
    const target = await route(i,arg ? "exit" : "enter");
    if (arg) return "返回原聊天 "+target.main_session_id+"\n已退出彩蛋。";
    if (!isEggSession(String(i.agent.session.id))) await ensureAgent(i.agent,target.egg_session_id);
    return enterNotice(target.egg_session_id);
  },"留空进入彩蛋，输入 exit 返回原聊天");

  addCommand("dream","向独立彩蛋会话发送台词",async (i:any)=>{
    if (!enabled()) return disabled;
    if (!allowEgg(i.agent,i))throw new WorkerFailure("彩蛋需要独处授权。");
    const text = i.rawInput.trim();
    if (!text) throw new WorkerFailure("请在 /dream 后加上台词，例如 /dream 你好。");
    if (isEggSession(String(i.agent.session.id))) return reply(i.agent,String(i.commandId),text,i.signal);
    const target = await route(i,"locate");
    if (!target.egg_session_id) throw new WorkerFailure(reopen);
    const egg = await ensureAgent(i.agent,target.egg_session_id);
    // Queue a real user bubble on the child. A background slash-command receipt
    // can be folded into an earlier turn when DSH reopens that conversation.
    i.signal?.throwIfAborted();
    egg.followup({id:"dream-"+i.commandId,role:"user",source:{kind:"user"},content:[{type:"text",text}]});
    return enterNotice(target.egg_session_id);
  },"输入要对记忆彩蛋说的话");

  // DSH's regular composer still owns the visible user and assistant bubbles.
  // Only the fresh, service-approved request inside speak() reaches a provider.
  ctx.on("llm/stream",(request:any,next:any)=>{
    if (!isEggSession(String(request.sessionId))) return next();
    const pending = native.get(request.signal);
    return (async function* () {
      if (!pending || pending.sid!==request.sessionId || request.purpose) throw new WorkerFailure(reopen);
      const text = await pending.answer(containsSensitiveMaterial(request.messages));
      yield {type:"block-start",index:0,blockType:"text"};
      yield {type:"text-delta",index:0,text};
      yield {type:"block-end",index:0,block:{type:"text",text}};
      yield {type:"finish",reason:{kind:"stop"}};
    })();
  },{prepend:true});

  return async (event:any,next:any) => {
    if (!enabled()) throw new WorkerFailure(disabled);
    const decision = await next();
    if (decision.kind!=="enter") return decision;
    const messages = event.messages.filter((m:any)=>m.role==="user" && m.source?.kind==="user");
    if (!allowEgg(event.agent,event))throw new WorkerFailure("彩蛋需要独处授权。");
    if (!messages.length) return {kind:"reject"};
    if (messages.some((m:any)=>m.content.some((b:any)=>b.type!=="text")))
      throw new WorkerFailure("彩蛋目前支持文字消息，请用文字发言。");
    const text = messages.map(textContent).join("\n").trim();
    if (!text) throw new WorkerFailure("请输入彩蛋台词。");
    const turn = "r"+event.turn+"/"+messages.at(-1).id;
    let answer: Promise<string> | undefined;
    native.set(event.signal,{sid:String(event.agent.session.id),
      answer:(sensitive)=>answer ??= reply(event.agent,turn,text,event.signal,sensitive)});
    return decision;
  };
}
