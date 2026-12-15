import { validateSwitches } from "./permissions.ts";
import { createHash, randomUUID } from "node:crypto";
import { closeSync, openSync, mkdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, isAbsolute, resolve } from "node:path";

function readOptional(path: string) {
  try { return readFileSync(path); }
  catch (error: any) { if (error.code === "ENOENT") return null; throw error; }
}

export function replace(path: string, bytes: any) {
  mkdirSync(dirname(path), {recursive:true});
  const temporary = path + "." + randomUUID() + ".tmp";
  let owned=false,published=false;
  try {
    const fd=openSync(temporary,"wx",0o600);
    owned=true;
    try { writeFileSync(fd,bytes); }
    catch(error) {
      try { closeSync(fd); } catch { /* preserve the write error */ }
      throw error;
    }
    closeSync(fd);
    const delays=[4,8,16,32,64,128];
    const deadline=performance.now()+300;
    for(let i=0;;i++){
      try {
        renameSync(temporary,path);
        published=true;
        return;
      } catch(error:any) {
        if(process.platform!=="win32" || !["EPERM","EACCES","EBUSY"].includes(error.code) ||
            i>=delays.length || performance.now()+delays[i]>deadline)throw error;
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,delays[i]);
      }
    }
  } finally {
    if(owned && !published){
      try { unlinkSync(temporary); } catch { /* preserve the publication error */ }
    }
  }
}

// The existing hand-editable manuscript is the source of truth for both install methods.
export function createSettings(data: string, role: string) {
  if (typeof role !== "string" || role.length > 128 || !/^[\p{L}\p{N}_.-]+$/u.test(role) ||
      role==="." || role===".." || role.endsWith(".") || /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(role))
    throw new Error("角色标识无效。");
  const manuscript = resolve(data,"roles","角色资料",role,"人设","初始设定","初始人设.md");
  const path = resolve(data,"plugin-settings",role+".json");
  const defaults = {enabled:true, eggEnabled:true, allowHostTools:true, localOnlyMode:false, autoConsolidate:true, source:"text", path:""};
  const decoder = new TextDecoder("utf-8",{fatal:true});
  function flags() {
    try {
      const raw=readOptional(path);
      const disk=raw ? JSON.parse(decoder.decode(raw)) : {};
      validateSwitches(disk);
      if(("source" in disk && !["text","file"].includes(disk.source)) ||
         ("path" in disk && typeof disk.path!=="string")) throw new Error();
      return Object.fromEntries(Object.entries(defaults).map(([k,v])=>[k,disk[k]??v]));
    } catch {
      return {...defaults,enabled:false,eggEnabled:false,allowHostTools:false,
        localOnlyMode:true,autoConsolidate:false,corrupt:true};
    }
  }
  function read() {
    const config = flags();
    const bytes = readOptional(manuscript) ?? Buffer.alloc(0);
    const version = createHash("sha256").update(JSON.stringify(config)).update(bytes).digest("hex");
    return {...config,text:decoder.decode(bytes),version};
  }
  function save(input:any) {
    const current = read();
    if (!input || input.version !== current.version)
      throw Object.assign(new Error("设置或手稿已经更新。请重新载入后再保存。"),{code:"conflict"});
    validateSwitches(input);
    input={...current,...input};
    if (typeof input.enabled !== "boolean" || typeof input.eggEnabled !== "boolean" ||
        !["text","file"].includes(input.source)) throw new Error("请检查人设来源和开关。");
    if (input.localOnlyMode!==undefined && typeof input.localOnlyMode!=="boolean") throw new Error("本地模式开关无效。");
    if (input.allowHostTools!==undefined && typeof input.allowHostTools!=="boolean") throw new Error("宿主工具开关无效。");
    const config = {autoConsolidate:input.autoConsolidate,allowHostTools:input.allowHostTools ?? current.allowHostTools,enabled:input.enabled, eggEnabled:input.eggEnabled, localOnlyMode:input.localOnlyMode ?? current.localOnlyMode, source:input.source,
      path:input.source === "file" ? String(input.path ?? "").trim() : ""};
    let text = input.text;
    if (config.source === "file" && current.source === "file" && config.path === current.path && !input.reloadFile) {
      text = current.text;
    } else if (config.source === "file") {
      if (!isAbsolute(config.path)) throw new Error("请输入 DSH 所在电脑上的绝对文件路径。");
      try {
        // Local text only. Settings are reachable from the authenticated owner's panel.
        if (!statSync(config.path).isFile()) throw new Error();
        text = decoder.decode(readFileSync(config.path));
      } catch { throw new Error("无法读取该文件，请选择可读的 UTF-8 文本或 Markdown 文件。"); }
    }
    if (typeof text !== "string") throw new Error("请输入人设文本。");
    const previous = readOptional(manuscript);
    const changed = text !== current.text;
    if (changed) replace(manuscript,text);
    try { replace(path,JSON.stringify(config,null,2)+"\n"); }
    catch (error) {
      if (changed) { if (previous) replace(manuscript,previous); else unlinkSync(manuscript); }
      throw error;
    }
    return read();
  }
  return {read,flags,save};
}
