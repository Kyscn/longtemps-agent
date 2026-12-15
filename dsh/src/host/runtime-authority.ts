import { createHash,randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { replace } from "./settings.ts";
import { permitted,resolveTrustedPermissions } from "./permissions.ts";

const key=(...ids:string[])=>createHash("sha256").update(JSON.stringify(ids)).digest("hex");
const revoked=()=>Object.assign(new Error("权限已变更"),{code:"denied"});
const readDelays=[2,4,8];

function readAuthorityFile(file:string) {
  let deadline:number|undefined, sleeper:Int32Array|undefined;
  for(let attempt=0;;attempt++) {
    try {
      return readFileSync(file,"utf8");
    } catch(error:any) {
      if(process.platform!=="win32" || !["EPERM","EACCES","EBUSY"].includes(error?.code)
          || attempt>=readDelays.length) throw error;
      deadline??=performance.now()+20;
      sleeper??=new Int32Array(new SharedArrayBuffer(4));
      const delay=readDelays[attempt];
      if(performance.now()+delay>=deadline) throw error;
      Atomics.wait(sleeper,0,0,delay);
      if(performance.now()>=deadline) throw error;
    }
  }
}

export class RuntimeAuthority {
  file?:string;
  doc:any={runtime_id:randomUUID(),global_generation:0,enabled:true,privacyMode:false,
    roles:{},sessions:{},turns:{}};
  listeners=new Set<(role?:string,sid?:string)=>void>();
  constructor(data?:string,ledger=true) {
    this.doc.recall_backend=ledger?"ledger":"legacy";
    if(data) this.file=resolve(data,"plugin-control","runtime.json");
    this.publish();
  }
  env() {
    return {LONGTEMPS_AUTH_FILE:this.file,LONGTEMPS_RUNTIME:this.doc.runtime_id};
  }
  publish() {
    if(this.file)replace(this.file,JSON.stringify(this.doc));
  }
  changed(role?:string,sid?:string) {
    try {this.publish();} finally {for(const notify of this.listeners)notify(role,sid);}
  }
  configure(role:string,f:any) {
    const id=key(role),old=this.doc.roles[id];
    const next={allowHostTools:f.allowHostTools===true,localOnlyMode:f.localOnlyMode===true,autoConsolidate:f.autoConsolidate!==false};
    const global=this.doc.privacyMode!==!!f.privacyMode || this.doc.enabled!==f.enabled;
    const scoped=old && (old.allowHostTools!==next.allowHostTools || old.localOnlyMode!==next.localOnlyMode || old.autoConsolidate!==next.autoConsolidate);
    if(old && !global && !scoped)return;
    this.doc.enabled=f.enabled;
    this.doc.privacyMode=!!f.privacyMode;
    if(global)this.doc.global_generation++;
    this.doc.roles[id]={...next,role_generation:(old?.role_generation??0)+(scoped?1:0)};
    if(global || scoped)this.changed(global?undefined:role);
    else this.publish();
  }
  observe(role:string,sid:string,turn:string,auth:any) {
    const sk=key(role,sid),tk=key(role,sid,turn);
    const prev=this.doc.sessions[sk],old=this.doc.turns[tk];
    const merged=resolveTrustedPermissions(old,auth);
    if(!permitted(merged) && (!old || old.audience_context!==merged.audience_context || old.local_judgment!==merged.local_judgment)){
      this.doc.sessions[sk]={session_generation:(prev?.session_generation??0)+1,...merged};
      this.doc.turns[tk]={turn_generation:(old?.turn_generation??0)+1,...merged};
      this.changed(role,sid);
    } else if(permitted(merged) && prev && !permitted(prev)){
      this.doc.sessions[sk]={session_generation:prev.session_generation+1,...merged};
      this.changed(role,sid);
    }
    return merged;
  }
  manualTicket(c:any, release=false) {
    const id=key(c.role_id,c.session_id,c.turn_id);
    this.doc.manual??={};
    if(release) delete this.doc.manual[id];
    else this.doc.manual[id]=randomUUID();
    this.publish();
    return this.doc.manual[id];
  }
  ticket(c:any) {
    const {role_id:r,session_id:s,turn_id:t}=c,d=this.doc;
    return {runtime_id:d.runtime_id,global_generation:d.global_generation,
      role_generation:d.roles[key(r)]?.role_generation??0,
      session_generation:d.sessions[key(r,s)]?.session_generation??0,
      turn_generation:d.turns[key(r,s,t)]?.turn_generation??0};
  }
  check(c:any,method:string) {
    if(method==="health")return;
    try {
      if(this.file && readAuthorityFile(this.file)!==JSON.stringify(this.doc))throw revoked();
    } catch {throw revoked();}
    if(JSON.stringify(c.runtime)!==JSON.stringify(this.ticket(c)))throw revoked();
    if(method==="role.manage")return;
    const d=this.doc,r=d.roles[key(c.role_id)];
    if(!d.enabled || d.privacyMode || !r || (!permitted(c) && !["ledger.privacy","ledger.ingest_turn","ledger.sync_index"].includes(method)))throw revoked();
    if(c.manual && (!c.manual_ticket || c.manual_ticket!==d.manual?.[key(c.role_id,c.session_id,c.turn_id)]))throw revoked();
    if(method==="ledger.append_annotation" && c.origin!=="worker")throw revoked();
    if(!r.autoConsolidate && c.manual!==true && (method==="ledger.append_annotation" || method.startsWith("job.") || method==="maintenance.run" || method==="emotion.settle"))throw revoked();
  }
}
