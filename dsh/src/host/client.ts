import { resolveTrustedPermissions } from "./permissions.ts";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { createInterface } from "node:readline";

export class MemoryClient {
  child: any = null;
  pending = new Map();
  private exits = new Set<Promise<void>>();
  options: any;
  constructor(options: any) {
    this.options = options;
    options.authority?.listeners.add((role?:string,sid?:string)=>{
      for(const [id,p] of this.pending){
        if(role && p.context.role_id!==role || sid && p.context.session_id!==sid)continue;
        clearTimeout(p.timer);
        this.pending.delete(id);
        p.reject(Object.assign(new Error("权限已变更"),{code:"denied"}));
      }
      if(!role)this.child?.kill();
    });
  }

  private start() {
    if (this.child && !this.child.killed && this.child.exitCode === null) return this.child;
    const o = this.options;
    const child = spawn(o.command ?? "python", o.args, {
      cwd: o.cwd, windowsHide: true, shell: false, stdio: ["pipe", "pipe", "pipe"],
      env: { ...process.env, ...o.env,...o.authority?.env(), PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" },
    });
    this.child = child;
    child.unref();
    const failed = () => {
      if (this.child === child) this.child = null;
      for (const [id, p] of this.pending) {
        if (p.child === child) {
          clearTimeout(p.timer);
          this.pending.delete(id);
          p.reject(Object.assign(new Error("记忆服务连接已中断"), {code:"DISCONNECTED"}));
        }
      }
    };
    child.on("error", failed);
    child.once("exit", failed);
    const exit = new Promise<void>(done => child.once("close", () => { failed(); done(); }));
    this.exits.add(exit);
    void exit.then(() => this.exits.delete(exit));
    child.stdin.on("error", () => { failed(); child.kill(); });
    child.stderr.resume(); // Never forward service diagnostics into public sessions.
    const lines = createInterface({input: child.stdout, crlfDelay: Infinity});
    const disconnected = () => {
      if (this.child === child) { failed(); child.kill(); }
    };
    child.stdout.on("error", disconnected);
    lines.on("error", disconnected);
    lines.once("close", disconnected);
    lines.on("line", line => {
      let response;
      try { response = JSON.parse(line); } catch { failed(); child.kill(); return; }
      const p = this.pending.get(response.request_id);
      if (!p || p.child !== child) return;
      this.pending.delete(response.request_id);
      clearTimeout(p.timer);
      if (!this.pending.size) for (const pipe of child.stdio) pipe?.unref?.();
      try {this.options.authority?.check(p.context,p.method);} catch(error){p.reject(error);return;}
      if (response.type !== "response" || response.contract !== "1.0") p.reject(Object.assign(new Error("协议版本错误"), {code:"PROTOCOL"}));
      else if (response.ok === true) p.resolve(response.result);
      else p.reject(Object.assign(new Error("记忆服务未执行操作"), {code: response.error?.code,
        ...(p.method==="job.complete" && p.origin==="worker" && response.error?.code==="invalid_input"
          ? {diagnostic:String(response.error?.diagnostic ?? "输出未通过校验").slice(0,400),
             validationKind:response.error?.validation_kind} : {})}));
    });
    return child;
  }

  call(method: string, context: object = {}, payload: object = {}) {
    const a=this.options.authority;
    if(a && method!=="health"){
      context={...context,...resolveTrustedPermissions(context),runtime:(context as any).runtime??a.ticket(context)};
      try {a.check(context,method);} catch(error){return Promise.reject(error);}
    }
    const child = this.start();
    const request_id = randomUUID();
    return new Promise<any>((resolve, reject) => {
      for (const pipe of child.stdio) pipe?.ref?.();
      const timer = setTimeout(() => {
        this.pending.delete(request_id);
        if (this.child === child) this.child = null;
        child.kill();
        reject(Object.assign(new Error("记忆服务未在时限内应答"), {code:"TIMEOUT"}));
      }, this.options.timeoutMs ?? 30_000);
      this.pending.set(request_id, {resolve, reject, timer, child, method, context, origin:(context as any).origin});
      child.stdin.write(JSON.stringify({type:"request", contract:"1.0", request_id, method, context, payload}) + "\n");
    });
  }

  close() {
    const child = this.child;
    this.child = null;
    if (child) {
      child.ref();
      const timer=setTimeout(() => child.kill(),1000);
      child.once("close",() => clearTimeout(timer));
      child.stdin.end();
    }
    return Promise.all(this.exits).then(() => {});
  }
}
