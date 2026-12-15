const cloud = new Set(["openai","deepseek","anthropic","gemini","google","azure","openrouter","bedrock","vertex"]);
const local = new Set(["ollama","local","llama.cpp","lmstudio"]);
const sensitive = /sk-[a-z0-9_-]{8,}|AIza[0-9a-z_-]{16,}|ghp_[a-z0-9]{16,}|AKIA[0-9a-z]{12,}|\bBearer\s+[a-z0-9._-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|\.env\b|\.credentials\.ya?ml\b|credentials\.json\b|\bid_rsa\b|(?:api_key|secret_key|access_token|password)["']?\s*[:=]\s*\S+/i;

export function credentialValue(text:string) {
  return /sk-[a-z0-9_-]{8,}|AIza[0-9a-z_-]{16,}|ghp_[a-z0-9]{16,}|AKIA[0-9a-z]{12,}|\bBearer\s+[a-z0-9._-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api_key|secret_key|access_token|password)["']?\s*[:=]\s*\S+/i.test(text);
}

function loopback(address: unknown) {
  if (typeof address!=="string" || !address.trim()) return false;
  try {
    const raw=address.trim();
    const url=new URL(raw.includes("://")?raw:"http://"+(raw==="::1"?"[::1]":raw));
    return ["http:","https:"].includes(url.protocol) && !url.username && !url.password &&
      ["127.0.0.1","localhost","[::1]"].includes(url.hostname.toLowerCase());
  } catch { return false; }
}

export function isLocalModel(model:any): boolean {
  if (!model) return false;
  const provider=String(model.provider).toLowerCase();
  if (cloud.has(provider) || [...cloud].some(name=>provider.startsWith(name+"-") || provider.startsWith(name+"/"))) return false;
  if (provider==="ollama" && /(?:^|[-:])cloud(?:$|[-:])/i.test(String(model.model))) return false;
  const addresses=[model.baseUrl,model.baseURL,model.host].filter(x=>x!=null);
  if (addresses.length) return addresses.every(loopback);
  return model.local===true || local.has(String(model.provider).toLowerCase());
}

function localChat(model:any) {
  return !!(model?.provider && model?.model && isLocalModel(model)
    && !/embed/i.test(model.model) && !/embed/i.test(model.name ?? "")
    && (!model.inputModalities || model.inputModalities.includes("text")));
}

export async function eggModel(llm:any, configured:any, current:any, privateOnly:boolean, online?:any) {
  if (!privateOnly) {
    const choice=[current,online].find(m=>m?.provider && m?.model && !/embed/i.test(m.model));
    if (choice) return choice;
  }
  const selected=[configured,current].find(localChat);
  if (selected) return selected;
  for (const provider of llm?.listProviders?.() ?? []) {
    if (!isLocalModel({...provider,provider:provider.id})) continue;
    let catalog;
    try { catalog=await llm.listModels(provider.id); }
    catch { continue; }
    for (const entry of catalog ?? []) {
      if (entry.provider!==provider.id) continue;
      const model={...provider,...entry,provider:provider.id,model:entry.id};
      if (localChat(model)) return model;
    }
  }
  throw Object.assign(new Error("彩蛋需要本地对话模型。"),{code:"LOCAL_MODEL_REQUIRED"});
}

export function containsSensitiveMaterial(value:any): boolean {
  const seen=new Set<object>();
  function visit(item:any):boolean {
    if (typeof item==="string") return sensitive.test(item);
    if (!item || typeof item!=="object" || seen.has(item)) return false;
    seen.add(item);
    return Object.entries(item).some(([key,field])=>sensitive.test(key) ||
      (/^(?:api_key|secret_key|access_token|password)$/i.test(key) && field!=null && field!=="") || visit(field));
  }
  return visit(value);
}

export function selectWorkerModel(options:any) {
  const {localOnlyMode,isEgg,sensitive,localModel,currentModel,cloudModel,workerModel}=options;
  if (localOnlyMode || sensitive) {
    const selected=[localModel,currentModel].find(model=>isEgg ? localChat(model) : model?.provider && model?.model && isLocalModel(model));
    if (!selected) throw Object.assign(new Error("本次请求需要已配置的本地模型。"),{code:"LOCAL_MODEL_REQUIRED"});
    return selected;
  }
  return (isEgg ? currentModel : undefined) ?? cloudModel ?? workerModel ?? currentModel;
}
