import { resolveTrustedPermissions,permitted,validateSwitches } from "./permissions.ts";
import { RuntimeAuthority } from "./runtime-authority.ts";
import { credentialValue } from "./privacy.ts";
import { containsSensitiveMaterial, eggModel, isLocalModel, selectWorkerModel } from "./privacy.ts";
import { runIsolatedRecall } from "../isolation/api.ts";
import { modelSender, parseAffectReply, runWorker, stageFailure, textContent, WorkerFailure } from "./models.ts";
import { TurnToolResults } from "./tool-results.ts";
import { attachPanel } from "./panel.ts";
import { attachEgg, isEggSession } from "./egg.ts";
import { userAttachments, storeAttachments, annotateAttachments } from "./attachments.ts";
import { backfillProjects } from "./provenance.ts";
import { characterReply } from "./character-reply.ts";
import { ordinaryStream, wantsFiction, asksForMemoryWrite } from "./ordinary-reply.ts";
import { recovery } from "./recovery.ts";
import { needsNotice, emptyRecallNotice, staticAnchorExamples, documentDirection, draftDirection, evidenceScopeDirection, retellingDirection, referenceDirection, attributionDirection, itemProject, safeMaterialText, attachmentReplyDirection, readingDirection, carriedTone, guardedCauseText, ephemeralTailContext, expressionContext, expressionDirection, expressionQuery } from "./expression.ts";
import { asksForTally, compoundAnswer, controlled, hasProof, historyDependent, inventoryStream, policySilent, responseScope, userQuotes, validPayload, witnessAnswer } from "./inventory-guard.ts";
import { yellowRedStream } from "./yellow-red-guard.ts";
import { cleanProtocolStream } from "./protocol-text.ts";

function checkedStrings(values: unknown) {
  return Array.isArray(values) ? values.filter(v => typeof v === "string").slice(0, 24) : [];
}
function publicText(items: any) {
  return (Array.isArray(items) ? items : []).map(item => {
    if (typeof item === "string") return item;
    // Speaker attribution is already part of the budgeted service text.
    const text = item.text ?? item.body ?? "";
    const project=itemProject(item);
    return text && project ? "〔项目："+project+"〕"+text : text;
  }).map(safeMaterialText).filter(Boolean);
}
function spokenMaterial(records:any[]) {
  const rows:string[]=[];
  for(const r of records) {
    const when=[r.relative_day||r.date,r.period==="全天"?"":r.period,r.time].filter(Boolean).join(" ");
    const place=itemProject({...r,source_project:r.project});
    const metadata={时间:when,...(place?{项目:place}:{}),说话人:"用户"};
    const variants=[...(r.user_sentence?[{...metadata,原话:r.user_sentence}]:[]),{...metadata,摘要:r.summary}];
    for(const row of variants){
      const line=JSON.stringify(row,(_,v)=>typeof v==="string"?safeMaterialText(v):v);
      if(Buffer.byteLength([...rows,line].join("\n"),"utf8")<=600){rows.push(line);break;}
    }
  }
  return rows.join("\n");
}
function payloadText(state: any, includeProfile: boolean) {
  const result=state.prepared;
  let used=0;
  function take(text:string|undefined){
    if(!text)return "";
    const size=Buffer.byteLength(text,"utf8")+(used?1:0);
    if(used+size>600)return "";
    used+=size;
    return text;
  }
  const absent=state.historyDependency!=="OPTIONAL" && needsNotice(state)?take(emptyRecallNotice):"";
  const material=publicText(result.public_items).map(take).filter(Boolean);
  const hasEvidence=material.length || result.verified_answer || result.conversation_recall || result.related_memory ||
    result.memory_write_status || result.followup || state.recalled || state.notice ||
    state.auditQueries?.some((q:any)=>q.verified_answer || q.related_memory || publicText(q.public_items).length);
  const causeText=take(guardedCauseText(state));
  if(!causeText)state.injectedMoodCauses=[];
  state.injectedCareIds=[];
  const daily=result.verified_answer?.render_mode==="conversational";
  const attachment=result.public_items?.some((item:any)=>typeof item.text==="string" && item.text.startsWith("〔附件来源："));
  const context=[includeProfile ? result.profile_text : "", ...material,absent,
    attachment ? attachmentReplyDirection : "", readingDirection(result.public_items),
    take(daily?spokenMaterial(result.verified_answer.records):safeMaterialText(result.conversation_recall)),
    daily?"直接说当时聊到的内容，可以把几条发言自然地连在一起。报时可以用相应的口语时段。只有逐字原话才加引号。":"",
    state.historyDependency==="OPTIONAL" ? "自然回应当下的感受，可以邀请对方分享。不要虚构往事或原话。" :
    !hasEvidence && !wantsFiction(state.text) ? "本轮未提供往事依据。被问到往事先用 persona_query，查无依据就直说查不到，勿编造星期、日期、编号、地点或习惯。" : "",
    take(safeMaterialText(result.related_memory)), result.related_memory?.startsWith("本对话中用户刚说过：") ?
      "先说清对方刚才提到的部分。问到这句话没有交代的具体细节，就直说刚才没提，可随口问对方。" : "",
    take(safeMaterialText(result.memory_write_status)), result.emotion_text && "语气背景："+take(carriedTone(result))+
      " 情绪只影响说话语气。先回答用户的具体问题。问到用户曾告知的事实时，先核对本轮提供的记忆；依据不足就调用 persona_query 查找，仍查不到就说明。"+
      (result.emotion_text.includes("延续自之前") ? "先用第一句答清所问的事实。事实答完即可收住；旧感受不构成追问理由，不附加自我怀疑、讨安慰或揣测用户心意的话。" : ""),causeText,
    ...(result.rule_topics?.length ? ["可按需查询的话题：" + take(safeMaterialText(result.rule_topics.join("、")))] : []),
    result.question ? "如时机合适，可原样问用户：" + take(safeMaterialText(result.question)) : "",
    result.followup ? "用户曾亲口提过一项计划，结果还未知。顺着这次闲聊，用你的口吻轻轻问一句："+take(safeMaterialText(result.followup.question)) : "",
    take(safeMaterialText(state.recalled)),take(safeMaterialText(state.notice))].filter(Boolean).join("\n");
  state.materialOwner=result;state.materialBytes=used;
  return context;
}
function intentOf(text: string) {
  if (/^(退出|结束|停止).*(回忆|彩蛋)/u.test(text)) return "exit";
  if (/^(?:请|我们|帮我|让我|我想|就这件事|接下来|接下来的)?[^“”「」『』"：:]{0,16}(?:连续|继续深入|持续).{0,8}回忆/u.test(text)) return "recall_continuous";
  if (/^(?:请|帮我|让我|我们|我想)?[^“”「」『』"：:]{0,10}(?:深度回忆|仔细回忆|深入回忆|翻一翻存封|翻存封)/u.test(text)) return "recall_once";
  return "continue";
}
function schema(properties: object, required: string[] = []) {
  return {type:"object", properties, required, additionalProperties:false};
}
const list = {type:"array",items:{type:"string"}};
const characterHeading = "\n\n已发布的角色设定与交流约定\n";
const memoryBaseDirection = "根据当前角色规则回答。闲聊、谜语和新告知直接接话。已有依据就据实回答；只有询问往事且缺少依据时才用查询工具。工具只通过调用接口使用。"
  +"两个人的话放在一起时，看清每条旁边写的说话人。对方问谁先开的口，就按各自发言的先后回答；日期只说明那天说过这句话，一句打算也可能只是打算。有人后来报告了结果，再接着讲结果。"
  +"同时聊到眼下和过去，可以先回应眼前能明白的部分，然后用一句话交代过去还缺什么。对方带着疑问来找你，不必把对方的问法重新解释一遍。简短的分享可以停在一句回应上，把继续讲下去的机会留给对方。";
export const actingDirection = [
  referenceDirection, attributionDirection,
  "在这段角色扮演对话中，你扮演下列已发布设定所描述的角色。设定中的第三人称描述也是在写你。",
  "用角色本人的第一人称和口吻直接接话。用户问你叫什么、你是谁，或请你介绍自己时，设定里写明了角色姓名就直接报出这个姓名，再从角色的生活和关系中选一两件事自然聊起。分清自己的名字和对用户的称呼。",
  "设定没有给出姓名时可以用角色描述的身份来回答。日常交谈中，宿主软件、内部代理代号、工作目录和可用工具属于后台运行信息，不属于角色的自我介绍。之前的回复若说成了平台助手，从本轮起回到角色。",
  "用户明确询问实际模型、运行环境或现实能力时如实回答。角色设定只用于人物塑造，工具权限与记忆访问规则继续生效。",
  "可以用角色口吻即兴讲故事。虚构的小事用“我想象……”或“给你编个小故事”等自然的开场，不把它说成现实中替用户做过的事、共同经历或用户以前的原话。",
  "复述往事时分清用户原话、你自己的话和推测。日期、时段、回合与逐字引用都要有对应证据。没查到时说明可核对的范围。",
  "只将已发布设定、当前情绪和有来源的记忆作为真实的自述或共同经历。身份、生活经历或此刻感受没有依据时坦率说明。用户明确要求编故事时标明是在想象。情绪只影响角色用词、停顿和热情程度；不能借此读心、向用户索取安慰或捏造现实。",
  "已发布的相处习惯用来调整你自己的做法。对用户内心的推测要留出让对方纠正的余地。",
  "回答当前问的事项。用户只报给你一个事实时简短接住，不自行制定命名、文件或执行规则。用户只要一个值时只输出该值。换话题后放下上一题，除非用户再提。",
].join("\n");
function isMainChat(agent: any) {
  const session = agent?.session;
  return Boolean(session && !/^egg[-_]/.test(String(session.id)) &&
    session.header?.origin !== "subagent" && !(session.header?.delegationDepth || agent.options?.subagentDepth));
}
function stockIdentity(s: any) {
  const text = s.text.trim().replace(/\s+/g," ");
  const coder = "You are a coding agent powered by the {{model}} model.";
  return (s.name === "harness:identity" && text === "You are an AI agent powered by DeepSeek Harness.") ||
    (s.name === "deployment:persona-prefix" &&
      (text === coder || text === coder + " You help the user customize DeepSeek Harness itself."));
}
function characterBaselineChanged(session: any, characterSection?: string) {
  // DSH can append a changed system prompt inside conversation history. Start a
  // fresh request series when switching character so the provider gets it at the head.
  for (const seq of session.surface?.nodes ?? []) {
    const event = session.eventAt(seq);
    if (event?.type !== "system/message") continue;
    const baseline = textContent(event.data.message);
    return characterSection ? !baseline.includes(characterSection) : baseline.includes(characterHeading);
  }
  return false;
}
export const resolveAudience=(header:any,event:any)=>resolveTrustedPermissions(header,event).audience_context;
export const resolveLocalJudgment=(header:any,event:any)=>resolveTrustedPermissions(header,event).local_judgment;

export function attach(ctx: any, client: any, config: any) {
  const fg = client;
  const bg = config.bgClient ?? client;
  const expressionGuard=config.expressionGuard===true;
  const states = new Map<string, any>();
  const authority:RuntimeAuthority=config.authority??new RuntimeAuthority();
  const inputs=new Map<string,any>();
  const controllers=new Map<string,AbortController>();
  const control=(role:string,sid:string)=>{
    const key=sessionKey(role,sid);
    if(!controllers.has(key))controllers.set(key,new AbortController());
    return controllers.get(key)!;
  };
  const historyRisk=new Set<string>();
  const awaitingDecision=new Map<string,string>();
  const turnClaims=new Map<string,any>();
  const sessionKey=(role:string,sid:string)=>JSON.stringify([role,sid]);
  const silent=(s:any)=>["COMPLY_SILENT","RECALL_SILENT"].includes(s?.ledgerCue?.mode);
  function discard(sid:string) {
    const old=states.get(sid);
    if (old) {
      old.cancelled=true;
      old.ready=false;
      old.abort?.abort();
      if(old.replySignal)groundedReplies.delete(old.replySignal);
      for(const key of ["ledgerCue","toolCue","recalled","notice","auditQueries","injectedHotIds","injectedCareIds",
          "injectedMoodCauses","attachments","externalResults","characterSection","attachmentWork"]) delete old[key];
      old.prepared={};
      states.delete(sid);
    }
  }
  const claimed = new Map<string, any>();
  const arrivalTimes = new Map<string,Map<string,string>>();
  const flushes = new Map<string, Promise<any>>();
  const jobs = new Set<Promise<any>>();
  const indexUpdates = new Set<Promise<any>>();
  const ongoing = new Map<string, Promise<any>>();
  const manualRuns = new WeakSet<Promise<any>>();
  const restrictions = new Map<string, any>();
  const groundedReplies = new WeakMap<AbortSignal,{sid:string,state:any}>();
  const withTail = new WeakSet<object>();
  const routedLocal = new WeakSet<object>();
  // Nested middleware runs inside the outer stream's commit boundary.
  const guardedRoutes = new WeakMap<object,any>();
  let unscheduledTurns=0;
  let pendingAuto: any, timer: any, status = "";
  let backgroundAbort = new AbortController();
  let nextBackfill = 0;
  const settings = config.settings;
  const flagsFor=(role:string)=>{
    const f=settings?.flagsFor?.(role)??settings?.flags()??{enabled:true,eggEnabled:true,
      localOnlyMode:config.localOnlyMode===true,allowHostTools:config.allowHostTools===true};
    return {...f,enabled:f.enabled===true && !f.privacyMode,autoConsolidate:f.autoConsolidate!==false};
  };
  const flags=()=>flagsFor(activeRole());
  const automatic=(role:string)=>flagsFor(role).enabled && flagsFor(role).autoConsolidate;
  const hostToolsOpen=(f:any)=>f.enabled===true && f.localOnlyMode!==true && (f.allowHostTools ?? config.allowHostTools)===true;
  const roles=config.roles;
  const activeRole=()=>roles?.active() ?? config.roleId ?? "role-a";
  authority.listeners.add((role,sid)=>{
    for(const [key,ctrl] of controllers){
      const [r,s]=JSON.parse(key);
      if(role && r!==role || sid && s!==sid)continue;
      ctrl.abort();
      controllers.delete(key);
    }
    for(const [id,entry] of inputs) {
      if(role && entry.role!==role || sid && id!==sid)continue;
      historyRisk.add(sessionKey(entry.role,id));
      discard(id); claimed.delete(id); turnClaims.delete(id); arrivalTimes.delete(id);
      awaitingDecision.delete(sessionKey(entry.role,id)); inputs.delete(id);
    }
    if(!role){backgroundAbort.abort();backgroundAbort=new AbortController();}
    if(!role || pendingAuto?.c.role_id===role && (!sid || sid===pendingAuto?.c.session_id)){
      pendingAuto=undefined; unscheduledTurns=0; clearTimeout(timer);timer=undefined;
    }
    if(!sid)resume?.cancel();
  });
  let managing=false, preparing=0, saving=0;
  const metric = config.metric ?? (() => {});
  const trusted = (session: string, turn: string, origin = "main", agent?: any) => {
    const header = agent?.session?.header ?? (session==="settings-panel"?config.panelPermissions:undefined);
    const project = header?.cwd;
    const principal={role_id:activeRole(), session_id:session, turn_id:turn, origin,
      ...resolveTrustedPermissions(header),
      ...(typeof project === "string" && project ? {project_id:project} : {})};
    return config.authority?{...principal,runtime:authority.ticket(principal)}:principal;
  };
  const currentModel=(agent:any)=>agent?.model?.current?.() ?? ctx.get?.("agentDefaultModel")?.currentSelection?.();
  const configuredLocal=()=>config.localWorkerModel ?? config.localModel ?? (isLocalModel(config.workerModel)?config.workerModel:undefined);
  const selectEgg=(agent:any,sensitive=false,parent?:any)=>{
    const privateOnly=flags().localOnlyMode===true || sensitive;
    const current=(!privateOnly && parent && currentModel(parent)) || currentModel(agent);
    return eggModel(ctx.llm,configuredLocal(),current,privateOnly,config.cloudWorkerModel ?? config.workerModel);
  };
  function routeModel(current:any,background:boolean,opts:any,material:any) {
    const local=configuredLocal();
    return selectWorkerModel({localOnlyMode:flagsFor(opts.role??activeRole()).localOnlyMode===true,isEgg:opts.isEgg,
      sensitive:opts.sensitive || containsSensitiveMaterial(material),localModel:local,currentModel:current,
      cloudModel:background ? config.cloudWorkerModel : undefined,
      workerModel:background ? config.workerModel ?? (!current && isLocalModel(local) && local.model &&
        !/embed/i.test(local.model) ? local : undefined) : undefined});
  }
  function connection(model:any) {
    const {provider,model:name,baseUrl,baseURL,host,local}=model ?? {};
    return {provider,model:name,...(baseUrl?{baseUrl}:{}),...(baseURL?{baseURL}:{}),...(host?{host}:{}),...(local===true?{local:true}:{})};
  }
  function selectedSender(model:any,record:any,signal:AbortSignal) {
    const transport={llm:{listProviders:ctx.llm.listProviders?.bind(ctx.llm),stream:(request:any)=>ctx.llm.stream({...request,...connection(model)})}};
    return modelSender(transport,model,record,signal);
  }
  const sender=(agent:any,background=false,signal?:AbortSignal,opts:any={})=>async (job:any, reportModel?:(id:string)=>void)=>{
    const privateJob=opts.sensitive || job.local_only===true || containsSensitiveMaterial(job.messages);
    signal?.throwIfAborted();
    if(job.rescue && (flagsFor(opts.role??activeRole()).localOnlyMode || privateJob || !config.cloudWorkerModel || isLocalModel(config.cloudWorkerModel)))
      throw Object.assign(new Error("补救材料已保留在隔离队列"),{code:"RESCUE_LOCAL_ONLY"});
    const model=opts.isEgg ? await selectEgg(agent,privateJob) :
      routeModel(currentModel(agent),background,{...opts,sensitive:privateJob},job.messages);
    const id=model.provider+"/"+model.model;
    if(reportModel && id.length<=120 && /^[\w.-]+\/[\w.-]+(?:[/:][\w.-]+)*$/u.test(id)
        && !containsSensitiveMaterial(id) && !/https?:|bearer|credential|password|api[_-]?key|token|secret|sk-|gh[pousr]_|AKIA|AIza/iu.test(id)) reportModel(id);
    signal?.throwIfAborted();
    return selectedSender(model,metric,signal?AbortSignal.any([signal,backgroundAbort.signal]):backgroundAbort.signal)(job);
  };
  function schedule(state: any, agent: any, reason: string) {
    const role=state.c.role_id;
    if (!flagsFor(role).enabled || reason!=="manual" && !automatic(role) || !permitted(state.c)) return Promise.resolve();
    const guard=control(role,state.c.session_id).signal;
    if(state.c.runtime && JSON.stringify(state.c.runtime)!==JSON.stringify(authority.ticket(state.c)))return Promise.resolve();
    const active=ongoing.get(role);
    if (active) {
      if(reason==="rescue" || reason==="manual" && !manualRuns.has(active))
        return active.catch(()=>{}).then(()=>guard.aborted?undefined:schedule(state,agent,reason));
      return active;
    }
    const c={...state.c,runtime:authority.ticket(state.c),manual:reason==="manual"};
    if(c.manual)c.manual_ticket=authority.manualTicket(c);
    const send = sender(agent,true,guard,{role,sensitive:state.privateAttachment || containsSensitiveMaterial(state.text)});
    const promise = (async () => {
      if (settings && reason !== "settings" && Date.now() >= nextBackfill) {
        nextBackfill = Date.now() + 300_000;
        await backfillProjects(ctx,bg,c);
        guard.throwIfAborted();
      }
      if (flagsFor(role).enabled) await runWorker(bg,c,send,reason,{
        rescue_model:config.cloudWorkerModel?.model ? config.cloudWorkerModel.provider+"/"+config.cloudWorkerModel.model : undefined,
        rescue_local_only:flagsFor(role).localOnlyMode===true});
    })().finally(() => {ongoing.delete(role); jobs.delete(promise); if(c.manual)authority.manualTicket(c,true);});
    if(reason==="manual") manualRuns.add(promise);
    ongoing.set(role, promise); jobs.add(promise); return promise;
  }
  const muted = (error: unknown) => ctx.logger?.warn(error instanceof WorkerFailure ? error.message : "记忆后台暂未完成，将在下一次整理时重试");
  const workerContext=(role:string)=>{
    const worker={...trusted("memory-maintenance","resume","worker"),role_id:role};
    return {...worker,runtime:authority.ticket(worker)};
  };
  const queue=(role:string)=>!automatic(role)?Promise.resolve({}):bg.call("job.status",workerContext(role),{});
  const summary=async(role:string,done:string)=>{
    const q=await queue(role);
    if(q?.health_level && q.health_level!=="healthy"){
      const codes=Object.entries(q.recent_failure_codes??{}).map(([code,n])=>code+" × "+n).join("、");
      return "已整理 "+q.processed+" 轮，待整理 "+q.pending+" 轮，隔离 "+q.quarantined+" 轮。"+
        (q.health_level==="attention"?"需要复核。":"正在补账。")+"可补救 "+q.quarantined_rescuable+
        " 轮，待建向量 "+q.embedding.missing_vectors+" 条。"+(codes?"近期失败 "+codes+"。":"");
    }
    return q?.quarantined || q?.pending ? `已整理 ${q.processed} 轮，待整理 ${q.pending} 轮，隔离 ${q.quarantined??0} 轮。` : done;
  };
  // Legacy job status does not count missing ledger vectors. Check on recovery
  // wakes, including the transition to an empty queue, never on a panel read.
  const recoveryQueue=async(role:string)=>{
    const status=await queue(role);
    if(config.v2LedgerSync===true && automatic(role) && !managing &&
       permitted(resolveTrustedPermissions(config.startupPermissions)) &&
       !status.pending && !status.pending_exports && !status.embedding?.missing_vectors){
      const index=await bg.call("ledger.sync_index",workerContext(role),{batch_size:16});
      if(index?.vector_coverage?.pending && index.retrieval_status!=="POLICY_BLOCKED")
        throw new WorkerFailure("账本向量仍待同步。");
    }
    return status;
  };
  const resume=roles && settings ? recovery(()=>flags().enabled && !managing,
    async()=>((await roles.refresh()).roles??[]).map((r:any)=>r.id),recoveryQueue,async (role,backlog)=>{
      if(!automatic(role))return;
      try{
        if(backlog.pending) await schedule({c:workerContext(role)},undefined,"auto");
        else if(backlog.pending_exports)await bg.call("maintenance.run",workerContext(role),{reason:"auto"});
        if(backlog.quarantined_rescuable && (flagsFor(role).localOnlyMode || config.cloudWorkerModel?.model && !isLocalModel(config.cloudWorkerModel)))
          await schedule({c:workerContext(role)},undefined,"rescue");
        if(backlog.embedding?.missing_vectors>0)
          await bg.call("embedding.backfill",workerContext(role),{batch_size:8,max_docs:32});
        if(role===activeRole())status=await summary(role,"已完成待整理回合。");
      }catch(error){
        if(role===activeRole())status="待整理回合已保留，将自动重试。";
        throw error;
      }
    },config.recoveryDelayMs??3000) : undefined;
  resume?.wake();
  async function drainAuto() {
    clearTimeout(timer);
    timer = undefined;
    while (pendingAuto && automatic(pendingAuto.c.role_id)) {
      const active = ongoing.get(pendingAuto.c.role_id);
      if (active) { await active.catch(() => {}); continue; }
      const next = pendingAuto;
      pendingAuto = undefined;
      unscheduledTurns=0;
      try {
        await schedule(next,next.agent,"auto");
        if(next.c.role_id===activeRole()) status = await summary(next.c.role_id,"已自动整理并发布。");
      } catch (error) {
        if(next.c.role_id===activeRole()) status = error instanceof WorkerFailure ? error.message : "整理暂未完成，下次对话后会重试。";
        muted(error);
      }
      resume?.wake();
    }
  }
  function later(state: any) {
    if(!automatic(state.c.role_id))return;
    pendingAuto = state;
    unscheduledTurns++;
    clearTimeout(timer);
    if(unscheduledTurns>=Math.max(1,config.autoBatchTurns??3)){void drainAuto().catch(muted);return;}
    timer = setTimeout(() => { void drainAuto().catch(muted); }, config.autoDelayMs ?? config.autoIdleMs ?? 1500);
    timer.unref?.();
  }
  async function settleMood(state:any,descriptor:any,completedAt:string) {
    const c={...state.c,origin:"worker"};
    const payload={user_event_ref:state.ref,job_id:descriptor.job_id,completed_at:completedAt};
    const job=descriptor.deferred ? (await bg.call("emotion.settle",c,{...payload,prepare_only:true})).job : descriptor;
    if(!job){
      if(descriptor.deferred)await bg.call("emotion.settle",c,{...payload,output:{decision:"hold"}});
      return;
    }
    const timeout=AbortSignal.any([AbortSignal.timeout(45000),control(c.role_id,c.session_id).signal]);
    let review:any;
    try {
      const request={...job,purpose:"persona-memory:affect-review"};
      const output=parseAffectReply(await sender(state.agent,true,timeout,{role:c.role_id,sensitive:state.privateAttachment || containsSensitiveMaterial(state.text)})(request));
      review={output};
    } catch(error) {review={error:timeout.aborted?"TIMEOUT":moodFailure(error)};}
    await bg.call("emotion.settle",c,{...payload,...(descriptor.deferred?{basis_id:job.job_id}:{}),...review});
    if(config.moodClock)await config.moodClock.refresh();
  }
  function moodFailure(error:any) {
    if (error instanceof SyntaxError) return "INVALID_JSON";
    return ["TIMEOUT","TRUNCATED","ABORTED","invalid_input"].includes(error?.code) ? error.code : "UNAVAILABLE";
  }
  const backend=config.v2LedgerRecall===true?"ledger":"legacy";
  function ledgerRecall(c:any,text:string,ref:string,force=false,budget=600) {
    return fg.call("ledger.prepare_cue",c,{recall_mode:"hybrid",text,user_event_ref:ref,recall_backend:backend,online_query_only:true,
      force_recall:force,byte_budget:budget,max_elastic_budget:1500,allow_external:hostToolsOpen(flags()),
      strict_condition_filter:config.strictConditionFilter===true});
  }
  function eligibleReference(cue:any,s:any) {
    return !!s.planDigest && cue.plan_digest===s.planDigest && s.recallIntent==="RECALL" &&
      hostToolsOpen(flags()) && !s.inventoryIntent && !s.ledgerCue?.inventory && !cue.inventory &&
      /(?:^|[\s。])\[外部来源｜非个人事实(?:，未确认采纳)?\]\s*\S/u.test(cue.text) &&
      !/\[用户(?:原文|回答|续述)/u.test(cue.text.normalize("NFKC"));
  }
  function ledgerMaterial(cue:any,s:any) {
    if (cue?.mode!=="SURFACED_WITH_PROOF" || policySilent(cue) || typeof cue.text!=="string") return "";
    if (cue.evidence_status==="NO_CONFIRMED_RECORD" && s.historyDependency==="OPTIONAL")return "";
    if (cue.evidence_status==="NO_CONFIRMED_RECORD")
      return Array.isArray(cue.proof_ids) && !cue.proof_ids.length?"目前没有可以确认的记录。":"";
    if (!hasProof(cue) || cue.evidence_status==="EXTERNAL_REFERENCE_ONLY" && !eligibleReference(cue,s))return "";
    if (cue.inventory?.witness!==undefined)return witnessAnswer(cue);
    if (cue.inventory?.compound!==undefined && !compoundAnswer(cue))return "";
    const text=safeMaterialText(cue.text);
    const ceiling=cue.inventory?.version===1?1500:Math.max(600,Math.min(1500,Buffer.byteLength(cue.text,"utf8")));
    return Buffer.byteLength(text,"utf8")<=ceiling ? text : "";
  }
  async function prepare(message: any, agent: any, turn: number, hostTurn?:any) {
    const started=performance.now();
    const sid = String(agent.session.id), id = String(message.id);
    const text = textContent(message);
    const c = {...trusted(sid,sid+"/r"+turn+"/"+id,"main",agent),...hostTurn.auth};
    const key=sessionKey(c.role_id,sid);
    const ref=sid+"/"+id;
    c.runtime=hostTurn.runtime;
    let recallIntent:string|undefined,inventoryIntent=false,privacyLocked=false;
    let planDigest:string|undefined,historyDependency:string|undefined;
    function restricted(rpcFailed:boolean,noCapture:boolean,cue?:any) {
      historyRisk.add(key);
      const denied={c,ref,text,agent,started,turn,prepared:{},locked:true,noCapture,
        ledgerBackend:backend==="ledger",recallIntent,inventoryIntent,privacyLocked,rpcFailed,planDigest,historyDependency,
        ledgerCue:rpcFailed?undefined:{
          mode:"COMPLY_SILENT",retrieval_status:cue?.retrieval_status,proof_ids:[],text:""}};
      states.set(sid,denied);
      return denied;
    }
    if(credentialValue(text))return restricted(false,true);
    let locked=c.audience_context!=="private" || c.local_judgment!=="ok";
    let cue:any,noCapture=false,quiet=false,gate=false;
    try {
      // Send tightened permissions even for a blocked turn to evict Python caches.
      const decision=await fg.call("ledger.privacy",c,{text:locked ? "" : text,user_event_ref:ref,
        ...(authority.file || typeof config.v2LedgerRecall==="boolean"?{recall_backend:backend}:{})});
      if(decision?.plan_digest!=null){
        if(decision.plan_version!==1 || typeof decision.plan_digest!=="string" || !/^[a-f0-9]{64}$/.test(decision.plan_digest) ||
            !["NONE","CURRENT_ONLY","OPTIONAL","REQUIRED","UNCERTAIN"].includes(decision.history_dependency))
          throw new WorkerFailure("回忆计划无效。");
        planDigest=decision.plan_digest;
        historyDependency=decision.history_dependency;
      }
      if(decision?.history_dependency==="OPTIONAL" && (!planDigest || decision.recall_gate?.intent!=="RECALL"))
        throw new WorkerFailure("回忆计划不一致。");
      if (decision?.restricted_history) historyRisk.add(key);
      if (typeof decision?.locked!=="boolean") throw new WorkerFailure("本机判断无效。");
      if(decision.governance!==undefined){
        if(!Number.isSafeInteger(decision.governance) || decision.governance<0)throw new WorkerFailure("治理版本无效。");
        c.governance=decision.governance;
      }
      noCapture=decision.no_capture===true;
      privacyLocked=decision.locked;
      locked=locked || decision.locked;
      gate=decision.recall_gate?.version===1 && ["QUIET","RECALL","INVENTORY"].includes(decision.recall_gate.intent);
      if(gate)recallIntent=decision.recall_gate.intent;
      quiet=gate && decision.recall_gate.intent==="QUIET";
      inventoryIntent=gate && decision.recall_gate.intent==="INVENTORY" && backend==="ledger";
      if(!gate && (authority.file || decision.recall_gate!==undefined) && !locked)throw new WorkerFailure("回忆判断无效。");
    } catch {
      if(turnClaims.get(sid)!==hostTurn)throw new WorkerFailure("本轮权限已变更。");
      c.local_judgment="error";
      return restricted(!locked,backend==="ledger");
    }
    if(turnClaims.get(sid)!==hostTurn)throw new WorkerFailure("本轮权限已变更。");
    if(locked)return restricted(false,noCapture);

    if(roles) await roles.bind(agent.session,c.role_id,id);
    const arrivals = arrivalTimes.get(sid);
    const spokenAt = arrivals?.get(id);
    const files=userAttachments(message);
    // A standalone legacy adapter may still expose a raw diagnostic snapshot.
    // Never use its history for a quiet host turn.
    const p = {...(authority.file || typeof config.v2LedgerRecall==="boolean"?{recall_backend:backend}:{}),user_event_ref:ref,user_text:text,recent_public:[],...(spokenAt ? {user_spoken_at:spokenAt} : {}),
      ...(files.length?{attachment_refs:files}:{}),
      with_inner_state:true,defer_emotion:true,allow_direct_answer:message.content?.every((b:any)=>b.type==="text")===true};
    let prepared;
    try { prepared = await fg.call("turn.prepare", c, p); }
    catch (error:any) {
      if (error.code==="denied" && (await fg.call("session.egg",c,{action:"locate"})).egg_session_id)
        throw new WorkerFailure("这个聊天已打开记忆彩蛋。输入 /egg 继续彩蛋，或输入 /egg exit 恢复普通聊天。");
      if(turnClaims.get(sid)!==hostTurn || backend!=="ledger")throw error;
      return restricted(error.code!=="denied",true);
    }
    if(turnClaims.get(sid)!==hostTurn)throw new WorkerFailure("本轮权限已变更。");
    if(backend==="ledger"){
      if(!prepared || typeof prepared!=="object" || Array.isArray(prepared) ||
          planDigest && prepared.plan_digest!==planDigest ||
          historyDependency==="OPTIONAL" && prepared.history_dependency!=null &&
          prepared.history_dependency!==historyDependency)return restricted(true,true);
      try {
        // Quiet calls only acknowledge the bound event. No stage or index is opened.
        cue=await ledgerRecall(c,text,ref,false,inventoryIntent?600:prepared.care_state?.active?260:500);
        if(turnClaims.get(sid)!==hostTurn)throw new WorkerFailure("本轮权限已变更。");
        if(policySilent(cue))return restricted(false,true,cue);
        if(planDigest && cue?.plan_digest!==planDigest)return restricted(true,true);
        if(!["RECALL_SILENT","SURFACED_WITH_PROOF"].includes(cue?.mode))return restricted(true,true);
      } catch(error:any) {
        if(turnClaims.get(sid)!==hostTurn)throw new WorkerFailure("本轮权限已变更。");
        return restricted(error?.code!=="denied",true);
      }
    }
    if(turnClaims.get(sid)!==hostTurn)throw new WorkerFailure("本轮权限已变更。");
    if(quiet || cue?.mode==="RECALL_SILENT")cue={mode:"RECALL_SILENT"};
    if(cue?.mode==="SURFACED_WITH_PROOF"){
      // An unmanaged pre-gate adapter can supply prompt context, never an
      // attestation for delivery. Keep its missing status on the real cue.
      const legacy=!gate && !authority.file && cue.evidence_status===undefined && !cue.inventory;
      const text=legacy && validPayload(cue)?safeMaterialText(cue.text):
        ledgerMaterial(cue,{planDigest,inventoryIntent,recallIntent,historyDependency});
      cue={...cue,text};
    }
    // Unmanaged pre-gate adapters can only supply one prompt channel.
    const baseOnly=quiet || cue?.mode==="RECALL_SILENT" || (gate || historyRisk.has(key)) && backend==="ledger";
    if(!gate && !baseOnly && prepared.public_items?.length)cue=undefined;
    if(baseOnly){
      const {related_memory,followup,...base}=prepared;
      prepared={...base,public_items:(base.public_items??[]).filter((i:any)=>i.text?.startsWith("〔附件来源：") || i.text?.startsWith("〔长文本摘录："))};
      if(base.hot_memory)prepared.hot_memory={...base.hot_memory,top_memories:[]};
    }
    const state: any = {c,ref,text,agent,started,prepared,turn,ledgerCue:cue,inventoryIntent,recallIntent,
      ledgerBackend:backend==="ledger",privacyLocked,baseOnly,planDigest,historyDependency,abort:new AbortController()};
    states.set(sid,state);
    if (files.length) {
      state.attachments=await storeAttachments(fg,state,files);
      if (state.cancelled)return state;
      const selected=currentModel(agent);
      const sensitive=containsSensitiveMaterial([text,files,state.attachments]);
      state.privateAttachment=sensitive;
      // Read flags again at the media provider boundary; annotation may outlive a settings change.
      const mediaModel=()=>{
        if(state.cancelled)throw new WorkerFailure("本轮权限已变更。");
        return routeModel(selected,true,{sensitive},state.attachments);
      };
      const mediaCtx={get:(key:string)=>ctx.get?.(key),llm:{
        resolveModelInfo:(_p:string,_m:string,signal:any)=>{const m=mediaModel();return ctx.llm.resolveModelInfo?.(m.provider,m.model,signal);},
        stream:(request:any)=>{mediaModel();const m=routeModel(selected,true,{sensitive},request.messages);return ctx.llm.stream({...request,...connection(m)});}
      }};
      // Derivatives belong to the foreground event. The annotator reopens only
      // its captured memory IDs on the maintenance process.
      const capturedIds = Array(files.length).fill(null);
      for (const item of state.attachments) capturedIds[item.index]=item.memory_id;
      const annotationClient = bg===fg ? fg : {
        call:(method:string,c:any,p:any) => method==="attachment.derivative"
          ? fg.call(method,c,p) : bg.call(method,c,{...p,captured_ids:capturedIds}),
      };
      state.attachmentWork=Promise.resolve().then(()=>annotateAttachments(mediaCtx,annotationClient,state,[mediaModel()],
        sender(agent,true,undefined,{sensitive}),
        ()=>!state.cancelled && flags().enabled && activeRole()===c.role_id,
        AbortSignal.any([state.abort.signal,backgroundAbort.signal,AbortSignal.timeout(45000)]))).catch(muted);
    }
    arrivals?.delete(id);
    if (!arrivals?.size) arrivalTimes.delete(sid);
    if(state.cancelled)throw new WorkerFailure("本轮权限已变更。");
    const intent = intentOf(text);
    const binding = state.baseOnly && intent==="continue" ? {} : await fg.call("session.transition", c, {op_id:ref+"-route",user_event_ref:ref,intent,target_hint:text});
    if (!state.cancelled && !state.baseOnly && config.v2LedgerRecall!==true && (binding.state === "recall_once" || binding.state === "recall_continuous")) {
      try {
        const {job} = await fg.call("recall.prepare", c, {user_event_ref:ref,query:{}});
        if (job && !state.cancelled) {
          const reply = await runIsolatedRecall(job, sender(agent,true,state.abort.signal,{sensitive:containsSensitiveMaterial(text)}));
          if(state.cancelled)return state;
          const result = await fg.call("recall.complete", c, {op_id:ref+"-reply",job_id:job.job_id,output:reply});
          state.recalled = result.public_answer;
        }
      } catch(error:any) {
        if(!["denied","conflict","not_found"].includes(error.code)) throw error;
      }
    }
    if(state.cancelled)return state;
    if (/^(?:请|你)?(?:以后|今后)?(?:再也)?(?:别|不要)(?:再)?(?:叫我|用.{0,20}(?:昵称|称呼))/u.test(text)) {
      const result = await fg.call("memory.action",c,{op_id:ref+"-revoke",action:"revoke",user_event_ref:ref,target_hint:{key:"nickname"}});
      state.prepared = await fg.call("turn.prepare",c,p);
      state.notice = result.question ?? (result.state === "ready" ? "称呼撤回已生效。" : "");
    }
    return state;
  }
  function accumulate(agent:any,message:any,turn:number,event:any) {
    const sid=String(agent.session.id),role=activeRole();
    const id=JSON.stringify([role,sid,sid+"/r"+turn+"/"+message.id,message.id,turn]);
    const header=agent.session.header;
    const prior=turnClaims.get(sid);
    const same=prior?.id===id ? prior : undefined;
    const session=sessionKey(role,sid);
    if (!same && prior && (awaitingDecision.has(session) || states.get(sid)?.c.paragraph_boundary)) {
      historyRisk.add(session);
    }
    if(event && Object.hasOwn(event,"paragraph_boundary") && typeof event.paragraph_boundary!=="boolean") {
      discard(sid);
      throw new WorkerFailure("私密段结束标记无效。");
    }
    const current=resolveTrustedPermissions(header,event,flags().privacyMode);
    const auth={...authority.observe(role,sid,sid+"/r"+turn+"/"+message.id,resolveTrustedPermissions(same?.auth,current)),
      paragraph_boundary:same?.auth.paragraph_boundary===true || event?.paragraph_boundary===true};
    inputs.set(sid,{role,text:textContent(message),agent});
    const runtime=authority.ticket({role_id:role,session_id:sid,turn_id:sid+"/r"+turn+"/"+message.id});
    const key=JSON.stringify([id,auth,runtime]);
    if (same?.key===key) return same;
    discard(sid);
    awaitingDecision.set(session,key);
    const input={id,key,auth,runtime};
    turnClaims.set(sid,input);
    return input;
  }
  async function prepareOnce(agent: any, message: any, turn: number, hostTurn?:any) {
    const sid = String(agent.session.id);
    const identity=accumulate(agent,message,turn,hostTurn);
    if(!states.get(sid)?.ready)awaitingDecision.set(sessionKey(activeRole(),sid),identity.key);
    await flushes.get(sid);
    if(turnClaims.get(sid)!==identity)return;
    // A new chat can open while the previous chat's completed round is still being reviewed.
    const state = states.get(sid);
    if(managing) throw new WorkerFailure("角色正在切换，请稍后重试。");
    if (state?.ready && state.cacheKey===identity.key && state.c.role_id===activeRole() && state.ref === sid + "/" + message.id && state.turn === turn) return state;
    preparing++;
    try {
      const fresh = await prepare(message, agent, turn, identity);
      if(fresh.cancelled || turnClaims.get(sid)!==identity)return;
      fresh.cacheKey=identity.key;
      fresh.responseScope=responseScope(fresh);
      fresh.turn = turn;
      fresh.ready = true;
      const session=sessionKey(fresh.c.role_id,sid);
      if(awaitingDecision.get(session)===identity.key)awaitingDecision.delete(session);
      if(agent.ctx?.tools?.restrict && (fresh.locked || restrictions.get(sid)?.locked))restrict(agent);
      return fresh;
    } catch(error) {
      if(turnClaims.get(sid)===identity) {
        historyRisk.add(sessionKey(activeRole(),sid));
        discard(sid);
      }
      throw error;
    } finally {preparing--;}
  }
  function record(state:any,key:string){
    void Promise.resolve().then(()=>fg.call("telemetry.record",state.c,{metric_key:key})).catch(()=>{});
  }
  function trackNotice(s:any,text:string){
    if(text.includes(emptyRecallNotice) && !s.emptyNoticeCounted){s.emptyNoticeCounted=true;record(s,"empty_recall_notices");}
    return text;
  }
  ctx.systemPrompt.section({name:"persona-memory",order:410,interpolate:false,
    text:memoryBaseDirection+"\n"+staticAnchorExamples});
  ctx.systemPrompt.context({name:"persona-current",order:100,required:true,interpolate:false,
    text:({agent}: any) => {
      const s = states.get(String(agent?.session.id));
      if(s?.locked || s?.baseOnly && !s.prepared.hot_memory && !s.prepared.care_state?.active && !s.prepared.emotion_text)return "";
      if((!expressionGuard || s?.prepared.hot_memory || s?.prepared.care_state?.active) && flags().enabled && s?.ready && s.c.role_id===activeRole())return trackNotice(s,expressionContext(s,!s.characterSection));
      return flags().enabled && s?.ready && s.c.role_id===activeRole() ? payloadText(s,!s.characterSection) : "";
    }});
  // The host claims real input before composing the system message. pre-step alone
  // runs too late to set the speaking identity on the first request of a turn.
  ctx.on("agent/inbox/claimed", (event: any) => {
    const {agent,message,turn}=event;
    if(isMainChat(agent) && message.role==="user" && message.source?.kind==="user" && !flags().enabled){
      inputs.set(String(agent.session.id),{role:activeRole(),text:textContent(message),agent});
      historyRisk.add(sessionKey(activeRole(),String(agent.session.id)));
    }
    if (flags().enabled && isMainChat(agent) && message.role === "user" && message.source?.kind === "user")
    {
      const sid=String(agent.session.id);
      if (states.get(sid)?.c.paragraph_boundary && states.get(sid)?.turn!==turn) {
        historyRisk.add(sessionKey(activeRole(),sid));
      }
      discard(sid);
      const identity=accumulate(agent,message,turn,event);
      // Reclaiming the same message cancels any older in-flight preparation too.
      turnClaims.set(sid,{...identity});
      claimed.set(String(agent.session.id), {message,turn,hostTurn:event});
    }
  });
  ctx.on("system-prompt/assemble", async (_assembly: any, context: any, next: any) => {
    const agent = context.agent;
    if (!flags().enabled) {
      const result = await next();
      const sections = result.sections.filter((s:any)=>s.name !== "persona-memory");
      if (isMainChat(agent)) sections.push({name:"persona-memory:paused",interpolate:false,text:
        "人设与跨会话记忆已暂停。用户闲聊、告知事实或回顾聊天时直接回应当前消息；单纯告知一件事时简短接住。" +
        "不要为了代替插件记忆而读写文件、运行终端或请求系统权限。用户明确提出的工作区操作按原有权限执行。"});
      return {...result,sections};
    }
    if (!isMainChat(agent)) return next();
    const sid = String(agent.session.id);
    const input = claimed.get(sid);
    if (input) {
      claimed.delete(sid);
      await prepareOnce(agent,input.message,input.turn,input.hostTurn);
    }
    let result = await next();
    const s = states.get(sid);
    if(s?.ready && s.c.role_id===activeRole() && s.locked)return result;
    if(s?.ready && s.c.role_id===activeRole()){
      const text=s.ledgerCue?.text;
      if(text && ![...result.sections,...(result.contexts??[])].some((row:any)=>row.text?.includes(text)))
        result={...result,sections:[...result.sections,{name:"persona-memory:ledger",interpolate:false,text}]};
      const wording=draftDirection(s.text) || evidenceScopeDirection(s.text,s.prepared) || retellingDirection(s.text,s.prepared.public_items);
      const items=s.prepared.public_items??[];
      const perspective:string[]=[];
      if(items.some((r:any)=>r.speaker==="assistant") && items.some((r:any)=>r.speaker==="user")){
        const named=items.filter((r:any)=>r.speaker==="user" || r.speaker==="assistant");
        const order=named.map((r:any)=>/^\d{4}-\d{2}-\d{2}$/.test(r.spoken_date??"")
          ? r.spoken_date+" "+(r.speaker==="assistant"?"我":"你") : "").filter(Boolean).sort();
        perspective.push("每行开头标明原发言人。对对方说话时，助手的行动用我，用户的行动用你。"+
          (order.length?"本轮发言日期与复述人称依次为 "+order.join("、")+"。同日只说明各自做了什么。":""));
      }
      if(items.length && items.every((r:any)=>r.speaker==="assistant"))
        perspective.push("这些发言都出自你本人。直接以第一人称陈述自己做了什么，例如以“我”开头接上动作。");
      if(s.prepared.mood_cause_visible && s.prepared.emotion_causes?.length)
        perspective.push("对方问你的心情时，用第一人称说明情绪约束中你自己的感受，再说明引起它的具体事情。引文旁的说话人是提供消息的人。");
      const guidance=[wording,...perspective].filter(Boolean).join("\n");
      if(guidance)result={...result,sections:[...result.sections,{name:"persona-memory:wording",interpolate:false,text:guidance}]};
    }
    if(s?.ready && s.c.role_id===activeRole() && s.prepared.hot_memory){
      const guidance=documentDirection(s.prepared.public_items);
      if(guidance)result={...result,sections:[...result.sections,{name:"persona-memory:reading",interpolate:false,text:guidance}]};
    }
    if (!s?.ready || s.c.role_id!==activeRole() || !s.prepared.roleplay_active || !s.prepared.profile_text)
      return result.sections.some((row:any)=>row.name==="persona-memory") ?
        {...result,sections:[...result.sections,{name:"persona-memory:grounding",interpolate:false,text:referenceDirection+attributionDirection}]} : result;
    s.characterSection = (expressionGuard?actingDirection:expressionDirection) + characterHeading + JSON.stringify(s.prepared.profile_text);
    const sections = result.sections.filter((row: any) => !stockIdentity(row));
    sections.push({name:"persona-memory:character", interpolate:false, text:s.characterSection});
    // DSH refreshes its required delegation context when sending the request.
    // Keep its routing facts and clarify the stock "Your name is ..." at the point of use.
    const delegation = result.contexts?.findIndex((row: any) => row.name === "subagent:identity" &&
      row.text.startsWith("You are the root agent. Your name is "));
    if (delegation === undefined || delegation < 0) return {...result,sections};
    const contexts = result.contexts.toSpliced(delegation + 1,0,{
      name:"persona-memory:delegation-note",interpolate:false,
      text:"上面的根代理名是工具路由标识。与用户交谈或介绍自己时，角色的姓名和身份以已发布的角色设定为准。",
    });
    return {...result,sections,contexts};
  }, {prepend:true});
  ctx.on("agent/pre-step", async (event: any, next: any) => {
    const sid = String(event.agent.session.id);
    if (isEggSession(sid)) return eggStep(event,next);
    await flushes.get(sid);
    // Multiple queued messages can enter one DSH step; only the latest real
    // user utterance can authorize an action for the answer being prepared.
    const m=event.messages.findLast((row:any)=>row.role==="user" && row.source?.kind==="user");
    if(m && isMainChat(event.agent) && !flags().enabled)
      inputs.set(sid,{role:activeRole(),text:textContent(m),agent:event.agent});
    if (m && flags().enabled) {
      if (isMainChat(event.agent)) await prepareOnce(event.agent, m, event.turn,event);
    }
    const decision = await next();
    const state = states.get(sid);
    const verified=state?.prepared.verified_answer;
    const missingReading=verified?.scope==="shared_reading" && verified.status==="unverified" &&
      state.prepared.public_items?.length===0;
    if ((expressionGuard || missingReading) && decision?.kind==="enter" && event.signal && m && flags().enabled && isMainChat(event.agent) &&
        (missingReading || event.messages.filter((v:any)=>v.role==="user" && v.source?.kind==="user").length===1) &&
        m.content?.every((b:any)=>b.type==="text") && state?.ref===sid+"/"+m.id &&
        !state.recalled && !state.notice && state.ledgerCue?.mode!=="COMPLY_SILENT" && !ledgerMaterial(state.ledgerCue,state)) {
      if (!state.prepared.care_state?.active && state.prepared.verified_answer && state.prepared.verified_answer.render_mode!=="conversational")
        {state.replySignal=event.signal;groundedReplies.set(event.signal,{sid,state});}
    }
    if (m && isMainChat(event.agent) && decision?.kind === "enter" &&
        characterBaselineChanged(event.agent.session, states.get(sid)?.characterSection))
      return {...decision,startsRequestSeries:true};
    return decision;
  });
  const tools = ["persona_query","persona_action"];
  function restrict(agent:any) {
    const sid = String(agent.session.id);
    const old = restrictions.get(sid)?.release;
    const f=flags();
    const locked=f.privacyMode || !f.enabled && f.localOnlyMode || states.get(sid)?.locked;
    const release=locked ? agent.ctx.tools.restrict({allow:[]}) : hostToolsOpen(f) ? undefined : agent.ctx.tools.restrict(f.enabled ? {allow:tools} : {deny:tools});
    if (typeof old === "function") old();
    restrictions.set(sid,{agent,release,locked});
  }
  ctx.on("agent/created", ({agent}: any) => restrict(agent));
  function tool(name: string, description: string, parameters: object, execute: any) {
    ctx.tools.register({name,description,parameters,
      output:{schema:{type:"string"},render:(_args:any,text:string) => [{type:"text",text}]},
      async execute(args:any, exec:any) {
        const state = states.get(String(exec.agent?.session.id));
        if (!flags().enabled || !state?.ready || state.locked || (name==="persona_query" && silent(state)) || state.c.role_id!==activeRole()) return "本轮没有可用信息。";
        try {const result=await execute(state,args);return state.cancelled?"本轮没有可用信息。":result;} catch {return "本轮没有可用信息。";}
      }});
  }
  const queryIntents=["open","exact","period","standing_rule"];
  const queryTopics=config.topics.length
    ? {type:"array",items:{type:"string",enum:config.topics},description:"只选匹配的目录主题，均不匹配传 []。"}
    : {type:"array",items:{type:"string"},maxItems:0};
  tool(tools[0],"只在询问往事且已有记忆不足时查找。闲聊、出谜语、告知新事实或【已核实记忆约束】已有答案时无需调用。不要在正文手写 <persona_query> 标签。",
    schema({topics:queryTopics,entities:list,asked_key:{type:"string"},intent:{type:"string",enum:queryIntents,
      description:"open 一般往事，exact 具体值或原话，period 时段内发言，standing_rule 长期约定。"},scene_cues:list,must:list,must_not:list}),
    async (s:any,a:any) => {
      const query:any = {};
      for (const key of ["topics","entities","must","must_not","scene_cues"]) query[key]=checkedStrings(a[key]);
      if (typeof a.asked_key==="string") query.asked_key=a.asked_key;
      query.topics=query.topics.filter((topic:string)=>config.topics.includes(topic));
      if (queryIntents.includes(a.intent)) query.intent=a.intent;
      const start=performance.now();
      if (config.v2LedgerRecall===true) {
        if (s.ledgerCue?.mode==="COMPLY_SILENT") return emptyRecallNotice;
        const text=s.text;
        s.inventoryToolUsed=true;
        s.toolCue=undefined;
        try {
          const cue=await ledgerRecall(s.c,text,s.ref,true);
          if(s.cancelled)return emptyRecallNotice;
          if(policySilent(cue)){
            s.locked=s.noCapture=true;
            historyRisk.add(sessionKey(s.c.role_id,s.c.session_id));
            if(s.agent.ctx?.tools?.restrict)restrict(s.agent);
            return "本轮没有可用信息。";
          }
          if(s.planDigest && cue?.plan_digest!==s.planDigest || !hasProof(cue))return emptyRecallNotice;
          const material=ledgerMaterial(cue,s);
          if (material) {
            s.toolCue={...cue,text:material};
            metric({purpose:"query",elapsed_ms:performance.now()-start});
            return material;
          }
          return emptyRecallNotice;
        } catch {return emptyRecallNotice;}
        finally {s.responseScope=responseScope(s);}
      }
      const res=await fg.call("memory.query",s.c,{user_event_ref:s.ref,query});
      if (s.cancelled)return emptyRecallNotice;
      if (readingDirection(res.public_items)) s.prepared.reading_material_turn=true;
      s.auditQueries=[...(s.auditQueries??[]).slice(-2),{public_items:res.public_items,related_memory:res.related_memory,verified_answer:res.verified_answer,conversation_recall:res.conversation_recall}];
      metric({purpose:"query",elapsed_ms:performance.now()-start});
      return trackNotice(s,expressionQuery(s,res));
    });
  tool(tools[1],"处理用户本人本轮明确提出的置顶、取消置顶、撤回、恢复或更正。",schema({
    action:{type:"string",enum:["pin","unpin","revoke","restore","correct","clarification_answer"]},target_hint:{type:"string"},value:{type:"string"}},["action","target_hint"]),
    async (s:any,a:any) => {
      if (!["pin","unpin","revoke","restore","correct","clarification_answer"].includes(a.action)) return "此操作不可用。";
      s.memoryAction={action:a.action,state:"pending"};
      const result=await fg.call("memory.action",s.c,{action:a.action,target_hint:a.target_hint,value:a.value,
        user_event_ref:s.ref,op_id:s.ref+"-"+a.action});
      s.memoryAction={action:a.action,state:result.state,question:result.question};
      if (result.question) return result.question;
      if (result.state==="noop") return "没有更改任何长期记忆，本次操作没有保存或置顶条目。";
      return String(result.state);
    });
  function recordLedgerSpans(state:any, mirror:boolean) {
    if (!state.externalResults?.rows.size && !mirror) return;
    const work=(async()=>{
      if (mirror && !state.privateAttachment && !containsSensitiveMaterial([state.text])) {
        try { const receipt=await fg.call("ledger.ingest_turn",state.c,{op_id:state.ref+"-v2-user",turn_id:state.c.turn_id,
          text:state.text,source_domain:"personal",speaker:"user"});
          if (state.c.paragraph_boundary && receipt?.recorded!==true)throw new WorkerFailure("段落边界未保存。");
          if (config.bgClient && config.v2LedgerSync===true && receipt?.recorded===true) {
            const sync=bg.call("ledger.sync_index",{...state.c,origin:"worker"},{batch_size:16}).catch(muted);
            indexUpdates.add(sync);
            void sync.finally(()=>indexUpdates.delete(sync));
          }
        } catch {
          historyRisk.add(sessionKey(state.c.role_id,state.c.session_id));
          return;
        }
      }
      for (const [key,result] of state.externalResults?.rows ?? []) {
        const id=state.c.turn_id+"/external/"+key;
        try { await fg.call("ledger.record_external_tool",state.c,{op_id:id,turn_id:id,...result,speaker:"external"}); }
        catch { /* Never fall back to a personal or v1 write. */ }
      }
    })();
    jobs.add(work);
    void work.finally(()=>jobs.delete(work));
    return work;
  }
  ctx.on("session/event", (session:any,e:any) => {
    const sid=String(session.id), state=states.get(sid);
    if (e.type==="agent/inbox/spliced" && flags().enabled && isMainChat({session}) && Number.isFinite(e.time)) {
      const arrivals = arrivalTimes.get(sid) ?? new Map<string,string>();
      for (const message of e.data.inserted ?? []) {
        if (message.role==="user" && message.source?.kind==="user" && message.id && !arrivals.has(message.id))
          arrivals.set(message.id,new Date(e.time).toISOString());
      }
      while (arrivals.size>128) arrivals.delete(arrivals.keys().next().value as string);
      if (arrivals.size) arrivalTimes.set(sid,arrivals);
    }
    if(!state && e.type==="turn/end")inputs.delete(sid);
    if (!state || !flags().enabled || e.data?.turn!=null && e.data.turn!==state.turn) return;
    if (["assistant/message","tool/message","tool/result"].includes(e.type) &&
        (e.data?.turn==null || e.data.turn===state.turn) && !state.locked && hostToolsOpen(flags()) && isMainChat({session})) {
      (state.externalResults ??= new TurnToolResults()).observe(e);
    }
    if (e.type==="assistant/message" && e.data.message?.role==="assistant" && Array.isArray(e.data.message.content) &&
        !e.data.message.content.some((x:any)=>x.type==="tool-call") &&
        (!e.data.message.content.some((x:any)=>x.type==="tool-result") || textContent(e.data.message))) {
      state.answer=textContent(e.data.message); state.answerRef=sid+"/"+e.seq;state.messageId=e.data.message.id;
      state.usage=e.data.usage;
    }
    if (e.type!=="turn/end") return;
    inputs.delete(sid);
    states.delete(sid);
    if(state.locked) {
      if(state.noCapture)return;
      const key=sessionKey(state.c.role_id,sid);
      const saved=(async()=>{
        const receipt=await fg.call("ledger.ingest_turn",state.c,{op_id:state.ref+"-v2-user",
          turn_id:state.c.turn_id,text:state.text,source_domain:"personal",speaker:"user"});
        if(receipt?.recorded!==true)throw new WorkerFailure("私密标记未保存。");
        if(state.answerRef)await fg.call("ledger.ingest_turn",{...state.c,paragraph_boundary:false,
          turn_id:state.c.turn_id},{op_id:state.ref+"-v2-assistant",parent_turn_id:state.c.turn_id,turn_id:state.c.turn_id+"/assistant",
          text:state.answer,speaker:"assistant",source_domain:"personal"});
      })().catch(()=>{historyRisk.add(key);});
      flushes.set(sid,saved);
      return;
    }
    if (state.c.paragraph_boundary && (e.data.reason.kind!=="completed" || !state.answerRef ||
        state.privateAttachment || containsSensitiveMaterial([state.text]))) {
      historyRisk.add(sessionKey(state.c.role_id,sid));
      return;
    }
    if (e.data.reason.kind!=="completed") return;
    if (!state.answerRef) {
      recordLedgerSpans(state,false);
      return;
    }
    const moodJob = state.prepared.emotion_review_job ?? state.prepared.emotion_job;
    const saved=(async () => {
      if (state.attachmentWork) await state.attachmentWork;
      const appended=await fg.call("turn.append",state.c,{op_id:state.ref+"-append",user_event_ref:state.ref,user_text:state.text,
        assistant_event_ref:state.answerRef,assistant_text:state.answer,assistant_message_id:state.messageId,completed_at:new Date(e.time).toISOString(),
        public:true,sensitive:Boolean(state.privateAttachment || containsSensitiveMaterial([state.text,state.answer])),
        mood_cause_refs:state.injectedMoodCauses??[],injected_hot_ids:state.injectedHotIds??[],injected_care_ids:state.injectedCareIds??[],
        ...(Number.isFinite(state.firstMs)?{first_reply_ms:Math.round(state.firstMs)}:{})});
      // Only the user's original message can enter the personal mirror. The optional
      // v2 RPCs run after the v1 receipt and never supply inputs to extraction.
      await recordLedgerSpans(state,config.v2LedgerSync===true || state.c.paragraph_boundary);
      if (state.prepared.question_ref && state.answer.includes(state.prepared.question))
        await fg.call("clarification.presented",state.c,{op_id:state.ref+"-asked",question_ref:state.prepared.question_ref,
          visible_event_ref:state.answerRef,visible_text:state.answer});
      if (flags().enabled) {
        if(appended?.check_vectors && config.bgClient){
          const worker={...state.c,origin:"worker"};
          const work=bg.call("embedding.backfill",worker,{batch_size:8,max_docs:32}).catch(muted);
          jobs.add(work);void work.finally(()=>jobs.delete(work));
        }
        later(state);
      }
      metric({purpose:"main",first_ms:state.firstMs,elapsed_ms:performance.now()-state.started,usage:state.usage});
    })();
    flushes.set(sid,saved);
    if (moodJob && state.prepared.emotion_review_required!==false && automatic(state.c.role_id)) {
      const review=saved.then(()=>settleMood(state,moodJob,new Date(e.time).toISOString())).catch(muted);
      jobs.add(review);
      void review.finally(()=>jobs.delete(review));
    }
    saved.catch(muted);
  });
  ctx.on("session/flush", async (session:any) => {
    const sid = String(session.id);
    await flushes.get(sid);
    // Headless exits after this awaited host checkpoint, before a debounce timer can fire.
    if (pendingAuto?.c.session_id === sid) await drainAuto();
    await ongoing.get(activeRole())?.catch(muted);
    await Promise.allSettled(jobs);
    await config.embeddingStartup?.drain();
  });
  ctx.on("agent/assistant-stream", ({agent,frame}:any) => {
    const s=states.get(String(agent.session.id));
    if (s && s.firstMs===undefined && frame.type==="chunk" && frame.chunk.type==="text-delta" && frame.chunk.text)
      s.firstMs=performance.now()-s.started;
  });
  ctx.on("agent/disposed",async ({agent}:any)=>{
    const sid=String(agent.session.id);
    claimed.delete(sid);
    inputs.delete(sid);
    arrivalTimes.delete(sid);
    await flushes.get(sid);
    if (pendingAuto?.c.session_id === sid) await drainAuto();
    const rule=restrictions.get(sid);
    if (rule?.agent===agent) {
      rule.release?.();
      restrictions.delete(sid);
    }
    flushes.delete(sid); states.delete(sid);
  });
  const addCommand = (name:string, description:string, handler:any, hint?:string) => ctx.commands.register({
    definitionId:"persona-memory/"+name,name,description,recordInput:false,...(hint ? {input:{hint}} : {}),
    handler:async (i:any) => {
      try {return {kind:"success",text:await handler(i)};}
      catch(error) {return {kind:"error",text:error instanceof WorkerFailure ? error.message : "当前无法完成该操作。"};}
    }});
  addCommand("remember","立即整理已完成的公开回合",async (i:any)=>{
    if (!flags().enabled) return "记忆插件已关闭。";
    const sid=String(i.agent.session.id);
    try {await flushes.get(sid);}
    catch(error) {throw stageFailure("保存已完成的聊天回合",error);}
    const c=trusted(sid,String(i.commandId),"main",i.agent);
    c.audience_context=resolveAudience(c,i);
    c.local_judgment=resolveLocalJudgment(c,i);
    if(c.audience_context!=="private" || c.local_judgment!=="ok"
        || (await fg.call("ledger.privacy",c,{text:""}))?.locked!==false)throw new WorkerFailure("当前权限不允许整理。");
    await schedule({c},i.agent,"manual");
    return summary(activeRole(),"已完成本轮整理。");
  });
  const eggStep = attachEgg(ctx,fg,{flags,trusted,sender,addCommand,roles,selectEgg,control,
    allowEgg:(agent:any,event:any)=>{
      const key=sessionKey(activeRole(),String(agent.session.id));
      return !awaitingDecision.has(key) &&
        resolveAudience(agent.session.header,event)==="private" && resolveLocalJudgment(agent.session.header,event)==="ok";
    }});
  ctx.on("llm/stream",(request:any,next:any)=>{
    const sid=String(request.sessionId),role=activeRole();
    const active=states.get(sid);
    const foreground=(!request.purpose || request.purpose==="foreground" || request.purpose==="answer") && !isEggSession(sid);
    const nested=guardedRoutes.get(request);
    if(nested && nested!==active)return [];
    const prepared=foreground && active?.ready && (controlled(active.responseScope) || active.responseScope==="GROUNDED_HISTORY" || active.historyDependency==="OPTIONAL");
    // Privacy mode can skip preparation entirely. Only the current input is
    // available while waiting for a decision or when memory is disabled.
    const input=inputs.get(sid);
    const pending=foreground && !active?.ready && input &&
      (flags().privacyMode || awaitingDecision.has(sessionKey(role,sid)) || claimed.has(sid)) &&
      historyDependent(input.text);
    const s=prepared?active:pending?{agent:input.agent,text:input.text,locked:true}:undefined;
    const locked=s?.locked,tool=s?.toolCue,used=s?.inventoryToolUsed;
    // A prepared cue alone is not a receipt. The isolated reroute rebuilds
    // its own system message, otherwise require the complete public body
    // in a trusted prompt channel. User messages cannot vouch for evidence.
    const delivered=()=>{
      if(used)return !!tool;
      if(historyRisk.has(sessionKey(role,sid)) && !routedLocal.has(request))return !locked;
      const body=s.ledgerCue?.text;
      return !!body && Array.isArray(request.messages) && request.messages.some((m:any)=>
        ["system","developer"].includes(m?.role) &&
        (typeof m.content==="string"?m.content.includes(body):Array.isArray(m.content) &&
          m.content.some((b:any)=>b?.type==="text" && typeof b.text==="string" && b.text.includes(body))));
    };
    const scope=s && responseScope(s,delivered());
    const grounded=scope==="GROUNDED_HISTORY";
    const reroute=(outgoing:any)=>{
      if(prepared)guardedRoutes.set(outgoing,active);
      try{return ctx.llm.stream(outgoing);}
      finally{guardedRoutes.delete(outgoing);}
    };
    const authoritySignal=control(role,sid).signal;
    const signal=request.signal ? AbortSignal.any([authoritySignal,request.signal]) : authoritySignal;
    signal.throwIfAborted();
    if(request.signal && !isEggSession(sid) && !routedLocal.has(request)){
      const attached=groundedReplies.get(request.signal);
      if(attached)groundedReplies.set(signal,attached);
      if(Object.isExtensible(request))request.signal=signal;
    }
    const invoke=()=>{
    const stateForRequest=states.get(request.sessionId);
    const session=sessionKey(activeRole(),String(request.sessionId));
    const locked=flags().privacyMode || stateForRequest?.locked || awaitingDecision.has(session)
      || claimed.has(request.sessionId) || (flags().enabled && historyRisk.has(session) && !stateForRequest?.ready);
    if (locked && (!isEggSession(String(request.sessionId)) || flags().privacyMode)) {
      if (routedLocal.has(request) && isLocalModel(request))return next();
      const local=[configuredLocal(),currentModel(stateForRequest?.agent??inputs.get(sid)?.agent)].find(m=>m?.provider && m?.model && !/embed/i.test(m.model) && isLocalModel(m));
      if (!local)throw new WorkerFailure("本轮已锁定在本机，没有可信本机模型，已阻止云端发送。");
      const text=stateForRequest?.text??inputs.get(sid)?.text;
      if(typeof text!=="string")throw new WorkerFailure("当前输入未获授权。");
      const outgoing={sessionId:sid,...connection(local),signal:request.signal?AbortSignal.any([signal,request.signal]):signal,
        messages:[{role:"user",content:[{type:"text",text}]}]};
      routedLocal.add(outgoing);
      return reroute(outgoing);
    }
    if(historyRisk.has(session) && !routedLocal.has(request) && stateForRequest?.ready && foreground) {
      const s=stateForRequest;
      if(!permitted(s.c) || s.cancelled || s.c.role_id!==role)throw new WorkerFailure("授权已失效。");
      const material=s.locked?"":[s.ledgerCue?.text,expressionContext(s,!s.characterSection),
        s.characterSection,s.baseOnly?"":ephemeralTailContext(s)].filter(Boolean).join("\n");
      const messages=[...(material?[{role:"system",content:material}]:[]),
        {role:"user",content:[{type:"text",text:s.text}]}];
      const localOnly=flags().localOnlyMode || s.privateAttachment || containsSensitiveMaterial(messages);
      const model=localOnly ? routeModel(currentModel(s.agent),false,{sensitive:true},messages):currentModel(s.agent)??request;
      const outgoing={sessionId:sid,messages,...connection(model),signal:request.signal?AbortSignal.any([signal,request.signal]):signal};
      withTail.add(outgoing);
      routedLocal.add(outgoing);
      signal.throwIfAborted();
      return reroute(outgoing);
    }
    const attachTail=!stateForRequest?.baseOnly && !["COMPLY_SILENT","RECALL_SILENT"].includes(stateForRequest?.ledgerCue?.mode) && !withTail.has(request) && !request.purpose && flags().enabled && stateForRequest?.ready &&
      stateForRequest.c.role_id===activeRole() && isMainChat(stateForRequest.agent) &&
      !isEggSession(String(request.sessionId)) && !groundedReplies.has(request.signal) && Array.isArray(request.messages);
    const live=request.messages?.at(-1);
    const tail=attachTail && live?.role==="user" && (!live.source?.kind || live.source.kind==="user")
      ?ephemeralTailContext(stateForRequest):"";
    const messages=tail?[...request.messages.slice(0,-1),{role:"user",content:[{type:"text",text:tail}]},live]:request.messages;
    const sensitive=stateForRequest?.privateAttachment || containsSensitiveMaterial([messages,stateForRequest?.text]);
    // The egg middleware consumes the host envelope and constructs its isolated request.
    if(isEggSession(String(request.sessionId)) && !request.purpose)return next();
    if(flags().localOnlyMode || sensitive){
      const selected=currentModel(stateForRequest?.agent);
      const effective=!routedLocal.has(request) && selected?.provider===request.provider && selected?.model===request.model
        ? {...selected,...request} : request;
      const local=routeModel(effective,false,{isEgg:isEggSession(String(request.sessionId)),sensitive},messages);
      if(request.provider!==local.provider || request.model!==local.model || !isLocalModel(effective) || request.headers || request.providerOptions){
        const {headers,host,baseUrl,baseURL,providerOptions,...clean}=request;
        const nextReq={...clean,messages,...connection(local)};
        if(tail || withTail.has(request))withTail.add(nextReq);
        routedLocal.add(nextReq);
        return reroute(nextReq);
      }
    }
    if(tail){
      const outgoing={...request,messages};
      withTail.add(outgoing);
      return reroute(outgoing);
    }
    if((request.purpose && !grounded) || !flags().enabled)return next();
    if(scope && (controlled(scope) || scope==="OPEN_DIALOGUE" && s?.historyDependency==="OPTIONAL"))return next();
    const reply = groundedReplies.get(request.signal);
    if(!reply || reply.sid!==request.sessionId || states.get(reply.sid)!==reply.state) {
      const state=states.get(request.sessionId);
      const historyQuotes=grounded?userQuotes(state):undefined;
      const visibleQuotes=state?.prepared.mood_cause_visible ? (state.prepared.emotion_causes??[]).filter((row:any)=>
        state.injectedMoodCauses?.some((sent:any)=>row.ref===sent.ref && row.label===sent.label)).map((row:any)=>row.quote) : [];
      if(historyQuotes)visibleQuotes.push(...historyQuotes);
      if(!expressionGuard && config.yellowRedGuard!==false && state?.ready && state.c.role_id===activeRole() && isMainChat(state.agent)){
        const selected=currentModel(state.agent);
        const effective=selected?.provider===request.provider && selected?.model===request.model?{...selected,...request}:request;
        return yellowRedStream(next(),state,{config,request,witnesses:visibleQuotes,local:flags().localOnlyMode || isLocalModel(effective),
          tallyQuotes:historyQuotes && asksForTally(state.text)?historyQuotes:undefined,
          count:(key:string)=>record(state,key),retry:(messages:any[],signal:AbortSignal)=>
            ctx.llm.stream({...connection(effective),sessionId:request.sessionId,purpose:"persona-yellow-retry",messages,signal})});
      }
      if(state?.ready && state.c.role_id===activeRole() && isMainChat(state.agent) &&
          state.prepared.care_state?.active && state.prepared.care_state.severity==="acute")
        return cleanProtocolStream(next(),visibleQuotes,true);
      if(!expressionGuard)
        return state?.ready && state.c.role_id===activeRole() && isMainChat(state.agent) ? cleanProtocolStream(next(),visibleQuotes) : next();
      if(!state?.ready || state.c.role_id!==activeRole() || !isMainChat(state.agent) || wantsFiction(state.text))return next();
      const storageOnly=state.prepared.verified_answer?.render_mode!=="conversational" && (!state.prepared.roleplay_active || !state.prepared.profile_text);
      if(storageOnly && !state.memoryAction && !asksForMemoryWrite(state.text))
        return grounded?cleanProtocolStream(next(),visibleQuotes):next();
      const send=(job:any)=>{
        const signals=[backgroundAbort.signal,AbortSignal.timeout(14000)];
        if(request.signal)signals.push(request.signal);
        return selectedSender(routeModel(request,false,{sensitive},job.messages),metric,AbortSignal.any(signals))(job);
      };
      const stream=ordinaryStream(next(),state,send,request.signal,storageOnly);
      return visibleQuotes.length?cleanProtocolStream(stream,visibleQuotes):stream;
    }
    return (async function* () {
      request.signal.throwIfAborted();
      const state=reply.state, answer=state.prepared.verified_answer;
      const profile=state.prepared.roleplay_active ? state.prepared.profile_text : "";
      // The current foreground selection also voices recalled facts. Its constrained response
      // cannot call tools, see private sessions or overwrite a timestamp supplied by the service.
      let usage;
      const send=(job:any)=>selectedSender(routeModel(request,false,{sensitive},job.messages),(entry:any)=>{
        metric(entry); usage=entry.usage;
      },AbortSignal.any([request.signal,backgroundAbort.signal]))(job);
      const evidence=JSON.parse(JSON.stringify(answer,(_,v)=>typeof v==="string"?safeMaterialText(v):v));
      const text=await characterReply(evidence,profile,state.text,send,safeMaterialText(state.prepared.emotion_text));
      request.signal.throwIfAborted();
      if (!flags().enabled || states.get(reply.sid)!==state) throw new WorkerFailure("这次记忆查询已结束。");
      yield {type:"block-start",index:0,blockType:"text"};
      yield {type:"text-delta",index:0,text};
      yield {type:"block-end",index:0,block:{type:"text",text}};
      yield {type:"finish",reason:{kind:"stop"},...(usage?{usage}:{})};
    })();
    };
    if(nested)return invoke();
    async function* checkedStream(check:()=>Promise<boolean>,start=invoke){
      if(!await check())return;
      for await(const frame of start()){
        if(!await check())return;
        yield frame;
      }
    }
    if(s){
      const header=()=>resolveTrustedPermissions(s.agent.session.header);
      const initial=header(),generation=s.c?.governance;
      const unchanged=()=>{
        const current=header();
        return (!permitted(s.c) || permitted(current)) && current.audience_context===initial.audience_context &&
          current.local_judgment===initial.local_judgment;
      };
      const live=()=>!signal.aborted && !s.cancelled &&
        ((used?tool:s.ledgerCue)?.evidence_status!=="EXTERNAL_REFERENCE_ONLY" || !grounded || hostToolsOpen(flags())) && states.get(sid)===active && role===activeRole() &&
        String(request.sessionId)===sid && String(s.agent.session.id)===sid && isMainChat(s.agent) &&
        unchanged() && s.locked===locked && s.toolCue===tool && s.inventoryToolUsed===used &&
        (prepared ? s.ready && flags().enabled && s.c.role_id===role &&
          JSON.stringify(s.c.runtime)===JSON.stringify(authority.ticket(s.c)) : inputs.get(sid)===input);
      const recheck=async()=>{
        if(!live())return false;
        if(generation!==undefined || s.recallIntent){
          // Recheck the same authorized input. An empty query would check a
          // different privacy decision (and always report a quiet turn).
          const latest=await fg.call("ledger.privacy",s.c,{text:permitted(s.c)?s.text:""});
          if(latest?.locked!==s.privacyLocked || latest.governance!==generation)return false;
          if(s.planDigest && (latest.plan_digest!==s.planDigest || latest.history_dependency!==s.historyDependency))return false;
          if(s.recallIntent && (latest.recall_gate?.version!==1 || latest.recall_gate.intent!==s.recallIntent))return false;
        }
        return live() && scope===responseScope(s,delivered());
      };
      // RPC faults can be answered without a provider. Policy silence still
      // exercises the isolated local transport when one is available.
      const shortCircuit=!!s.rpcFailed || !!locked && (s.recallIntent==="RECALL" || s.inventoryIntent || s.historyDependency==="REQUIRED" || historyDependent(s.text)) &&
        ![configuredLocal(),currentModel(s.agent)].some(m=>m?.provider && m?.model && !/embed/i.test(m.model) && isLocalModel(m));
      const start=()=>{
        metric({purpose:"delivery",responseScope:scope,recallIntent:s.recallIntent,
          inventoryIntent:!!s.inventoryIntent,shortCircuit});
        if(grounded)return invoke();
        const source=shortCircuit?[{type:"finish",reason:{kind:"stop"}}]:invoke();
        return inventoryStream(source,s,{scope,live,recheck,shortCircuit});
      };
      // Ordinary recall uses the expression guards and revalidates the
      // delivered evidence as well as permissions before each frame.
      if(grounded)return checkedStream(recheck,start);
      if(generation===undefined && !s.recallIntent && live() && !shortCircuit){
        try{return start();}catch(error){
          if(error instanceof WorkerFailure)throw error;
          return [];
        }
      }
      return (async function*(){
        try {
          if(await recheck())yield* start();
        } catch {return;}
      })();
    }
    if(active?.c.governance!==undefined && !active.locked && !request.purpose){
      const check=async()=>{
        signal.throwIfAborted();
        const latest=await fg.call("ledger.privacy",active.c,{text:""});
        if(latest.locked || latest.governance!==active.c.governance || active.cancelled)
          throw new WorkerFailure("记忆来源权限已改变。");
        signal.throwIfAborted();
        return true;
      };
      return checkedStream(check);
    }
    const result=invoke();
    if(!result?.[Symbol.asyncIterator])return result;
    return (async function*(){
      signal.throwIfAborted();
      for await(const chunk of result){
        signal.throwIfAborted();
        yield chunk;
      }
    })();
  },{prepend:true});
  async function manageRoles(input:any) {
    panelContext("roles");
    if(!roles) throw new Error("角色管理不可用。");
    if(managing) throw new Error("正在切换角色，请稍后重试。");
    const before=activeRole();
    const change=input.action==="create" || input.action==="switch" || input.action==="delete" && input.id===before;
    if(change && (preparing || states.size || saving)) throw new Error("请等当前回复或设置保存完成后再切换角色。");
    if(change) managing=true;
    try {
      if(change){
        await Promise.allSettled(flushes.values());
        if(pendingAuto) await drainAuto();
      }
      if(input.action==="delete") await ongoing.get(input.id)?.catch(muted);
      const result=await roles.action(input);
      if(before!==activeRole()){
        for(const {agent} of [...restrictions.values()]) restrict(agent);
        await config.moodClock?.refresh();
        claimed.clear();arrivalTimes.clear();status="";nextBackfill=0;
        if(input.fromSessionId) {
          try { result.sessionId=await roles.newChat(ctx,input.fromSessionId); }
          catch { result.chatHint="已切换角色，请从工作区新建对话。"; }
        }
      }
      return result;
    } finally {if(change){managing=false;config.embeddingStartup?.restart();resume?.wake();}}
  }
  function panelContext(turn:string) {
    const c=trusted("settings-panel",turn,"worker");
    if (c.audience_context!=="private" || c.local_judgment!=="ok")throw new WorkerFailure("面板需要本机独处授权。");
    return c;
  }
  if (settings) attachPanel(ctx, {
    ...(roles?{roles:manageRoles}:{}),
    starGraph:async(input:any)=>{
      panelContext("star-graph");
      await roles?.refresh?.();
      if (!flags().enabled || input.roleId && input.roleId!==activeRole()) throw new Error("请在已启用的当前角色下读取星图。");
      const cap=Number(input.read_cap ?? 128);
      const seeds=input.seed_entities;
      if (!Number.isInteger(cap) || seeds!==undefined && (!Array.isArray(seeds) || seeds.length>128 ||
          seeds.some(s=>typeof s!=="string" || !s.trim() || s.length>256))) throw new Error("星图查询参数无效。");
      return fg.call("ledger.star_graph",panelContext("star-graph"),{
        read_cap:Math.max(1,Math.min(128,cap)),...(seeds===undefined?{}:{seed_entities:seeds})});
    },
    basis:async(input:any)=>{
      await flushes.get(input.session)?.catch(muted);
      if(!flags().enabled || input.roleId && input.roleId!==activeRole())throw new Error("请在所属角色下查看回复依据。");
      return fg.call("reply.basis",panelContext("basis"),input);
    },
    replay:()=>fg.call("lab.replay",panelContext("weekly-replay"),{}),
    read:async() => {
      panelContext("settings");
      await roles?.refresh?.();
      return {...settings.read(),status,...(roles?{queue:await queue(activeRole())}:{})};
    },
    lab:async(input:any) => {
      panelContext("preview");
      await roles?.refresh?.();
      if(input.roleId && input.roleId!==activeRole()) throw new Error("角色已切换，请重新计算。");
      return fg.call("lab.preview",panelContext("preview"),input);
    },
    save:async(input:any) => {
      panelContext("settings");
      if(managing) throw new Error("角色切换中，请稍后重新载入设置。");
      saving++;
      try {
      validateSwitches(input);
      const before = settings.read();
      const saved = settings.save(input);
      authority.configure(activeRole(),saved);
      if(saved.privacyMode!==before.privacyMode || saved.autoConsolidate!==before.autoConsolidate || saved.localOnlyMode!==before.localOnlyMode){
        await config.moodClock?.refresh();
        if(automatic(activeRole()))resume?.wake();
      }
      if (saved.privacyMode!==before.privacyMode || saved.enabled!==before.enabled || saved.allowHostTools!==before.allowHostTools || saved.localOnlyMode!==before.localOnlyMode) {
        for (const {agent} of restrictions.values()) restrict(agent);
      }
      if (saved.enabled !== before.enabled) {
        await config.moodClock?.refresh();
        if (!saved.enabled) {
          resume?.cancel();
          backgroundAbort.abort(); backgroundAbort = new AbortController();
          pendingAuto = undefined; unscheduledTurns=0; clearTimeout(timer); timer = undefined;
          states.clear(); claimed.clear(); arrivalTimes.clear(); status = "已停用。";
        } else resume?.wake();
      }
      if (automatic(activeRole()) && !saved.text.trim() && (before.text.trim() || input.reloadFile)) {
        await bg.call("maintenance.run",trusted("settings-panel","clear","worker"),{reason:"clear_initial"});
        status = "已清空初始身份，记忆和历史版本已保留。";
      } else if (automatic(activeRole()) && saved.text.trim() &&
          (saved.text !== before.text || saved.enabled !== before.enabled || input.reloadFile || status.includes("失败"))) {
          await ongoing.get(activeRole())?.catch(() => {});
        try {
          const agent = [...restrictions.values()].map(x=>x.agent).find(isMainChat);
          await schedule({c:trusted("settings-panel","profile","worker")},agent,"settings");
          status = "人设已保存并完成发布。";
        } catch (error) { status = "手稿已保存。"+(error instanceof WorkerFailure ? error.message : "下次对话后会重试整理。"); }
      }
      return {...settings.read(),status,...(roles?{queue:await queue(activeRole())}:{})};
      } finally {if(--saving===0)config.embeddingStartup?.restart();}
    },
  });
  ctx.on("dispose", async () => {
    config.embeddingStartup?.stop();
    for (const {release} of restrictions.values()) release?.();
    restrictions.clear();
    resume?.stop();
    config.moodClock?.stop();
    await Promise.allSettled(flushes.values());
    await drainAuto();
    await Promise.allSettled(jobs);
    await config.embeddingStartup?.drain();
    await Promise.allSettled(indexUpdates);
    await Promise.all([fg.close(),...(bg===fg ? [] : [bg.close()])]);
  });
}
