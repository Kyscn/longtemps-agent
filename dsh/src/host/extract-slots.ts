// The registered Python job keeps the original evidence and remains the validation authority.
// Only the extract model sees this smaller projection. Other job types use their own contracts.
export function extractionView(job: any) {
  const original = {job, restore: (output: any) => output};
  if (job.purpose !== "extract" || !Array.isArray(job.source_refs) || job.messages[1]?.role !== "user") return original;
  const input = JSON.parse(job.messages[1].content);
  if (!Array.isArray(input.writable)) return original;
  const past = input.association_candidates ?? [];
  const occupied = new Set([
    ...job.source_refs, ...input.writable.map((row: any) => row.ref),
    ...(input.overlap ?? []).map((row: any) => row.ref), ...past.map((row: any) => row.previous_ref),
    ...(input.candidates ?? []).flatMap((row: any) => [
      ...row.quotes.map((q: any) => q.ref), ...row.attributes.map((a: any) => a.evidence)])
  ]);
  function slots(refs: string[], prefix: string) {
    const names = new Map<string,string>(), originals = new Map<string,string>();
    let index = 0;
    for (const ref of refs) {
      if (names.has(ref)) continue;
      let name: string;
      do { name = prefix + ++index; } while (occupied.has(name));
      names.set(ref, name);
      originals.set(name, ref);
    }
    return {names, originals};
  }
  const writable = slots(input.writable.map((row: any) => row.ref), "W");
  const historical = slots(past.map((row: any) => row.previous_ref), "P");
  function context({text, at, project_name, project_key, time_hints}: any) {
    return {text, at, project_name, project_key, time_hints};
  }
  const {greeting_refs, writable: rows, date_options, no_create_refs, ...rest} = input;
  const modelInput = {writable:rows.map((row: any) => {
    const options=date_options?.[row.ref];
    const view={...context(row), ...(no_create_refs?.includes(row.ref)?{ordinary_create:false}:{})};
    if (!Array.isArray(options)) return {ref:writable.names.get(row.ref), ...view};
    if (!options.length) view.at=undefined;
    return {ref:writable.names.get(row.ref), ...view, event_date_options:[null,...options]};
  }), ...rest};
  modelInput.overlap = (input.overlap ?? []).map(context);
  if (input.readonly_replies) modelInput.readonly_replies = input.readonly_replies.map(({reply}: any) => ({reply}));
  const targets = new Map<string, {id:string, revision:number}>();
  const ids = new Set((input.candidates ?? []).map((row: any) => row.memory_id));
  let targetIndex = 0;
  const handles = new Map<string,string>();
  function card({memory_id,revision,role_id,neighbors,...row}:any):any {
    const saved=handles.get(memory_id);
    if(saved && targets.get(saved)?.revision!==revision) throw new Error("候选版本已变化");
    // A handle identifies both the record and its observed revision within this frozen request.
    // SQLite still compares the actual revision, even when the model need not transcribe it.
    let token: string;
    if(saved) token=saved;
    else do { token = "T" + ++targetIndex + "v" + revision; } while (ids.has(token));
    handles.set(memory_id,token);
    targets.set(token, {id:memory_id, revision});
    return {...row, target_token:token,
      ...(row.attributes?{attributes:row.attributes.map(({evidence,...attr}:any)=>attr)}:{}),
      ...(row.quotes?{quotes:row.quotes.map(({quote}:any)=>({quote}))}:{}),
      ...(neighbors?{neighbors:neighbors.map((n:any)=>n.revision?card(n):{target_token:handles.get(n.memory_id),relation:n.relation})}:{})
    };
  }
  if(input.candidates)modelInput.candidates=input.candidates.map(card);
  if(input.situation){
    modelInput.situation={...input.situation};
    for(const key of ["recent_session_cards","related_cards","active_plans"])
      modelInput.situation[key]=(input.situation[key]??[]).map(card);
  }
  if (past.length) modelInput.association_candidates = past.map((row: any) => ({
    ...row, ref:writable.names.get(row.ref), previous_ref:historical.names.get(row.previous_ref)
  }));
  const messages = job.messages.map((m: any, i: number) => {
    if (i === 1) return {...m, content:JSON.stringify(modelInput)};
    if (i !== 0) return m;
    m={...m,content:m.content+"\n可选 annotations 数组仅记录本人已完成的活动。source_ref 限本批 W 编号，quote 逐字复制完整子句，重复时附 left_anchor。place、action、time_surface 仅填原话中明确出现的文字。"};
    if (!targets.size) return m;
    return {...m, content:m.content+"\n本请求的旧记录以 target_token 绑定 ID 与当前版本。"
      +"correct、merge、mention、confirm、revoke 只复制该候选的 target_token，省略 target_id、expected_revision；"
      +"管理动作的目标不能为空。候选编号为 "+JSON.stringify([...targets.keys()])+"。例如 "
      +JSON.stringify({action:"revoke",target_token:targets.keys().next().value,fields:{}})
      +"，另填原格式的证据、fields 和 reason。create、pending 仍用 null 目标和 null 版本。"};
  });
  const resolve = (ref: any) => writable.originals.get(ref) ?? ref;
  function refs(rows: any, key: string) {
    if (Array.isArray(rows)) for (const row of rows) {
      if (row && Object.hasOwn(row, key)) row[key] = resolve(row[key]);
    }
  }
  return {job:{...job, messages}, lookupCards:(rows:any[])=>rows.map(card), restore(output: any) {
    // Resolve scoped references and normalize documented host representations before validation.
    if (Array.isArray(output?.proposals)) for (const row of output.proposals) {
      if (row && ["correct","merge","mention","confirm","revoke"].includes(row.action)) {
        const token = row.target_token ?? row.target_id;
        const target = targets.get(token);
        if (target && (row.target_id == null || row.target_id === token || row.target_id === target.id)
            && (row.expected_revision == null || row.expected_revision === target.revision)) {
          row.target_id = target.id;
          row.expected_revision = target.revision;
          delete row.target_token;
        }
      }
      // A score is model-authored. Move an unambiguous misplaced score to its schema location.
      if (row && ["create","merge","correct"].includes(row.action) && row.fields && typeof row.fields==="object") {
        const entities=row.fields.entities;
        if (Array.isArray(entities) && entities.some(e=>e && typeof e==="object" && typeof e.name==="string" && e.name.trim())) {
          row.fields.entities=[...new Set(entities.map(e=>
            e && typeof e==="object" && typeof e.type==="string" && typeof e.name==="string" && e.name.trim()
              && Object.keys(e).every(k=>k==="type" || k==="name") ? e.name.trim() : e))];
        }
        for (const key of ["importance","trait_matches"]) {
          if (Object.hasOwn(row,key) && !Object.hasOwn(row.fields,key)) {
            row.fields[key]=row[key];
            delete row[key];
          }
        }
      }
      if(Array.isArray(row?.links)) for(const link of row.links){
        if(!link || !Object.hasOwn(link,"target_token"))continue;
        const target=targets.get(link.target_token);
        if(target && !Object.hasOwn(link,"target_id") && !Object.hasOwn(link,"target_revision")){
          link.target_id=target.id;
          link.target_revision=target.revision;
          delete link.target_token;
        }
      }
      if (Array.isArray(row?.evidence_refs)) row.evidence_refs = row.evidence_refs.map(resolve);
      refs(row?.quotes, "ref");
      refs(row?.fields?.attributes, "evidence");
      refs(row?.association_links, "ref");
      if (Array.isArray(row?.association_links)) for (const link of row.association_links) {
        if (link && historical.originals.has(link.previous_ref)) link.previous_ref = historical.originals.get(link.previous_ref);
      }
    }
    if(Array.isArray(output?.annotations))for(const item of output.annotations){
      if(!item || !writable.originals.has(item.source_ref))throw Object.assign(new Error("注解仅限本批可写来源"),{code:"invalid_input"});
      item.source_ref=writable.originals.get(item.source_ref);
    }
    refs(output?.observations, "ref");
    if (Array.isArray(output?.document_changes)) for (const change of output.document_changes) refs(change?.entries, "ref");
    return output;
  }};
}
