// Only the DSH SDK event bus and model transport are supplied here.
import {readSync,writeSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {resolve} from 'node:path';
import {createHash} from 'node:crypto';
import net from 'node:net';
net.Socket.prototype.connect=globalThis.fetch=()=>{throw Error('offline')};
const {attach}=await import(pathToFileURL(resolve('dsh/dist/host/plugin.js')));
let rest=Buffer.alloc(0);
function receive(){
  for(;;){
    const e=rest.indexOf(10);
    if(e>=0){const s=rest.subarray(0,e);rest=rest.subarray(e+1);return JSON.parse(s.toString())}
    const b=Buffer.alloc(65536),n=readSync(0,b);
    if(!n)process.exit(0);
    rest=Buffer.concat([rest,b.subarray(0,n)]);
  }
}
function send(x){
  const b=Buffer.from(JSON.stringify(x)+'\n');
  for(let n=0;n<b.length;)n+=writeSync(1,b,n);
}
function extract(messages,structured){
  const rows=messages.flatMap(m=>{
    try{return JSON.parse(m.content[0].text).writable??[]}catch{return []}
  });
  const annotations=structured?rows.filter(r=>r.text.includes("做完了")).map(({ref,text})=>({source_ref:ref,quote:text})):[];
  if(annotations.some(a=>!/^W\d+$/.test(a.source_ref)))throw Error("non-writable projection");
  return {...(structured?{annotations}:{}),proposals:rows.filter(r=>r.ordinary_create!==false && !/[?？]$/.test(r.text)).map(({ref,text})=>({
    action:'create',target_id:null,expected_revision:null,evidence_refs:[ref],quotes:[{ref,quote:text}],
    reason:'逐句保留陈述',fields:{body:text,kind:'fact',owner_role:'user',entities:[],topics:[],
    attributes:[],importance:1,trait_matches:{},event_date:null}
  }))};
}
const {RuntimeAuthority}=await import(pathToFileURL(resolve("dsh/dist/host/runtime-authority.js")));
async function replay({rows,mode=true,delay,retry,local,automatic,manual,structured,guard,policy,stopAfter}){
  const commands={};
  const authority=new RuntimeAuthority(policy);
  const flags=()=>({enabled:true,allowHostTools:true,localOnlyMode:false,privacyMode:false,autoConsolidate:automatic});
  authority.configure("role-a",flags());
  const settings={flags};
  send({authority:authority.env()});
  const hooks={},sections=[],tools={},open={audience_context:'private',local_judgment:'ok'};
  let dynamic,current;
  const client={close(){},async call(method,context,payload){
    context={...context,runtime:context.runtime??authority.ticket(context)};
    authority.check(context,method);
    if(current?.fail && method==="ledger.prepare_cue")throw Error("offline tool failure");
    send({rpc:{method,context,payload}});
    const r=receive();
    if(!r.ok)throw Object.assign(Error(r.error.message),r.error);
    return r.result;
  }};
  function transport(req){
    const {signal,...wire}=req;
    current.out.push(structuredClone(wire));
    const purpose=req.purpose;
    const answer=!purpose?current.reply:JSON.stringify(purpose==='extract'?extract(req.messages,structured):{response:'hold'});
    return (async function*(){
      if(!purpose && current.test){
        if(!current.test.endOnly)for(const text of answer)yield {type:"text-delta",text};
        current.complete=true;
        yield {type:"block-end",block:{type:"text",text:answer}};
      }else yield {type:'text-delta',text:answer};
      yield {type:'finish',reason:{kind:'stop'}};
    })();
  }
  const ctx={on:(k,f)=>hooks[k]=f,commands:{register(t){commands[t.name]=t}},tools:{register:t=>tools[t.name]=t},
    systemPrompt:{section:s=>sections.push(s),context:c=>dynamic=c.text},llm:{stream:transport}};
  const model={provider:'openai',model:'offline'},localModel={provider:'local',model:'offline'};
  attach(ctx,client,{authority,settings,yellowRedGuard:guard?.yellow,expressionGuard:guard?.expression,topics:[],roleId:'role-a',bgClient:client,allowHostTools:true,localModel,
    localOnlyMode:!!local,v2LedgerSync:true,v2LedgerRecall:mode,autoDelayMs:86400000,
    autoBatchTurns:delay?100000:3});
  let turn=0;
  for(const r of rows){
    turn++;
    if(stopAfter && turn===stopAfter+1){automatic=false;authority.configure("role-a",flags())}
    current={out:[],reply:r.reply??'嗯，我听着呢。',answers:[]};
    current.test=guard && turn===rows.length?guard:null;
    send({start:turn});
    const agent={session:{id:r.session,header:r.header??open},model:{current:()=>model}};
    const message={id:'m'+turn,role:'user',source:{kind:'user'},content:[{type:'text',text:r.text}]};
    if(r.attachment)message.content.push({type:'file',attachment:{name:r.attachment,
      bytes:Buffer.byteLength(r.attachment),attachmentId:'sha256:'+createHash('sha256').update(r.attachment).digest('hex')}});
    const emit=e=>hooks['session/event'](agent.session,e);
    const signal=new AbortController().signal;
    emit({type:'agent/inbox/spliced',time:r.at*1000,data:{inserted:[message]}});
    hooks['agent/inbox/claimed']({agent,turn,message,...r.auth});
    const sys=await hooks['system-prompt/assemble']({}, {agent},async()=>({sections:[...sections],contexts:[]}));
    current.sections=sys.sections;
    current.context=dynamic({agent});
    const decision=await hooks['agent/pre-step']({agent,turn,messages:[message],signal,...r.auth},async()=>({kind:'enter'}));
    current.decision=decision.kind;
    if(current.test?.tool){
      current.tool=await tools.persona_query.execute({asked_key:r.text},{agent});
      if(current.test.failTool){
        current.fail=true;
        current.tool2=await tools.persona_query.execute({asked_key:r.text},{agent});
      }
    }
    for(let i=0;i<(retry && turn===rows.length?2:1);i++){
      const system=[...sys.sections.map(s=>s.text),current.context].filter(Boolean).join('\n');
      const req={sessionId:r.session,...model,signal,messages:[...(system?[{role:'system',content:system}]:[]),message]};
      let answer='';
      for await(const chunk of hooks['llm/stream'](req,()=>transport(req))){
        if(current.test && !current.complete && (chunk.text || chunk.block?.text))current.leaked=true;
        if(chunk.type==='text-delta')answer+=chunk.text;
        if(chunk.type==='block-end' && chunk.block.type==='text')current.end=chunk.block.text;
        if(chunk.type==='error')current.error=chunk.error;
      }
      current.answers.push(answer);
    }
    if(retry && turn===rows.length){
      // Separate availability challenge AFTER both natural deliveries.
      send({diagnostic:true});
      current.challenge=await tools.persona_query.execute({asked_key:r.text},{agent});
      send({diagnostic:false});
    }
    if(r.tool)emit({type:'tool/result',data:{turn,toolName:'web_fetch',callId:'w'+turn,text:r.tool}});
    emit({type:'assistant/message',seq:turn*2,data:{turn,message:{role:'assistant',id:'a'+turn,
      content:[{type:'text',text:current.answers.at(-1)}]}}});
    emit({type:'turn/end',time:r.at*1000+3000,data:{turn,reason:{kind:'completed'}}});
    // A burst of messages stays within the idle debounce. Drain event microtasks
    // (including append and index sync) before advancing the simulated clock.
    await new Promise(resolve=>setImmediate(resolve));
    if(!delay || turn===rows.length)await hooks['session/flush'](agent.session);
    if(manual && turn===1)current.manual=await commands.remember.handler({agent,commandId:"owner",...open});
    if(turn===rows.length)await hooks.dispose();
    send({end:current});
  }
  send({done:true});
}
for(;;){
  try{await replay(receive())}catch(e){send({fatal:e.stack});process.exit(1)}
}
