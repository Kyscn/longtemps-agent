import { resolve } from "node:path";
import { appendFileSync, mkdirSync, readFileSync } from "node:fs";
import { MemoryClient } from "./host/client.ts";
import { attach } from "./host/plugin.ts";
import { resolveDeployment } from "./host/deployment.ts";
import { characters } from "./host/characters.ts";
import { moodClock } from "./host/mood-clock.ts";

export { MemoryClient };
export const name = "persona-memory";
export const inject = ["loader","llm","tools","systemPrompt","agents","sessions","commands"];

export async function apply(ctx: any, config: any = {}) {
  const deployment = await resolveDeployment(ctx,config,import.meta.url);
  if (!deployment) return;
  const {root,data,python} = deployment;
  const topicTable = JSON.parse(readFileSync(resolve(root,"persona_memory/retrieval/topics.json"),"utf8").replace(/^\uFEFF/,""));
  // A persistent Python worker must not hold the installed package directory open on Windows.
  mkdirSync(data,{recursive:true});
  const options = {command:python,cwd:data,args:["-B","-P","-c",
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
    const roles=await characters(fgClient,data,config.roleId ?? "role-a");
    const clock=moodClock(bgClient,()=>roles.settings.flags().enabled ? roles.active() : undefined);
    const refresh=clock.refresh();
    const embeddingStartup=refresh.then(async () => {
      const startup={role_id:roles.active(),session_id:"startup",turn_id:"prewarm",origin:"worker"};
      const warmed=await bgClient.call("embedding.prewarm",startup,{});
      if(warmed?.ready && Array.isArray(warmed.model_space))
        void fgClient.call("embedding.sync",startup,{model_space:warmed.model_space}).catch(()=>{});
      if (roles.settings.flags().enabled)
        await bgClient.call("embedding.backfill",{...startup,role_id:roles.active(),turn_id:"backfill"},{max_docs:32});
    }).catch(() => {});
    attach(ctx,fgClient,{...config,bgClient,embeddingStartup,roles,settings:roles.settings,moodClock:clock,metric,
      topics:topicTable.topics.map((t:any)=>t.key)});
    await refresh;
  } catch (error) {
    await Promise.all([fgClient.close(),bgClient.close()]);
    throw error;
  }
}
