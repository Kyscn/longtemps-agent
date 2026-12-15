import { validateSwitches,resolveTrustedPermissions } from "./permissions.ts";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { spawn } from "node:child_process";
import { createSettings, replace } from "./settings.ts";

const conflict=(msg:string)=>Object.assign(new Error(msg),{code:"conflict"});
function openFolder(path:string) {
  const program=process.platform==="win32"?"explorer.exe":process.platform==="darwin"?"open":"xdg-open";
  return new Promise<void>((done,fail)=>{
    const child=spawn(program,[path],{stdio:"ignore",shell:false,windowsHide:true});
    child.once("error",fail); child.once("spawn",()=>{child.unref();done();});
  });
}
function hasHistory(session:any,messageId?:string) {
  for(const seq of session?.surface?.nodes??[]) {
    // A slash command can be invoked through a narrower session facade than agent/pre-step.
    // Treat opaque pre-existing history conservatively; a persisted session owner wins at the service.
    if(typeof session.eventAt!=="function") return true;
    const e=session.eventAt(seq),message=e?.data?.message;
    if (e?.type==="assistant/message" || e?.type==="user/message" && message?.source?.kind==="user" &&
        message.id!==messageId) return true;
  }
  return false;
}
export async function characters(client:any,data:string,initial:string,authority?:any) {
  const admin={...resolveTrustedPermissions(),role_id:initial,session_id:"settings-panel",turn_id:"roles",origin:"worker"};
  const call=(input:any)=>client.call("role.manage",admin,input);
  let catalog=await call({action:"list"});
  function updateCatalog(value:any) {
    if(value.roles && value.revision>=catalog.revision) catalog=value;
    return catalog;
  }
  const refresh=async()=>updateCatalog(await call({action:"list"}));
  const active=()=>catalog.active;
  const globalPath=resolve(data,"plugin-control","switches.json");
  if(!existsSync(globalPath)){
    const {enabled,eggEnabled}=createSettings(data,initial).flags();
    replace(globalPath,JSON.stringify({enabled,eggEnabled,privacyMode:false}));
  }
  let failed=false;
  const globalFlags=()=>{
    try {
      const source=JSON.parse(readFileSync(globalPath,"utf8"));
      validateSwitches(source);
      return {enabled:source.enabled??true,eggEnabled:source.eggEnabled??true,privacyMode:source.privacyMode??false};
    } catch {return {enabled:false,eggEnabled:false,privacyMode:true};}
  };
  const flagsFor=(role:string)=>{
    const base=createSettings(data,role).flags();
    const f={...base,...globalFlags()};
    return failed || base.corrupt ? {...f,privacyMode:true,enabled:false,localOnlyMode:true,autoConsolidate:false} : f;
  };
  const settings={
    flagsFor,flags:()=>flagsFor(active()),
    read:()=>{
      const base=createSettings(data,active()).read(),flags=flagsFor(active());
      const version=createHash("sha256").update(JSON.stringify([active(),base.version,flags])).digest("hex");
      return {...base,...flags,roleId:active(),version};
    },
    save:(input:any)=>{
      const view=settings.read(), inner=createSettings(data,active());
      if(input.version!==view.version || input.roleId && input.roleId!==active()) throw conflict("角色或设置已变更，请刷新后再保存。");
      validateSwitches(input);
      const desired={...view,...input};
      const {enabled,eggEnabled,privacyMode}=desired;
      const strict={...desired,enabled:enabled && view.enabled,privacyMode:privacyMode || view.privacyMode,
        autoConsolidate:desired.autoConsolidate && view.autoConsolidate,
        localOnlyMode:desired.localOnlyMode || view.localOnlyMode};
      try {
        authority?.configure(active(),strict);
        inner.save({...desired,version:inner.read().version});
        replace(globalPath,JSON.stringify({enabled,eggEnabled,privacyMode}));
        failed=false;
        authority?.configure(active(),desired);
      } catch(error) {
        failed=true;
        authority?.configure(active(),flagsFor(active()));
        throw error;
      }
      return settings.read();
    },
  };
  for(const role of catalog.roles??[])authority?.configure(role.id,flagsFor(role.id));
  authority?.configure(active(),settings.flags());
  const backupPaths=new Set<string>();
  async function action(input:any) {
    if(input.action==="openBackup") {
      if(!backupPaths.has(input.path)) throw new Error("请从本次备份结果打开目录。");
      await openFolder(input.path);return {};
    }
    if(!["list","create","switch","warn","delete","backup","folder"].includes(input.action)) throw new Error("未知角色操作。");
    try {
      const value=await call(input);
      if(value.roles) {
        updateCatalog(value);
        authority?.configure(active(),settings.flags());
        return {...catalog};
      }
      if(input.action==="folder") await openFolder(value.path);
      if(input.action==="backup") backupPaths.add(value.path);
      return value;
    } catch(error:any) {
      if(error.code==="conflict") {await refresh();throw conflict("角色列表已经变更，请刷新后重试。");}
      throw new Error(input.action==="delete"?"删除尚未完成。请核对角色名、目录是否被占用，再试一次。":
        "无法完成角色操作，请检查角色名称和本地目录。");
    }
  }
  async function bind(session:any,role=active(),messageId?:string) {
    let result;
    try {result=await call({action:"bind",id:role,session:session.id,has_history:hasHistory(session,messageId)});}
    catch (error:any) {
      if(error.code!=="conflict") throw error;
      await refresh();
      throw conflict("当前角色已经切换，请在新角色的对话中继续。");
    }
    if(!result.allowed || active()!==role)
      throw conflict("这段聊天属于另一个角色。请切回原角色，或在当前角色的新对话里继续。");
  }
  async function newChat(ctx:any,from:string) {
    const role=active(), previous=ctx.agents.get(from),source=previous?.session;
    const registry=ctx.get?.("workspaceRegistry");
    const list=registry?.list?.()??[];
    const workspace=list.find((w:any)=>w.sessionIds.includes(from))??list.find((w:any)=>source?.header?.cwd===w.path);
    if(!workspace&&!source?.header?.cwd) return null;
    const sid="session-"+randomUUID();
    await bind({id:sid},role);
    const handle=await ctx.agents.create({sessionId:sid,meta:{cwd:workspace?.path??source.header.cwd}});
    const selection=previous?.model?.current();
    if(selection) handle.agent.model.select(selection);
    if(workspace) await workspace.attachSession(sid);
    const name=catalog.roles.find((r:any)=>r.id===role)?.name;
    if(name) ctx.get?.("sessionTitle")?.rename(handle.agent.session,name+" · 新对话");
    return sid;
  }
  return {active,action,bind,newChat,settings,refresh};
}
