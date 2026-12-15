import { createHash, randomUUID } from "node:crypto";
import { resolve } from "node:path";
import { appendFileSync, mkdirSync, readFileSync } from "node:fs";
import { MemoryClient } from "./host/client.ts";
import { RuntimeAuthority } from "./host/runtime-authority.ts";
import { permitted,resolveTrustedPermissions } from "./host/permissions.ts";
import { attach } from "./host/plugin.ts";
import { resolveDeployment } from "./host/deployment.ts";
import { characters } from "./host/characters.ts";
import { moodClock } from "./host/mood-clock.ts";

export { MemoryClient };
export const name = "persona-memory";
export const inject = ["loader","llm","tools","systemPrompt","agents","sessions","commands"];

// A single serial pump coalesces synchronous saves. A superseded run can
// finish its outstanding call, but never adopt its successor's authority.
export function startupCoordinator(authority:RuntimeAuthority, roles:any, config:any,
    fg:any, bg:any, metric:any, ready:Promise<any>) {
  const session_id="startup";
  let stopped=false, pending=false, last="", active:any;
  let pump:Promise<void>|undefined;
  const auth=()=>resolveTrustedPermissions(config.startupPermissions);
  const sessionKey=(role:string)=>createHash("sha256").update(JSON.stringify([role,session_id])).digest("hex");
  function observe() {
    const role_id=roles.active(), d=authority.doc;
    const ticket=authority.ticket({role_id,session_id,turn_id:"prewarm"});
    const flags=roles.settings.flags();
    const session=d.sessions[sessionKey(role_id)];
    return {role_id,runtime_id:ticket.runtime_id,global_generation:ticket.global_generation,
      role_generation:ticket.role_generation,startup_session_generation:ticket.session_generation,
      enabled:flags.enabled===true && d.enabled,privacyMode:flags.privacyMode || d.privacyMode,
      localOnlyMode:flags.localOnlyMode,autoConsolidate:flags.autoConsolidate,
      authorized:permitted(config.startupPermissions) && permitted(auth()) && (!session || permitted(session)),
      ledger:config.v2LedgerSync!==false};
  }
  function reason(run:any, now:any) {
    if(stopped)return "CANCELLED_DISPOSE";
    if(now.role_id!==run.capture.role_id)return "CANCELLED_ROLE_CHANGED";
    if(now.privacyMode)return "CANCELLED_PRIVACY";
    if(!now.enabled)return "CANCELLED_DISABLED";
    if(!now.authorized || JSON.stringify(now)!==run.key)return "CANCELLED_GENERATION_CHANGED";
    return "";
  }
  function audit(run:any,outcome:string,code?:string) {
    metric?.({startup_run_id:run.id,role:run.capture.role_id,step:run.step,
      captured_generation:run.capture,observed_generation:observe(),outcome,reason:outcome,
      rpc_error_code:code??null});
  }
  // The worker checks this session generation at commit as well as send.
  // Role switches and disposal need their own invalidation even if no
  // switch in the role policy changed.
  function invalidate(run:any) {
    const role=run.capture.role_id, sessions=authority.doc.sessions, key=sessionKey(role);
    const prior=sessions[key]??auth();
    sessions[key]={...prior,session_generation:(prior.session_generation??0)+1};
    authority.changed(role,session_id);
  }
  async function execute(run:any) {
    let space:any;
    for(const [step,turn_id] of [["embedding.prewarm","prewarm"],["embedding.sync","sync"],
        ["embedding.backfill","backfill"],["ledger.sync_index","ledger-sync"]]){
      run.step=step;
      const cancelled=run.cancelled || reason(run,observe());
      if(cancelled){audit(run,cancelled);return;}
      if(step==="ledger.sync_index" && !run.capture.ledger)return;
      if(step==="embedding.sync" && !space)continue;
      const c={...auth(),role_id:run.capture.role_id,session_id,turn_id,origin:"worker"};
      const context={...c,runtime:authority.ticket(c)};
      try {
        authority.check(context,step);
        const payload=step==="embedding.sync"?{model_space:space}:step==="embedding.backfill"?
          {max_docs:32}:step==="ledger.sync_index"?{batch_size:16}:{};
        const result=await (step==="embedding.sync"?fg:bg).call(step,context,payload);
        const stale=run.cancelled || reason(run,observe());
        if(stale){audit(run,stale);return;}
        authority.check(context,step);
        if(result?.retrieval_status==="POLICY_BLOCKED" || result?.provider_status==="POLICY_DISABLED"){
          audit(run,"FAILED_AUTHORITY","denied");return;
        }
        if(result?.ready===false || result?.provider_status==="FAILED" || result?.provider==="unavailable"){
          audit(run,"FAILED_PROVIDER",result?.error_code);return;
        }
        if(step==="embedding.prewarm"){
          if(result?.ready!==true){audit(run,"FAILED_PROVIDER",result?.error_code);return;}
          if(Array.isArray(result.model_space))space=result.model_space;
        }
        audit(run,"COMPLETED");
      } catch(error:any) {
        const code=error?.code;
        const stale=run.cancelled || reason(run,observe());
        audit(run,stale || (code==="denied"?"FAILED_AUTHORITY":
          code==="provider_unavailable"?"FAILED_PROVIDER":"FAILED_RPC"),code);
        return;
      }
    }
  }
  async function reconcile() {
    await ready;
    while(pending && !stopped){
      pending=false;
      const capture=observe(), key=JSON.stringify(capture);
      if(last===key)continue;
      last=key;
      if(!capture.enabled || capture.privacyMode || !capture.authorized)continue;
      active={capture,key,id:randomUUID()};
      try {await execute(active);} finally {active=undefined;}
    }
  }
  function restart() {
    if(stopped)return;
    if(active && !active.cancelled){
      active.cancelled=reason(active,observe());
      if(active.cancelled==="CANCELLED_ROLE_CHANGED")invalidate(active);
    }
    pending=true;
    if(!pump)pump=Promise.resolve().then(reconcile).finally(()=>{
      pump=undefined;
      if(pending && !stopped)restart();
    });
  }
  function changed(role?:string,sid?:string) {
    if((!role || role===roles.active()) && (!sid || sid===session_id))restart();
  }
  authority.listeners.add(changed);
  restart();
  return {restart,async drain(){while(pump)await pump;},stop(){
    if(stopped)return;
    stopped=true;
    pending=false;
    authority.listeners.delete(changed);
    if(active && !active.cancelled){
      active.cancelled="CANCELLED_DISPOSE";
      invalidate(active);
    }
  }};
}

export async function apply(ctx: any, config: any = {}) {
  const deployment = await resolveDeployment(ctx,config,import.meta.url);
  if (!deployment) return;
  const {root,data,python} = deployment;
  const topicTable = JSON.parse(readFileSync(resolve(root,"persona_memory/retrieval/topics.json"),"utf8").replace(/^\uFEFF/,""));
  // A persistent Python worker must not hold the installed package directory open on Windows.
  mkdirSync(data,{recursive:true});
  const authority=new RuntimeAuthority(data,config.v2LedgerRecall ?? true);
  const options = {authority,command:python,cwd:data,args:["-B","-X","utf8","-P","-c",
    "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('persona_memory',run_name='__main__')",
    root,"serve","--db",resolve(data,"memory.sqlite3"),"--workspace",resolve(data,"roles")]};
  const pythonEnv = config.pythonEnv ?? {};
  const fgClient = new MemoryClient({...options,timeoutMs:config.fgTimeoutMs ?? 30_000,
    env:{...pythonEnv,PERSONA_MEMORY_ONLINE_QUERY_ONLY:"1"}});
  const bgClient = new MemoryClient({...options,timeoutMs:config.bgTimeoutMs ?? 90_000,
    env:{...pythonEnv,PERSONA_MEMORY_ONLINE_QUERY_ONLY:"0"}});
  const metrics = config.metricsFile ?? process.env.PERSONA_MEMORY_METRICS;
  const metric = metrics ? (row:any) => appendFileSync(metrics, JSON.stringify(row)+"\n","utf8") : undefined;
  try {
    const roles=await characters(fgClient,data,config.roleId ?? "role-a",authority);
    const auth=resolveTrustedPermissions(config.startupPermissions);
    const ready=()=>permitted(auth) && roles.settings.flags().enabled && !roles.settings.flags().privacyMode;
    const clock=moodClock(bgClient,()=>ready() && roles.settings.flags().autoConsolidate ? roles.active() : undefined);
    const refresh=clock.refresh();
    const embeddingStartup=startupCoordinator(authority,roles,config,fgClient,bgClient,metric,refresh);
    attach(ctx,fgClient,{...config,authority,v2LedgerSync:config.v2LedgerSync ?? true,
      v2LedgerRecall:config.v2LedgerRecall ?? true,bgClient,embeddingStartup,roles,settings:roles.settings,moodClock:clock,metric,
      topics:topicTable.topics.map((t:any)=>t.key)});
    await refresh;
  } catch (error) {
    await Promise.all([fgClient.close(),bgClient.close()]);
    throw error;
  }
}
