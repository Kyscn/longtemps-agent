import { randomUUID } from "node:crypto";
import { askingAboutPast, acuteCare, hasRecall } from "./expression.ts";
import { storageReceipt, ledgerSources } from "./ordinary-reply.ts";
import { cleanProtocolStream } from "./protocol-text.ts";

const steps=[
  "这件事我记不太准了。你愿意再跟我讲讲吗？",
  "我手头还没有这段往事的确切记录，你想从哪里说起？",
  "这段我有些记不清，想听听你是怎么记得的。",
  "我一下想不起来你有没有提过。你可以再告诉我一点吗？",
];
let step=0;
const fallback=()=>steps[(step++)%steps.length];
const assertion=/(?:[你您](?:上次|之前|当时|亲口|曾经|以前|那天|还|跟我|对我|和我)*(?:说过|提过|告诉(?:过)?我|说起过)|(?:我们|咱们)(?:俩|以前|曾经|上次|那天|还|一起)*(?:去过|见过|做过|约好过|一起去了)|我(?:还)?记得[你您](?:当时|曾经|上次|那天|说过)|你(?:当时|那天)(?:确实|真的)|(?:你|你的)(?:原话|原句)(?:是|为))/u;
function invented(text:string,state:any) {
  if(!askingAboutPast(state.text) || acuteCare(state) || state.recalled ||
     [state.prepared,...state.auditQueries??[]].some(hasRecall))return false;
  return text.split(/[，,；;。！!\n]/u).some(clause=>{
    const i=clause.search(assertion);
    if(i<0 || /[？?]|(?:吗|么)[。！]?$|是否|是不是|有没有|记不清|记不准|不确定|想不起|没(?:有)?(?:听|见|查)|不能确认|无法确认/u.test(clause))return false;
    const claim=clause.slice(i).trim();
    // A web recommendation or an assistant suggestion cannot support "you said".
    if(ledgerSources(state).some(source=>source.text.split(/\s*(?=\[)/u).some((part:string)=>
        !/^\[(?:外部|助手|讨论对象)/u.test(part) &&
        Array.from(claim.slice(assertion.exec(claim)?.[0].length??0).matchAll(/(?=(..))/gu))
          .some(m=>part.includes(m[1])))))return false;
    return !state.text?.split(/[。！!\n]/u).some((v:string)=>!/[？?]|是不是|有没有|是否/u.test(v) && v.includes(claim));
  });
}
const meaningful=(text:string)=>!!text.replace(/[\s\p{P}]/gu,"").replace(/^(?:嗯|唔|好的?|好呀|我想想)$/u,"");
// A single recalled detail is not evidence for an exhaustive tally. Stop
// before the unsupported total and its dependent list leave the sentence guard.
function unsupportedTotal(text:string,quotes:string[]) {
  const total=/(?:一共|总共|合计|共计|总计|共有|只有)(?:去过|去了|完成了|有)?\s*([0-9零一二两三四五六七八九十百千]+\s*(?:处|个地方|个地点|次|场|种|站|趟|回))/u.exec(text.normalize("NFKC"));
  return total && !quotes.some(q=>q.normalize("NFKC").includes(total[1]));
}
export async function* yellowRedStream(stream:any,state:any,options:any) {
  const {count,local,config,request}=options;
  if(!state.guardCounted){state.guardCounted=true;count("guard_turns");}
  const witnesses=options.witnesses??[],care=acuteCare(state);
  const cleaned=(input:any)=>cleanProtocolStream(input,witnesses,care,count,true);
  const blocks=new Map<number,any>();
  let prefix="",cutList=false;
  function block(index:number){
    if(!blocks.has(index))blocks.set(index,{tail:"",code:false,visible:"",pending:false,frames:[]});
    return blocks.get(index);
  }
  async function retry() {
    const limit=config.yellowRetryTimeoutMs??6000;
    const controller=new AbortController();
    const signal=request.signal?AbortSignal.any([controller.signal,request.signal]):controller.signal;
    const notice=local?"请按已有信息回答，记不清时坦率说明。":"请依据本轮信息自然回答，记不清的往事请坦率说明。";
    const message=(role:string,text:string)=>({id:randomUUID(),role,source:role==="assistant"?{kind:"model",provider:request.provider,model:request.model}:{kind:"user"},content:[{type:"text",text}]});
    const messages=[...(request.messages??[]),message("user",notice)];
    const prefill=!!prefix && config.supportsPrefill===true;
    if(prefill)messages.push(message("assistant",prefix));
    const read=async()=>{
      let text="",finished=false;
      for await(const f of cleaned(options.retry(messages,signal))){
        if(f.type==="text-delta")text+=f.text;
        if(f.type==="error" || /tool/.test(f.block?.type??f.blockType??""))throw Error();
        if(f.type==="finish")finished=f.reason?.kind==="stop";
      }
      if(!prefill && prefix && text.startsWith(prefix))text=text.slice(prefix.length);
      if(!finished || !text.trim() || invented(text,state) || storageReceipt(text,state))throw Error();
      return text;
    };
    let timer:any;
    try {
      count("yellow_retries");
      const text=await Promise.race([read(),new Promise<never>((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(Error());},limit);})]);
      request.signal?.throwIfAborted();count("yellow_retry_success");return text;
    } catch {request.signal?.throwIfAborted();count("red_cards");return fallback();}
    finally {clearTimeout(timer);controller.abort();}
  }
  function* visible(b:any,index:number,text:string) {
    if(!text)return;
    prefix+=text;b.visible+=text;yield {type:"text-delta",index,text};
  }
  function* original(b:any,text:string,approved:boolean) {
    let remaining=text.length;
    while(remaining>0){
      const f=b.frames[0],n=Math.min(remaining,f.text.length),part=f.text.slice(0,n);
      if(n===f.text.length)b.frames.shift();else b.frames[0]={...f,text:f.text.slice(n)};
      remaining-=n;
      if(approved){prefix+=part;b.visible+=part;yield n===f.text.length?f:{...f,text:part};}
    }
  }
  function* unit(b:any,index:number,text:string,literal:boolean) {
    if(!text)return;
    if(cutList){yield* original(b,text,false);return;}
    if(!literal && options.tallyQuotes && unsupportedTotal(text,options.tallyQuotes)){
      cutList=true;b.pending=false;count("red_cards");
      yield* original(b,text,false);
      const quote=options.tallyQuotes[0];
      yield* visible(b,index,quote?"你提过「"+quote+"」。总数我还拿不准。":"总数我还拿不准。");
      return;
    }
    if(!literal && state.prepared.verified_answer?.kind==="identifier" && state.prepared.verified_answer.value && /(?:查不到|记不清|没有记录)/u.test(text))count("false_refusals");
    const receipt=!literal && storageReceipt(text,state);
    if(receipt){
      yield* original(b,text,false);
      if(receipt.includes("尚未") || !receipt.endsWith("已生效。"))count("red_cards");
      yield* visible(b,index,receipt.endsWith("已生效。")?receipt:receipt.includes("长期记忆")?"我还不能确定这句话已经记下来了。":"这次操作还没有确认成功。");return;
    }
    if(!literal && invented(text,state)){
      yield* original(b,text,false);count("audit_hits");b.pending=true;return;
    }
    if(b.pending && /^[”」』"\s]+$/u.test(text)){yield* original(b,text,false);return;}
    if(b.pending && meaningful(text)){count("light_edits");yield* visible(b,index,fallback());b.pending=false;}
    yield* original(b,text,true);
  }
  function* feed(b:any,index:number,part:string,end:boolean) {
    b.tail+=part;
    while(b.tail){
      const fence=b.tail.indexOf("```");
      const mark=b.code?-1:b.tail.search(/[。！？!?\n]|\.(?=\s|$)/u);
      if(fence>=0 && (mark<0 || fence<mark)){
        yield* unit(b,index,b.tail.slice(0,fence),b.code);
        yield* original(b,"```",true);b.code=!b.code;b.tail=b.tail.slice(fence+3);continue;
      }
      if(mark>=0){yield* unit(b,index,b.tail.slice(0,mark+1),false);b.tail=b.tail.slice(mark+1);continue;}
      const n=end?b.tail.length:b.code?b.tail.length-(b.tail.match(/`{1,2}$/u)?.[0].length??0):0;
      yield* unit(b,index,b.tail.slice(0,n),b.code);b.tail=b.tail.slice(n);break;
    }
  }
  async function* finish(b:any,index:number,allowRetry:boolean){
    yield* feed(b,index,"",true);
    if(!b.pending)return;
    let text;
    if(meaningful(prefix)){count("light_edits");text=fallback();}
    else if(!allowRetry || state.yellowAttempted || (state.auditQueries?.length || state.prepared.verified_answer?.status==="unverified") || local && config.allowLocalYellowRetry!==true){
      count("red_cards");text=fallback();
    }else{state.yellowAttempted=true;text=await retry();}
    b.pending=false;
    for(const part of text.match(/[^。！？!?\n]*[。！？!?\n]|[^。！？!?\n]+$/gu)??[])yield* visible(b,index,part);
  }
  // Providers close the text block before telling us whether this is a tool step.
  // Release ordinary prose immediately, but defer a possible retry until a successful stop.
  let pendingEnd:any;
  async function* closePending(allowRetry:boolean){
    if(!pendingEnd)return;
    const {b,i,frame}=pendingEnd;pendingEnd=null;
    yield* finish(b,i,allowRetry);
    yield {...frame,block:{...frame.block,text:b.visible}};
    blocks.delete(i);
  }
  for await(const f of cleaned(stream)){
    request.signal?.throwIfAborted();
    const i=f.index??0;
    if(pendingEnd)yield* closePending(f.type==="finish" && f.reason?.kind==="stop");
    if(f.type==="text-delta"){const b=block(i);if(f.text)b.frames.push(f);yield* feed(b,i,f.text,false);continue;}
    if(f.type==="block-end" && f.block?.type==="text"){
      const b=block(i);yield* feed(b,i,"",true);
      if(b.pending && !meaningful(prefix)){pendingEnd={b,i,frame:f};continue;}
      yield* finish(b,i,false);
      yield {...f,block:{...f.block,text:b.visible}};blocks.delete(i);continue;
    }
    if(f.type==="finish" || f.type==="error"){
      for(const [i,b] of blocks)yield* finish(b,i,f.type==="finish" && f.reason?.kind==="stop");
      blocks.clear();
    }
    yield f;
  }
  yield* closePending(false);
  for(const [i,b] of blocks)yield* finish(b,i,false);
}
