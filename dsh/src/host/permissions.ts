// Only call from the owner channel or a host hook. Payloads never grant permission.
export function resolveTrustedPermissions(header?:any,event?:any,privacyMode=false) {
  function signals(key:string) {
    return [header,event].filter(x=>x && Object.hasOwn(x,key) && x[key]!==undefined).map(x=>x[key]);
  }
  const audience=signals("audience_context"), judgments=signals("local_judgment");
  const invalid=judgments.some(v=>!["ok","offline","uncertain","error"].includes(v));
  return {
    audience_context: !privacyMode && audience.every(v=>v==="private") ? "private" : "bystander_present",
    local_judgment: privacyMode || invalid ? "error" :
      ["error","offline","uncertain"].find(v=>judgments.includes(v)) ?? "ok"
  };
}

export function permitted(c:any) {
  return c?.audience_context==="private" && c.local_judgment==="ok";
}

export function validateSwitches(input:any) {
  if(!input || Array.isArray(input) || typeof input!=="object") throw new Error("无效配置");
  for(const k of ["enabled","eggEnabled","privacyMode","autoConsolidate","localOnlyMode","allowHostTools"])
    if(Object.hasOwn(input,k) && typeof input[k]!=="boolean") throw new Error("开关必须是布尔值");
}
