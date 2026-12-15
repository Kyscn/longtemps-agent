import {attach} from "../../dist/host/plugin.js";

export const open={audience_context:"private",local_judgment:"ok"};
export const modes=[true,false,undefined];
export function fixture(mode,options={}) {
  const hooks=new Map(), tools=new Map(), calls=[], streams=[];
  const agent={session:{id:"synthetic",header:{...open}},model:{current:()=>({provider:"openai",model:"mock"})}};
  let dynamic;
  const ctx={
    on:(k,f)=>hooks.set(k,f),
    commands:{register(){}},tools:{register:t=>tools.set(t.name,t)},
    systemPrompt:{section(){},context:c=>{dynamic=c.text;}},
    llm:{stream:r=>{streams.push(r);return r;}}
  };
  const client={close(){},async call(method,c,p){
    calls.push({method,c:{...c},p});
    if(options.service)return options.service.call(method,c,p);
    if(options[method])return options[method](c,p);
    switch(method) {
      case "ledger.privacy": return {locked:p.text.includes("请保密"),restricted_history:false};
      case "ledger.prepare_cue":return {mode:"SURFACED_WITH_PROOF",proof_ids:["id"],text:"账本证据"};
      case "turn.prepare":return {public_items:["旧版正文"],rule_topics:[],profile_text:"设定"};
      case "ledger.ingest_turn":return {recorded:true};
      case "job.prepare":return {job:null};
      default:return {};
    }
  }};
  attach(ctx,client,{topics:[],bgClient:client,v2LedgerSync:true,autoDelayMs:86400000,
    ...(mode===undefined?{}:{v2LedgerRecall:mode}),localModel:options.local});
  let message,turn;
  const claim=(n,text,auth={})=>{
    turn=n;
    message={id:"m"+n,role:"user",source:{kind:"user"},content:[{type:"text",text}]};
    hooks.get("agent/inbox/claimed")({agent,turn,message,...auth});
  };
  const assemble=()=>hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
  const step=auth=>hooks.get("agent/pre-step")({agent,turn,messages:[message],...auth},async()=>({kind:"enter"}));
  const emit=e=>hooks.get("session/event")(agent.session,e);
  const end=()=>{
    emit({type:"assistant/message",seq:turn,data:{message:{role:"assistant",id:"a"+turn,content:[{type:"text",text:"收到。"}]}}});
    emit({type:"turn/end",time:Date.now(),data:{turn,reason:{kind:"completed"}}});
  };
  return {agent,calls,streams,claim,assemble,step,emit,end,context:()=>dynamic({agent}),
    query:()=>tools.get("persona_query").execute({asked_key:"回忆"},{agent}),
    flush:()=>hooks.get("session/flush")(agent.session),
    stream:(messages,next)=>hooks.get("llm/stream")({sessionId:agent.session.id,provider:"openai",
      model:"mock",headers:{test:true},messages},next),
    close:()=>hooks.get("dispose")()};
}
