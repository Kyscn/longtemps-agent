import assert from "node:assert/strict";
import {attach} from "../../dist/host/plugin.js";

const cloud={provider:"deepseek-account",model:"deepseek-flash"};
const local={provider:"ollama",model:"chat-fixture"};
const sid="egg-fixture",voice="收到。";
function job(){
  return {purpose:"egg_reply",role_id:"role-a",job_id:"egg-local",source_refs:["ref"],egg_session_id:sid,
    messages:[{role:"user",role_id:"role-a",source:"published_subconscious",source_ref:"ref",content:"合成材料"},
              {role:"user",source:"current_user",content:"早安"}]};
}
function host(config,catalog,current=cloud,localOnlyMode=true){
  const commands=new Map(),hooks=new Map(),wire=[],listed=[],streams=[];
  const main={session:{id:"main",header:{audience_context:"private",local_judgment:"ok",cwd:"project"}},model:{current:()=>cloud}};
  let child,selection=current;
  const ctx={
    on(name,fn,opts){if(name==="llm/stream"){if(opts?.prepend)streams.unshift(fn);else streams.push(fn);}else hooks.set(name,fn);},
    get(){},commands:{register(d){commands.set(d.name,d);}},tools:{register(){}},systemPrompt:{section(){},context(){}},
    agents:{get(){return child;},async resume(){throw Error("new");},async create(){child={
      session:{id:sid,header:{audience_context:"private",local_judgment:"ok",cwd:"project"}},model:{current:()=>selection,select(v){selection=v;}}};return {agent:child};}},
    llm:{listProviders:()=>[{id:cloud.provider},{id:"ollama"}],async listModels(provider){listed.push(provider);assert.equal(provider,"ollama");return catalog;},
      stream(request){
        const next=i=>i<streams.length?streams[i](request,()=>next(i+1)):(async function*(){
          wire.push({provider:request.provider,model:request.model,purpose:request.purpose});
          if(localOnlyMode)assert.equal(request.provider,"ollama");
          yield {type:"text-delta",index:0,text:JSON.stringify({public_answer:voice})};
          yield {type:"finish",reason:{kind:"stop"}};
        })();
        return next(0);
      }}
  };
  const client={close(){},async call(method){if(method==="ledger.privacy")return {locked:false,restricted_history:false};
    if(method==="session.egg")return {egg_session_id:sid};
    if(method==="turn.prepare")return {egg_job:job()};
    return {};
  }};
  attach(ctx,client,{bgClient:client,settings:{flags:()=>({enabled:true,eggEnabled:true,localOnlyMode})},topics:[],...config});
  function invoke(agent,name,rawInput=""){return commands.get(name).handler({agent,rawInput,commandId:"t-"+name,signal:new AbortController().signal});}
  async function nativeReply(text,envelopeText){
    const signal=new AbortController().signal;
    const msg={id:"bubble",role:"user",source:{kind:"user"},content:[{type:"text",text}]};
    await hooks.get("agent/pre-step")({agent:child,turn:2,signal,messages:[msg]},async()=>({kind:"enter"}));
    const stream=ctx.llm.stream({...cloud,sessionId:sid,signal,messages:[{role:"user",content:envelopeText}]});
    for await(const _event of stream){/* consume the host envelope */}
  }
  return {enter:()=>invoke(main,"egg"),speak:(text="早安")=>invoke(child,"dream",text),nativeReply,selection:()=>selection,wire,listed,close:()=>hooks.get("dispose")?.()};
}


export {host,job,cloud,local,voice};
