/** Positive grammar over the public delivery only. No access to private witnesses. */
import { usesPersonalHistory, wantsFiction } from "./ordinary-reply.ts";
import { askingAboutPast, safeMaterialText } from "./expression.ts";

const units:Record<string,string>={places:"处",types:"种",completed:"次",revisions:"次",outcomes:"次"};
const refusal="目前没有可以确认的记录。";
const currentPrompt="你可以把想聊的内容发给我，我陪你一起梳理。";
const empty={version:1,state:"Unresolved",count:0,members:[],dimension:"completed"};
type ResponseScope = "OPEN_DIALOGUE" | "CURRENT_ONLY" | "GROUNDED_HISTORY" |
  "GROUNDED_COLLECTION" | "UNRESOLVED_HISTORY" | "POLICY_SILENT";

const selected=(s:any)=>s.inventoryToolUsed?s.toolCue:s.ledgerCue;
export function policySilent(cue:any) {
  return cue?.mode==="COMPLY_SILENT" || cue?.retrieval_status==="POLICY_BLOCKED" ||
    cue?.evidence_status==="COMPLY_SILENT";
}
export function validPayload(cue:any) {
  return cue?.mode==="SURFACED_WITH_PROOF" && !policySilent(cue) &&
    [undefined,"","OK","DEGRADED_LEXICAL"].includes(cue.retrieval_status) &&
    typeof cue.text==="string" && !!cue.text.trim() && Buffer.byteLength(cue.text)<=1500 &&
    Array.isArray(cue.proof_ids) && cue.proof_ids.length>0 &&
    cue.proof_ids.every((id:any)=>typeof id==="string" && !!id.trim()) &&
    new Set(cue.proof_ids).size===cue.proof_ids.length;
}
export function hasProof(cue:any) {
  return validPayload(cue) && ["EVIDENCE_PRESENT","INCOMPLETE_EVIDENCE","EXTERNAL_REFERENCE_ONLY"].includes(cue.evidence_status);
}
function hasPersonalProof(cue:any) {
  return hasProof(cue) && cue.evidence_status!=="EXTERNAL_REFERENCE_ONLY";
}

// Only explicitly attributed user spans can witness a verbatim quotation.
export function userQuotes(s:any):string[] {
  const cue=selected(s);
  if(!hasPersonalProof(cue) || cue.inventory?.witness!==undefined)return [];
  return Array.from((cue.text as string).matchAll(/\[用户(?:原文|回答|续述)(?: [^\]]+)?\]([^\[]+)/gu),
    match=>match[1].trim()).filter(Boolean);
}

const statuses=new Map([
  ["CANCELLED","已取消"],["PLANNED","已计划"],["RESCHEDULED","已改期"],
  ["COMPLETED","已完成"],["EXPLICIT_NON_OCCURRENCE","未成行"]
]);
const fields=new Map([["CANCEL_DATE","取消日期"],["CANCEL_REASON","取消原因"]]);
const certificateKeys="authorization scan classification reference identity lifecycle temporal semantic projection solver delivery"
  .split(" ").map(k=>k+"_complete");
const atom=(x:any)=>typeof x==="string" && /^[\p{L}\p{N}_·-]+$/u.test(x);

// Rebuild the entire public sentence from typed attestations. An extra field
// cannot borrow the authority of an event or of a different subquery.
export function compoundAnswer(cue:any):string {
  const v=cue?.inventory,box=v?.compound;
  if(!hasPersonalProof(cue) || v?.version!==1 || box?.version!==1 || !Array.isArray(box.tasks) ||
      !box.tasks.length || !Array.isArray(v.members) || !Object.hasOwn(units,v.dimension))return "";
  const allowed=new Set(cue.proof_ids),used=new Set<string>(),lines=new Set<string>();
  let clipped=false,incomplete=false;
  for(const t of box.tasks){
    const cert=t?.certificate;
    if(!Array.isArray(t?.claims) || !Array.isArray(t.missing) || typeof t.clipped!=="boolean" ||
        !cert || Object.keys(cert).length!==certificateKeys.length ||
        !certificateKeys.every(k=>typeof cert[k]==="boolean") || cert.delivery_complete===t.clipped)return "";
    const parts:string[]=[],members:string[]=[],ids=new Set<string>();
    let total:any,cancelled:any;
    for(const c of t.claims){
      if(!Array.isArray(c?.proof_ids) || !c.proof_ids.length ||
          !c.proof_ids.every((id:string)=>allowed.has(id)) || new Set(c.proof_ids).size!==c.proof_ids.length)return "";
      for(const id of c.proof_ids)used.add(id);
      if(c.kind==="COUNT"){
        if(total || !Number.isSafeInteger(c.value) || c.value<=0)return "";
        total=c;
        continue;
      }
      if(!atom(c.value))return "";
      if(c.kind==="MEMBER"){
        if(c.key!=="" || t.projection==="STAGE_MAP" || t.operation==="STATUS")return "";
        members.push(c.value);
        for(const id of c.proof_ids)ids.add(id);
      }else if(!atom(c.key))return "";
      else if(c.kind==="STAGE_MAPPING" && t.projection==="STAGE_MAP" && t.operation==="GROUP_MAP"){
        parts.push(c.key+"对应"+c.value);
      }else if(c.kind==="EVENT_STATUS" && ["STATUS","LOOKUP"].includes(t.operation) && statuses.has(c.value)){
        cancelled=c.value==="CANCELLED"?c:undefined;
        parts.push(c.key+statuses.get(c.value));
      }else if(fields.has(c.kind) && cancelled?.key===c.key){
        if(!c.proof_ids.every((id:string)=>cancelled.proof_ids.includes(id)))return "";
        if(c.kind==="CANCEL_DATE" && !/^(?:\d{4}-\d\d-\d\d|(?:\d{4}年)?[一二三四五六七八九十\d]{1,3}月[一二三四五六七八九十\d]{1,3}[日号])$/u.test(c.value))return "";
        parts.push(fields.get(c.kind)+"为"+c.value);
      }else return "";
    }
    const place=t.projection==="PLACE";
    if(place && new Set(members).size!==members.length)return "";
    const count=t.operation==="LOOKUP"?0:members.length;
    const state=!count?"Unresolved":certificateKeys.every(k=>cert[k])?"ExactCount":"LowerBound";
    if(t.count!==count || t.state!==state || !!total!==!!count || total &&
        (total.value!==count || total.key!==state || total.proof_ids.length!==ids.size ||
          !total.proof_ids.every((id:string)=>ids.has(id))))return "";
    if(members.length){
      const label=place?"已确认地点为":"已确认记录为";
      const quantity=(state==="ExactCount"?"共":"至少")+count+(place?"处":"次");
      if(t.context!=="" && !atom(t.context))return "";
      parts.push(t.context+label+members.join("、")+(count?"（"+quantity+"）":""));
    }
    for(const name of t.missing){
      if(!atom(name))return "";
      parts.push((fields.get(name)??name)+"未确认");
    }
    if(t.clipped)parts.push("仅列部分记录");
    if(parts.length)lines.add(parts.join("，")+"。");
    clipped ||= t.clipped;
    incomplete ||= t.clipped || !t.claims.length || t.missing.length>0 || state==="LowerBound";
  }
  const primary=box.tasks.find((t:any)=>["ENUMERATE","DISTINCT","COUNT","GROUP_MAP"].includes(t.operation))??box.tasks[0];
  const labels=primary.claims.filter((c:any)=>c.kind==="MEMBER").map((c:any)=>c.value);
  if(used.size!==allowed.size || v.clipped!==clipped || v.delivery_complete!==!clipped ||
      v.count!==primary.count || v.state!==(clipped && v.count?"LowerBound":primary.state) ||
      JSON.stringify(v.members)!==JSON.stringify(labels) ||
      cue.evidence_status!==(incomplete?"INCOMPLETE_EVIDENCE":"EVIDENCE_PRESENT"))return "";
  const answer=[...lines].join("");
  return answer===cue.text?answer:"";
}

// Only the published projection is available here. Never request private witnesses.
function delivery(s:any) {
  const cue=selected(s),v=cue?.inventory;
  if(!hasPersonalProof(cue) || v?.version!==1 ||
      !Number.isSafeInteger(v.count) || v.count<1 || typeof v.dimension!=="string" || !Object.hasOwn(units,v.dimension) ||
      typeof v.clipped!=="boolean" || v.delivery_complete!==(!v.clipped) ||
      !(v.state==="LowerBound" && cue.evidence_status==="INCOMPLETE_EVIDENCE" ||
        v.state==="ExactCount" && v.delivery_complete && cue.evidence_status==="EVIDENCE_PRESENT") ||
      !Array.isArray(v.members) || v.members.some((x:any)=>typeof x!=="string" || !x.trim() || !cue.text.includes(x)) ||
      new Set(v.members).size!==v.members.length ||
      (["places","types"].includes(v.dimension) && v.members.length!==v.count))return empty;
  const heading=/^\[?(已完成|共|改期|Confirmed|Count|Documented count:|至少(?:已完成)?|≥|>=|At least|Verified lower bound:|已核实的最低次数：)\s*(\d+)/u.exec(cue.text);
  if(heading && (Number(heading[2])!==v.count ||
      /^(?:至少|≥|>=|At least|Verified lower bound|已核实的最低次数)/u.test(heading[1])!==(v.state==="LowerBound")))return empty;
  return v;
}

const witnessHeading="只能核对以下原话，无法确认完整清单或总数。";
const witnessLine=(item:any)=>item.spoken_date+" 你说过：「"+safeMaterialText(item.quote)+"」";
const exactKeys=(obj:any,names:string)=>obj && typeof obj==="object" && !Array.isArray(obj) &&
  Object.keys(obj).length===names.split(" ").length && names.split(" ").every(k=>Object.hasOwn(obj,k));

export function witnessAnswer(cue:any):string {
  const v=cue?.inventory,w=v?.witness;
  if(!hasPersonalProof(cue) || cue.evidence_status!=="INCOMPLETE_EVIDENCE" ||
      !exactKeys(v,"version dimension state count members delivery_complete clipped witness") ||
      v.version!==1 || typeof v.dimension!=="string" || !Object.hasOwn(units,v.dimension) ||
      v.state!=="Unresolved" || v.count!==0 || !Array.isArray(v.members) || v.members.length ||
      typeof v.clipped!=="boolean" || v.delivery_complete!==!v.clipped ||
      !exactKeys(w,"version kind items") || w.kind!=="WITNESS_ONLY" || w.version!==1 ||
      !Array.isArray(w.items) || !w.items.length || w.items.length>64)return "";
  const ids=new Set<string>();
  let text=witnessHeading;
  for(const item of w.items){
    if(!exactKeys(item,"proof_ids spoken_date quote") || !Array.isArray(item.proof_ids) || !item.proof_ids.length ||
        new Set(item.proof_ids).size!==item.proof_ids.length ||
        typeof item.quote!=="string" || !item.quote.trim() || Buffer.byteLength(item.quote)>1500 ||
        typeof item.spoken_date!=="string" || !/^(?!0000)\d{4}-\d\d-\d\d$/u.test(item.spoken_date))return "";
    const d=new Date(item.spoken_date+"T00:00:00Z");
    if(!Number.isFinite(d.valueOf()) || d.toISOString().slice(0,10)!==item.spoken_date)return "";
    for(const id of item.proof_ids){
      if(typeof id!=="string" || !id.trim())return "";
      ids.add(id);
    }
    text+=witnessLine(item);
  }
  return ids.size===cue.proof_ids.length && [...ids].every((id,i)=>id===cue.proof_ids[i]) &&
    text===cue.text?text:"";
}

function verifyWitnessReply(raw:string,box:any) {
  const answer=witnessAnswer(box);
  if(!answer)return refusal;
  // Consume complete, ordered date/quote pairs. Delimiters inside a source
  // cannot terminate a match or turn the rest of a quote into model prose.
  let rest=raw.startsWith(witnessHeading)?raw.slice(witnessHeading.length):raw;
  for(const item of box.inventory.witness.items){
    const line=witnessLine(item);
    if(!rest.startsWith(line))return answer;
    rest=rest.slice(line.length);
  }
  return rest==="" || rest==="完整清单还无法确认。"?raw:answer;
}

export function asksForTally(text:string) {
  return /(?:去过|做过|取消过|完成过|改过|放过|去了|做了|完成了|改了)(?:了)?(?:哪些|哪几|多少|几处|几次)|(?:盘点|列出).{0,20}(?:以前|过去|记录|经历|去过|完成过)/u.test(text);
}
export function historyDependent(text:string) {
  if(wantsFiction(text))return false;
  return askingAboutPast(text) || asksForTally(text) ||
    usesPersonalHistory(text) && /故事|小说|写|编|创作|回忆|按|根据|结合|哪些|几|什么|[？?]|story|write/iu.test(text) ||
    /(?:回顾|查查).{0,20}(?:以前|过去|记录|经历|去过|完成过)|(?:回忆|说说)(?:一下)?(?:我|我们|咱们)的?(?:个人|过去|历史|以前)?(?:经历|往事)|(?:按|照|根据).{0,6}我(?:平时|以往|一贯)的?(?:喜好|偏好|习惯|爱看)|\b(?:do you remember|did I|have I)\b/iu.test(text);
}
export function responseScope(s:any,delivered=true):ResponseScope {
  const cue=selected(s),text=s.text??"";
  const simple:ResponseScope=s.historyDependency==="CURRENT_ONLY" || /整理|总结|润色|改写|概括|陪陪|好累|难过/u.test(text)?"CURRENT_ONLY":"OPEN_DIALOGUE";
  const collection=s.inventoryIntent || s.recallIntent==="INVENTORY" || s.ledgerCue?.inventory!=null || cue?.inventory!=null;
  const required=s.historyDependency==="REQUIRED";
  const optional=s.historyDependency==="OPTIONAL";
  const history=required || optional || collection || s.recallIntent==="RECALL" || s.inventoryToolUsed || historyDependent(text);
  // A local-only lock can synthesize COMPLY_SILENT without a history lookup.
  // An explicit ledger denial always wins, even on a QUIET turn.
  if(s.ledgerCue?.retrieval_status==="POLICY_BLOCKED" || cue?.retrieval_status==="POLICY_BLOCKED")return "POLICY_SILENT";
  if(s.locked && !s.rpcFailed || policySilent(s.ledgerCue) || policySilent(cue))
    return history?"POLICY_SILENT":simple;
  if(s.rpcFailed){
    // A failed local lookup provides no evidence. Preserve local free
    // dialogue only when no material exists and history is not required.
    if(!cue && !required && !optional && wantsFiction(text))return "OPEN_DIALOGUE";
    return !cue && !history?simple:"UNRESOLVED_HISTORY";
  }
  if(optional){
    if(!s.ledgerBackend || collection || s.recallIntent!=="RECALL" || !s.planDigest ||
        cue?.plan_digest!==s.planDigest || cue?.mode!=="SURFACED_WITH_PROOF" ||
        cue.plan_version!=null && cue.plan_version!==1 ||
        cue.history_dependency!=null && cue.history_dependency!=="OPTIONAL")return "UNRESOLVED_HISTORY";
    if(delivered && hasPersonalProof(cue) && cue.evidence_status==="EVIDENCE_PRESENT" && cue.provider_status!=="POLICY_DISABLED")return "GROUNDED_HISTORY";
    const healthy=cue.retrieval_status==="OK" && cue.provider_status==="HEALTHY" &&
      cue.index_freshness==="FRESH" && !cue.vector_coverage?.pending;
    if(healthy && cue.evidence_status==="NO_CONFIRMED_RECORD" && Array.isArray(cue.proof_ids) &&
        cue.proof_ids.length===0 && !s.inventoryToolUsed)return "OPEN_DIALOGUE";
    return "UNRESOLVED_HISTORY";
  }
  if(!s.locked && s.planDigest && s.recallIntent==="QUIET" &&
      s.historyDependency==="CURRENT_ONLY" && !collection && !s.inventoryToolUsed &&
      cue?.mode==="RECALL_SILENT")return "CURRENT_ONLY";
  if(!s.ledgerBackend && !s.ledgerCue && !s.rpcFailed && !s.inventoryIntent)return simple;
  if(!collection && !required && wantsFiction(text))return "OPEN_DIALOGUE";
  if(!history && cue?.mode!=="SURFACED_WITH_PROOF")return simple;
  if(!delivered || !hasProof(cue))return "UNRESOLVED_HISTORY";
  if(collection && !hasPersonalProof(cue))return "UNRESOLVED_HISTORY";
  if(collection && cue.inventory?.witness!==undefined)return witnessAnswer(cue)?"GROUNDED_COLLECTION":"UNRESOLVED_HISTORY";
  if(collection && cue.inventory?.compound!==undefined)return compoundAnswer(cue)?"GROUNDED_COLLECTION":"UNRESOLVED_HISTORY";
  if(collection)return delivery(s).count?"GROUNDED_COLLECTION":"UNRESOLVED_HISTORY";
  return "GROUNDED_HISTORY";
}
export function controlled(scope:ResponseScope) {
  return scope==="GROUNDED_COLLECTION" || scope==="UNRESOLVED_HISTORY" || scope==="POLICY_SILENT";
}

function fallback(v:any) {
  if(!v.count)return refusal;
  const quantity=v.count+units[v.dimension];
  const what=v.dimension==="revisions"?"改期":v.dimension==="completed" || v.dimension==="outcomes"?"完成了":"有";
  const head=v.state==="ExactCount"?"能确认一共"+what+quantity:"至少能确认"+quantity+"，总数还没核实";
  return head+(v.members.length?"，包括"+v.members.join("、"):"")+"。";
}

function number(raw:string){
  if(/^\d+$/u.test(raw))return Number(raw);
  const chars="零一二三四五六七八九";
  const scale:Record<string,number>={十:10,百:100,千:1000};
  let total=0,value=0;
  for(const c of raw.replaceAll("两","二")){
    if(scale[c]){total+=(value||1)*scale[c];value=0;}
    else value=10*value+chars.indexOf(c);
  }
  return total+value;
}

export function verifiedAnswer(s:any,raw:string){
  const box=selected(s);
  if(box?.inventory?.witness!==undefined)return verifyWitnessReply(raw,box);
  if(box?.inventory?.compound!==undefined){
    const answer=compoundAnswer(box);
    return answer && raw===answer?raw:answer || refusal;
  }
  const v=delivery(s);
  if(!v.count || !raw.trim() || /[★◇◎]/u.test(raw))return fallback(v);
  const cue=s.inventoryToolUsed?s.toolCue:s.ledgerCue;
  // Protect complete, actually delivered quotations before parsing numbers.
  let text=raw.replace(/[「“『"]([^」”』"\n]+)[」”』"]/gu,(all,line)=>
    cue.text.includes(line) && /[我本人]/u.test(line) && v.members.some((name:string)=>line.includes(name))?"◎":all);
  const included=new Set<string>();
  for(const name of [...v.members].sort((a,b)=>b.length-a.length)){
    if(text.includes(name))included.add(name);
    text=text.replaceAll(name,"★");
  }
  if(/分别是|全部|清单|只有/u.test(text) && included.size!==v.members.length)return fallback(v);
  text=text.normalize("NFKC").replace(/\s+/gu,"");
  const lower=v.state==="LowerBound";
  if(lower && /一共|总共|共计|合计|恰好|只有|仅有|就是|正好|总计|总数是|全部|仅仅|仅此|就这/u.test(text))return fallback(v);
  let bad=false,counts=0;
  text=text.replace(/(至少|不少于|最少|≥)?(?:能确认|有|去了|完成了)?([0-9零一二两三四五六七八九十百千]+)(处|个地方|个地点|次|场|种|站|趟|回)/gu,
    (_all,qualifier,n,unit)=>{
      const ok=v.dimension==="places"?/^(处|个地方|个地点|站)$/u.test(unit):v.dimension==="types"?unit==="种":/^(次|场|趟|回)$/u.test(unit);
      if(!ok || number(n)!==v.count || lower && !qualifier)bad=true;
      counts++;
      return "◇";
    });
  // Unknown free text could itself be an unnumbered member or a second total.
  const rest=text.replace(/至少|能确认的|可以确认的|目前|我记得|你|我|这次|一共|总共|合计|共计|总计|共有|共|分别是|分别|包括|地点是|地名是|有|去了|完成了|改期|原话是|原话|是|以及|和|还有|总数还没核实|记录里|确认了|能确认|已核实|已完成|[★◇◎，,、:：。.!！；;“”「」『』]/gu,"");
  return !bad && !rest && (counts || /[★◎]/u.test(text)) && (!lower || counts || text.includes("◎"))?raw:fallback(v);
}

type Phase = "INIT" | "BUFFERING" | "FINISH_RECEIVED" | "VERIFY_CLAIMS" | "RECHECK_AUTHORITY" | "COMMIT";
type Control = {scope:ResponseScope, live:()=>boolean, recheck:()=>Promise<boolean>, shortCircuit:boolean};

function companionReply(raw:string){
  const fallback="我在听。你现在最想聊起哪件小事？";
  const text=raw.normalize("NFKC").replace(/[\s\p{Cf}]/gu,"");
  const precise=/(?<!哪)(?:\d{4}[-/.]\d{1,2}|[零〇一二两三四五六七八九十百千\d]+(?:年|月|日|号|点钟|次|回(?!忆)|趟|场|处|遍|张|份)|(?:一共|共有|总共|合计|共计|有过|记得)[零〇一二两三四五六七八九十百千\d]+(?:件|个|段)|\d{1,2}:\d{2}|(?:周|星期|礼拜)[一二三四五六日天]|昨天|前天|上个月|去年)/u;
  const quote=/(?:原话|逐字|(?:你|我|咱)(?:当时|曾经|还|那时)?(?:说过|讲过|说了|写过|告诉过我)|[说写讲道][:“「『"]|[“「『"]([^”」』"]+)[”」』"])/u;
  const event=/(?:我(?:还|当然|一直|清楚地)?记得|我没忘|印象里|那(?:次|天|晚|年|时候)|当时|上次|有一回|有一次|曾经).{0,40}(?:你|我|咱|一起|去了|见面|发生)|(?:你|我们|咱们|咱俩).{0,16}(?:去过|去了|买了|做过|做了|见过|遇到过|答应过|聊过|聊了|还在.{1,10}了|(?:一起|曾经|以前|之前|当时|那天|上次).{1,18}(?:过(?!去|往)|了|(?<!过)去|在|那(?:个|件|次)))/u;
  const past=/那(?:次|天|晚|年|时候)|上次|当时|记得很清楚|记忆中|印象最深的是那|从前你|以前你/u;
  const scene=/(?:你|我俩|我们|咱俩|咱们)(?:还|也|曾经|曾|一起)*(?:在(?!想|听|意|说|找|等|这里|这儿)|把|给)[^，。!?]{1,16}(?:旁|边|里|下|上|口|街|路|过(?!去|往)|了|着)/u;
  const action=/(?:你|我俩|咱们|我们)(?:还|曾经|曾)?[\p{Script=Han}]{1,5}(?:了|过)(?=[\p{Script=Han}])(?!去|往|来|的事|得|吧|吗|呀|呢|啊)/u;
  // Remove only present-tense acknowledgements of the user's opening.
  const claims=text.replace(/(?:你)?(?:终于|总算)?(?:忙完了?这(?:一阵子?|段时间)|闲下来了?)/gu,"");
  if(!text || precise.test(text) || quote.test(text) || past.test(text) ||
      event.test(claims) || scene.test(claims) || action.test(claims) || text.includes(refusal))return fallback;
  return raw;
}

function verifyClaims(s:any,raw:string,scope:ResponseScope) {
  if(scope==="OPEN_DIALOGUE" && s.historyDependency==="OPTIONAL")return companionReply(raw);
  if(scope==="POLICY_SILENT")return /^(?:好的|收到|已收到|我在|我在听|我陪着你)[。！!]?$/.test(raw)?raw:currentPrompt;
  if(scope==="GROUNDED_COLLECTION")return verifiedAnswer(s,raw);
  return refusal;
}

// No input frame (including finish metadata, provider errors or tool results)
// crosses this boundary. A stop is provisional until the iterator reaches EOF.
export async function* inventoryStream(source:any,s:any,control:Control) {
  const protocol:{phase:Phase}={phase:"INIT"};
  const advance=(from:Phase,to:Phase)=>{
    if(protocol.phase!==from)throw Error("无效交付状态");
    protocol.phase=to;
  };
  const live=()=>!s.cancelled && control.live();
  if(!live())return;
  let body="",started=false,ended=false,delta=false,bytes=0,overflow=false;
  advance("INIT","BUFFERING");
  try {
    for await(const f of await source){
      if(!live() || !f || protocol.phase!=="BUFFERING")return;
      if(f.type==="finish"){
        if(f.reason?.kind!=="stop")return;
        advance("BUFFERING","FINISH_RECEIVED");
        continue;
      }
      if(ended || (f.index!==undefined && f.index!==0))return;
      if(f.type==="block-start"){
        if(started || delta || f.blockType!=="text")return;
        started=true;
        continue;
      }
      const end=f.type==="block-end" && f.block?.type==="text";
      if(!end && f.type!=="text-delta")return;
      const part=end?f.block.text:f.text;
      if(typeof part!=="string")return;
      if(end && delta){
        if(!overflow && part!==body)return;
      }else if(!overflow){
        bytes+=Buffer.byteLength(part,"utf8");
        if(bytes>16384){overflow=true;body="";}
        else body+=part;
      }
      ended=end;
      delta||=!end;
    }
    if(overflow && selected(s)?.inventory?.witness!==undefined)return;
    if(!live() || protocol.phase!=="FINISH_RECEIVED" || (!control.shortCircuit && !delta && !ended))return;
    advance("FINISH_RECEIVED","VERIFY_CLAIMS");
    const text=verifyClaims(s,body,control.scope);
    advance("VERIFY_CLAIMS","RECHECK_AUTHORITY");
    if(!await control.recheck() || !live())return;
    advance("RECHECK_AUTHORITY","COMMIT");
    for(const frame of [
      {type:"block-start",index:0,blockType:"text"},
      {type:"text-delta",index:0,text},
      {type:"block-end",index:0,block:{type:"text",text}},
      {type:"finish",reason:{kind:"stop"}}
    ]){
      // The consumer can pause after block-start or before the final copy.
      if(!live() || ((frame.type==="text-delta" || frame.type==="block-end") &&
          (!await control.recheck() || !live())))return;
      yield frame;
    }
  } catch {
    // Transport exceptions and failed permission checks have no public payload.
    return;
  }
}
