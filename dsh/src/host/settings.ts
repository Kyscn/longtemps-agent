import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, isAbsolute, resolve } from "node:path";

function readOptional(path: string) {
  try { return readFileSync(path); }
  catch (error: any) { if (error.code === "ENOENT") return null; throw error; }
}

export function replace(path: string, bytes: any) {
  mkdirSync(dirname(path), {recursive:true});
  const temporary = path + "." + randomUUID() + ".tmp";
  try {
    writeFileSync(temporary, bytes, {flag:"wx", mode:0o600});
    renameSync(temporary,path);
  } finally {
    try { unlinkSync(temporary); } catch (error:any) { if (error.code !== "ENOENT") throw error; }
  }
}

// The existing hand-editable manuscript is the source of truth for both install methods.
export function createSettings(data: string, role: string) {
  if (typeof role !== "string" || role.length > 128 || !/^[\p{L}\p{N}_.-]+$/u.test(role) ||
      role==="." || role===".." || role.endsWith(".") || /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(role))
    throw new Error("角色标识无效。");
  const manuscript = resolve(data,"roles","角色资料",role,"人设","初始设定","初始人设.md");
  const path = resolve(data,"plugin-settings",role+".json");
  const defaults = {enabled:true, eggEnabled:true, localOnlyMode:false, source:"text", path:""};
  const decoder = new TextDecoder("utf-8",{fatal:true});
  function flags() {
    const raw = readOptional(path);
    const config=raw ? {...defaults,...JSON.parse(decoder.decode(raw))} : {...defaults};
    return {...config,localOnlyMode:Boolean(config.localOnlyMode ?? false)};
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
    if (typeof input.enabled !== "boolean" || typeof input.eggEnabled !== "boolean" ||
        !["text","file"].includes(input.source)) throw new Error("请检查人设来源和开关。");
    if (input.localOnlyMode!==undefined && typeof input.localOnlyMode!=="boolean") throw new Error("本地模式开关无效。");
    const config = {enabled:input.enabled, eggEnabled:input.eggEnabled, localOnlyMode:input.localOnlyMode ?? current.localOnlyMode, source:input.source,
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
