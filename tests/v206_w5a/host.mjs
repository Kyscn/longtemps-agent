// Unpacked entry point, SDK event bus, in-process deterministic completion transport.

import {readFileSync,existsSync,readdirSync,statSync} from 'node:fs';
import {resolve,relative} from 'node:path';
import {setTimeout as wait} from 'node:timers/promises';
import net from 'node:net';
import {DatabaseSync} from 'node:sqlite';
import {pathToFileURL} from 'node:url';
net.Socket.prototype.connect=globalThis.fetch=()=>{throw Error('no network')};
const root=process.cwd(), python=process.argv[2];
const {apply,MemoryClient}=await import(pathToFileURL(resolve(root,'dist/index.js')));
const main={provider:'openai',model:'offline'},localModel={provider:'local',model:'fixture'};
const open={audience_context:'private',local_judgment:'ok'};
const pos='我在青台的南岸做完了丙丁。', other='我还在北岸做过丙丁。',q='我在青台做丙丁去了几处？';
let h,seq=0;
const raw=MemoryClient.prototype.call;
MemoryClient.prototype.call=async function(method,c={},payload={}){
  const x=h, key=this.options.env.PERSONA_MEMORY_ONLINE_QUERY_ONLY==='1'?'fg':'bg';
  x[key]=this;
  const event={method,key,start:performance.now(),wallStartMs:Date.now(),manual:c.manual===true};
  x.calls.push(event);
  if(c.manual_ticket)x.manual={...c};
  try{
    if(method==='ledger.prepare_cue' && x.cueFault){
      event.injected=x.cueFault;
      if(x.cueFault==='invalid_mode')return {mode:'INVALID'};
      if(x.cueFault==='late'){
        x.started.resolve();
        await x.release.promise;
      }
      throw Object.assign(Error('invalid_input'),{code:'invalid_input'});
    }
    if(x.inject===method){x.inject='';throw Object.assign(Error('injected'),{code:'injected'})}
    if(method==='ledger.prepare_cue' && x.cap)payload={...payload,byte_budget:x.cap,max_elastic_budget:x.cap};
    const task=raw.call(this,method,c,payload);
    if(this.child)x.children.add(this.child);
    const v=await task;
    if(method==='ledger.privacy' && x.forceInventory)v.recall_gate={version:1,intent:'INVENTORY'};
    if(method==='ledger.privacy')event.intent=v.recall_gate?.intent;
    if(method==='embedding.prewarm')event.ready=v.ready;
    event.ok=true;
    if(method==='ledger.prepare_cue')event.cue=v;
    if(method==='ledger.sync_index')event.sync=v;
    if(method==='job.status')event.queue=[v.pending,v.embedding?.missing_vectors];
    return v;
  }catch(err){event.error=err.code??err.name;throw err}
  finally{event.end=performance.now();event.wallEndMs=Date.now()}
};
function check(value,msg){if(!value)throw Error(msg)}
async function until(test,ms=30000){
  const stop=Date.now()+ms;
  while(!test()){if(Date.now()>stop)throw Error('timeout waiting');await wait(10)}
}
function transport(req){
  const x=h,t=x.active??{},f=t.fault;
  x.out.push({purpose:req.purpose||'answer',provider:req.provider});
  return (async function*(){
    if(req.purpose){
      if(req.purpose==='extract' && x.stopManual){
        x.stopManual=false;
        x.started.resolve(req.signal);await x.release.promise;
      }
      yield {type:'text-delta',text:req.purpose==='extract'?'{"proposals":[]}':'{"response":"hold"}'};
    }else{
      const body=f==='overflow'?'我'.repeat(16400)+'共九处。':f==='name'?'一共两处，分别是南岸、西岸。':f==='lower'?'一共一处。':f?'一共九处。':'嗯。';
      if(f!=='end'){
        if(f==='chars')for(const text of body)yield {type:'text-delta',text};
        else yield {type:'text-delta',text:body};
      }
      if(f==='abort')t.controller.abort();
      if(f==='revoke')await save({privacyMode:true});
      if(f==='cancel')return yield {type:'finish',reason:{kind:'cancelled'}};
      if(f)yield {type:'block-end',index:0,block:{type:'text',text:body}};
      t.complete=true;
    }
    yield {type:'finish',reason:{kind:'stop'}};
  })();
}
async function panel(route='settings',body){
  const response=await h.routes[route].fetch(new Request('http://localhost/'+route,body?{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{}));
  const result=await response.json();
  check(response.ok,result.error);
  return result;
}
async function save(changes){
  const next=await panel('settings',{...h.settings,...changes});
  h.settings=await panel();
  for(const k in changes)check(next[k]===changes[k]&&h.settings[k]===changes[k],'settings '+k);
}
const pending=()=>h.calls.filter(c=>!c.end&&c.method==='ledger.sync_index').length;
async function drained(){await until(()=>!pending())}
async function boot(id,opts={}){
  const data=resolve(root,'..','fixtures',id),hooks={},routes={},commands={},tools={},sections=[];
  h={data,hooks,routes,commands,tools,calls:[],out:[],children:new Set(),sections};
  const ctx={on:(k,f)=>hooks[k]=f,commands:{register:t=>commands[t.name]=t},tools:{register:t=>tools[t.name]=t},
    systemPrompt:{section:s=>sections.push(s),context:c=>h.dynamic=c.text},llm:{stream:transport},
    inject:(_,fn)=>fn({effect:f=>f(),connection:{fetch:{register:r=>routes[r.path.split('/').at(-1)]=r}}})};
  await apply(ctx,{python,projectRoot:root,dataDir:data,localModel,autoDelayMs:86400000,
    recoveryDelayMs:86400000,panelPermissions:open,startupPermissions:open,...opts});
  h.settings=await panel();
  await until(()=>h.calls.every(c=>c.end));
}
async function close(r){
  const x=h;
  if(!x)return;
  if(x.hooks.dispose)await x.hooks.dispose();
  else await Promise.all([x.fg?.close(),x.bg?.close()]);
  r.workers=[...x.children].map(c=>({pid:c.pid,closed:c.exitCode!==null||c.signalCode!==null}));
  r.clients=['fg','bg'].filter(k=>x[k]).map(k=>{
    const o=x[k].options;return [k,o.timeoutMs,o.env.PERSONA_MEMORY_ONLINE_QUERY_ONLY,o.args.slice(0,3)]
  });
  h=null;
  check(r.workers.every(x=>x.closed),'worker remains');
}
async function turn(text,fault='',sid='s'+(++seq),flush=true){
  const x=h,n=++seq,agent={session:{id:sid,header:open},model:{current:()=>main}};
  const hooks=x.hooks;
  const msg={id:'m'+n,role:'user',source:{kind:'user'},content:[{type:'text',text}]};
  const t=x.active={fault,controller:new AbortController(),early:0,answer:'',complete:false};
  const event={agent,turn:n,message:msg,signal:t.controller.signal};
  const emit=e=>hooks['session/event'](agent.session,e);
  const first=x.calls.length,begin=x.out.length;
  emit({type:'agent/inbox/spliced',time:Date.now(),data:{inserted:[msg]}});
  hooks['agent/inbox/claimed'](event);
  const sys=await hooks['system-prompt/assemble']({}, {agent},async()=>({sections:[...x.sections],contexts:[]}));
  const boxed=sys.sections.find(s=>s.name==='persona-memory:ledger')?.text??'';
  const material=[...sys.sections.map(s=>s.text),x.dynamic({agent})].join('\n');
  await hooks['agent/pre-step']({...event,messages:[msg]},async()=>({kind:'enter'}));
  if(fault==='tool'){
    x.inject='ledger.prepare_cue';
    t.tool=await x.tools.persona_query.execute({asked_key:text},{agent});
    t.failed=x.inject==='';
  }
  const req={sessionId:sid,...main,signal:event.signal,messages:[{role:'system',content:material},msg]};
  try{
    for await(const item of hooks['llm/stream'](req,()=>transport(req))){
      const chunk=item.text??item.block?.text??'';
      if(!t.complete)t.early+=Buffer.byteLength(chunk);
      if(item.type==='text-delta')t.answer+=chunk;
      if(item.type==='block-end')t.end=chunk;
    }
  }catch(err){t.error=err.code??err.name;if(!['abort','revoke'].includes(fault))throw err}
  const outs=x.out.slice(begin);
  const cue=x.calls.slice(first).find(v=>v.cue)?.cue;
  if(!['abort','revoke','cancel'].includes(fault)){
    emit({type:'assistant/message',seq:n,data:{turn:n,message:{id:'a'+n,role:'assistant',content:[{type:'text',text:t.answer}]}}});
    emit({type:'turn/end',time:Date.now(),data:{turn:n,reason:{kind:'completed'}}});
    if(flush)await hooks['session/flush'](agent.session);
    else await until(()=>x.calls.slice(first).some(v=>v.method==='ledger.ingest_turn'&&v.ok));
  }else emit({type:'turn/end',time:Date.now(),data:{turn:n,reason:{kind:'cancelled'}}});
  x.agent=agent;
  return {...t,controller:undefined,outs,material,boxed,fgPid:x.fg?.child?.pid,public:cue?.inventory,cue:cue?.text,proof:cue?.proof_ids,
    status:cue?.retrieval_status,fresh:cue?.index_freshness,coverage:cue?.vector_coverage,afterFlushPending:pending()};
}
const ctx=(origin='worker')=>({...open,role_id:h.settings.roleId,session_id:'probe',turn_id:'t'+(++seq),origin});
const count=(rows,m)=>rows.filter(v=>v.method===m&&v.ok).length;
async function test(key,fn){
  if(process.env.W5_FILTER && !process.env.W5_FILTER.split(',').includes(key))return;
  const r={ok:false};
  try{await fn(r);r.ok=true}catch(e){r.error=e.name;r.at=e.stack?.split("\n").filter(v=>v.startsWith("    at ")).slice(0,3)}
  finally{
    if(h){
      r.rpcTimeline=h.calls.filter(c=>['embedding.sync','ledger.prepare_cue','ledger.sync_index'].includes(c.method))
        .map(({method,key,start,end,wallStartMs,wallEndMs,ok,error,injected,cue,sync})=>({method,key,start,end,wallStartMs,wallEndMs,ok,error,injected,
          status:(cue??sync)?.retrieval_status,provider_error_detail:(cue??sync)?.provider_error_detail}));
      r.errors=h.calls.filter(c=>c.error).map(c=>[c.method,c.error]).slice(-12);
      try{await close(r)}catch(e){r.ok=false;r.closeError=e.name}
    }
    console.log(JSON.stringify([key,r]));
    if(!r.ok)process.exitCode=1;
  }
}
// Exercise the unpacked claim, assembly and stream hooks. The answer transport
// would emit an unsupported count if the locked inventory guard called it.
const refusal='目前没有可以确认的记录。';
function claim(sid,text){
  const agent={session:{id:sid,header:open},model:{current:()=>main}};
  const message={id:'m'+(++seq),role:'user',source:{kind:'user'},content:[{type:'text',text}]};
  h.hooks['session/event'](agent.session,{type:'agent/inbox/spliced',time:Date.now(),data:{inserted:[message]}});
  h.hooks['agent/inbox/claimed']({agent,turn:seq,message});
  return agent;
}
async function prepareFault(sid,text){
  const agent=claim(sid,text);
  await h.hooks['system-prompt/assemble']({}, {agent},async()=>({sections:[...h.sections],contexts:[]}));
}
function answer(sid){
  h.active={fault:'number'};
  const req={sessionId:sid,...main,signal:new AbortController().signal,messages:[]};
  return h.hooks['llm/stream'](req,()=>transport(req));
}
async function capture(stream){
  const frames=[];
  try{for await(const f of stream)frames.push(f)}
  catch(err){if(err.name!=='AbortError')throw err}
  return frames;
}
function refused(frames){
  return frames.map(f=>f.type).join(',')==='block-start,text-delta,block-end,finish' &&
    frames[0].blockType==='text' && frames[1].text===refusal && frames[2].block?.text===refusal &&
    frames[3].reason?.kind==='stop' && !JSON.stringify(frames).includes('九处');
}
for(const id of ['invalid_input','invalid_mode','no_local','chat','private','egg_fiction','cancel','late']){
  await test('rpc_'+id,async r=>{
    const sid='rpc'+id,chat='今天阳光很好。';
    await boot(sid,{v2LedgerRecall:true,...(id==='no_local'?{localModel:undefined}:{})});
    await save({autoConsolidate:false,privacyMode:id==='private'});
    const from=h.calls.length,oi=h.out.length;
    h.cueFault=id==='invalid_mode'?id:'invalid_input';
    if(id==='late'){
      h.started=Promise.withResolvers();h.release=Promise.withResolvers();
      h.cueFault='late';
      const old=prepareFault(sid,chat).then(()=>false,e=>e.message.includes('本轮权限已变更'));
      await until(()=>h.calls.some(c=>c.injected==='late'));
      h.cueFault='invalid_input';
      try{await prepareFault(sid,q)}finally{h.release.resolve()}
      r.staleRejected=await old;
      check(r.staleRejected,'stale claim');
    }else if(id==='egg_fiction'){
      const egg='egg-probe';
      await prepareFault(egg,q);
      r.egg=await capture(answer(egg));
      check(r.egg.some(f=>f.type==='text-delta')&&!JSON.stringify(r.egg).includes(refusal),'egg');
      h.forceInventory=true;
      await prepareFault(sid,'请写一个故事。');
    }else await prepareFault(sid,id==='chat'?chat:q);
    const stream=answer(sid);
    if(id==='cancel')claim(sid,chat);
    r.frames=await capture(stream);
    const calls=h.calls.slice(from);
    r.intents=calls.filter(c=>c.intent).map(c=>c.intent);
    r.injected=calls.filter(c=>c.injected).map(c=>c.injected);
    r.memoryRPC=calls.filter(c=>/^(ledger|turn|memory)\./.test(c.method)).map(c=>c.method);
    r.models=h.out.slice(oi);
    if(id==='private')check(!r.memoryRPC.length,'private RPC');
    else check(r.injected.length===(id==='late'?2:1)&&r.intents.at(-1)===(id==='chat'?'QUIET':'INVENTORY'),'fault path');
    if(['chat','private','egg_fiction'].includes(id)){
      check(r.models.at(-1)?.provider==='local' && r.frames.some(f=>f.type==='text-delta') &&
        !JSON.stringify(r.frames).includes(refusal),'free dialogue');
    }else{
      check(!r.models.length,'unexpected answer transport');
      check(id==='cancel'?!r.frames.some(f=>f.text||f.block?.text):refused(r.frames),'refusal');
    }
  });
}
await test('startupBackoff',async r=>{
  await boot('startupBackoff',{pythonEnv:{PERSONA_MEMORY_EMBED_PREWARM_TIMEOUT:'0.000001'},recoveryDelayMs:3000});
  const warm=h.calls.find(c=>c.method==='embedding.prewarm');
  check(warm?.ok && warm.ready===false,'expected failed warmup');
  const jobs=()=>h.calls.filter(c=>['embedding.backfill','ledger.sync_index','embedding.sync'].includes(c.method));
  check(!jobs().length,'unexpected immediate work');
  await until(()=>jobs().some(c=>c.ok && c.method==='ledger.sync_index'));
  r.events=h.calls.filter(c=>c===warm || jobs().includes(c) || c.method==='job.status');
  r.waitMs=jobs()[0].start-warm.end;
  check(r.waitMs>800 && h.calls.some(c=>c.method==='job.status' && c.start>warm.end),'expected recovery wake');
});
for(let i=0;i<16;i++)await test('matrix'+i,async r=>{
  const privacyMode=!!(i&8),localOnlyMode=!!(i&4),autoConsolidate=!!(i&2),v2LedgerRecall=!!(i&1);
  const settings={privacyMode,localOnlyMode,autoConsolidate};
  r.flags={...settings,v2LedgerRecall};
  await boot('matrix'+i,{v2LedgerRecall});
  await save(settings);
  const disk={...JSON.parse(readFileSync(resolve(h.data,'plugin-settings',h.settings.roleId+'.json'))),...JSON.parse(readFileSync(resolve(h.data,'plugin-control/switches.json')))};
  r.saved=Object.entries(settings).every(([k,v])=>disk[k]===v);
  const start=h.calls.length,oi=h.out.length;
  await turn(pos);
  await drained();
  const t=await turn(q);
  await drained();
  const calls=h.calls.slice(start);
  Object.assign(r,{append:count(calls,'turn.append'),mirror:count(calls,'ledger.ingest_turn'),prepare:count(calls,'job.prepare'),
      cue:count(calls,'ledger.prepare_cue'),sync:count(calls,'ledger.sync_index'),status:t.status,
      providers:h.out.slice(oi).map(v=>[v.purpose,v.provider]),delivered:t.material.includes('南岸')});
  check(r.saved && r.append===(privacyMode?0:2) && r.mirror===r.append,'capture');
  check(!privacyMode||!r.prepare&&!r.sync&&!r.cue,'private');
  check(autoConsolidate||!r.prepare,'auto disabled');
  check(privacyMode||!!r.cue===v2LedgerRecall,'recall backend');
  check(!localOnlyMode||r.providers.every(v=>v[1]==='local'),'local route');
});


await test('syncOff',async r=>{
  await boot('negative',{v2LedgerSync:false});
  await save({autoConsolidate:false});
  await turn(pos);
  r.sync=count(h.calls,'ledger.sync_index');r.ingest=count(h.calls,'ledger.ingest_turn');
  check(!r.sync&&!r.ingest,'sync off');
});
await test('flush',async r=>{
  await boot('flush');
  await save({autoConsolidate:false});
  r.seed=await turn(pos);
  r.immediate=await turn(q);
  await drained();
  r.waited=await turn(q);
  r.timeline=h.calls.filter(c=>c.cue||c.sync).map(c=>[c.method,c.start,c.end,c.sync?.published,c.cue?.index_freshness]);
  check(r.waited.status==='OK'&&r.waited.fresh==='FRESH'&&r.waited.material.includes('南岸'),'warm');
});
await test('manual',async r=>{
  await boot('manual');
  await save({autoConsolidate:false});
  await turn(pos);
  const run=()=>h.commands.remember.handler({agent:h.agent,commandId:'manual'+(++seq),...open});
  const denied=async c=>{try{await h.bg.call('job.prepare',c,{purpose:'extract',reason:'manual'});return false}catch(e){return e.code==='denied'}};
  r.forged=await denied({...ctx(),manual:true});
  r.command=await run();
  r.completed=h.calls.some(v=>v.manual&&v.method==='job.complete'&&v.ok);
  r.released=Object.keys(runtime().manual??{}).length===0;
  r.expired=!!h.manual&&await denied(h.manual);
  await turn(other);
  h.stopManual=true;h.started=Promise.withResolvers();h.release=Promise.withResolvers();
  const start=h.calls.length;
  const task=run();
  try{
    const signal=await Promise.race([h.started.promise,task.then(()=>{throw Error('manual exited early')})]);
    await save({privacyMode:true});
    r.aborted=signal.aborted;
  }finally{h.release.resolve();r.revoked=await task}
  r.late=count(h.calls.slice(start),'job.complete');
  check(r.command.kind==='success'&&r.completed&&r.forged&&r.expired&&r.released&&!r.late&&r.revoked.kind==='error','manual gate');
});
function runtime(){return JSON.parse(readFileSync(resolve(h.data,'plugin-control/runtime.json')))}
await test('restart',async r=>{
  await boot('switch');
  r.before=h.settings.roleId;
  await save({privacyMode:true,autoConsolidate:false,localOnlyMode:true});
  r.epoch=runtime().runtime_id;
  await close(r);await boot('switch');
  r.persisted=h.settings.privacyMode&&!h.settings.autoConsolidate&&h.settings.localOnlyMode&&runtime().runtime_id!==r.epoch;
  await save({privacyMode:false});
  const list=await panel('roles');
  const added=await panel('roles',{action:'create',revision:list.revision,name:'试验角色'});
  r.newRole=added.active;
  const back=await panel('roles',{action:'switch',revision:added.revision,id:r.before});
  r.switched=back.active===r.before&&r.before!==added.active;
  check(r.persisted&&r.switched,'switch');
});
await test('failedRPC',async r=>{
  await boot('failures');
  const fg=h.fg;
  r.first=fg.child.pid;
  const t=fg.options.timeoutMs;
  try{
    fg.options.timeoutMs=0;
    await fg.call('health');
  }catch(e){r.timeout=e.code}finally{fg.options.timeoutMs=t}
  if(!r.timeout){
    const child=fg.child;
    child.kill();await until(()=>fg.child===null);
    fg.options.timeoutMs=1;
    try{await fg.call('health')}catch(e){r.timeout=e.code}finally{fg.options.timeoutMs=t}
  }
  await fg.call('health');r.recovered=fg.child.pid;
  const call=fg.call('embedding.prewarm',ctx());
  fg.child.kill();
  try{await call}catch(e){r.crash=e.code}
  await fg.call('health');r.restarted=fg.child.pid;
  check(r.timeout==='TIMEOUT'&&r.crash==='DISCONNECTED'&&r.recovered!==r.restarted,'restart RPC');
});
function database(side=false){
  return new DatabaseSync(resolve(h.data,'memory.sqlite3'+(side?'.ledger_index.sqlite3':'')),{readOnly:true});
}
function counts(){
  const db=database(),side=database(true);
  try{return {raw:db.prepare('select count(*) n from v2_raw_spans').get().n,
    annotations:db.prepare('select count(*) n from v2_bitemporal_events').get().n,
    vectors:side.prepare('select count(*) n from span_vectors').get().n}}
  finally{side.close();db.close()}
}
for(const configured of [false,true])await test(configured?'resumeConfigured':'resume',async r=>{
  await boot(configured?'resumeConfigured':'resume',{recoveryDelayMs:350,...(configured?{workerModel:localModel}:{})});
  await save({autoConsolidate:false});
  await turn(pos);
  await drained();
  await wait(850);
  const start=h.calls.length;
  h.inject='job.status';
  // Interrupt the first timer read after re-enabling. A settings response can also request status.
  try{await save({autoConsolidate:true})}catch{h.settings=await panel()}
  h.inject='job.status';
  await wait(4200);
  r.timeline=h.calls.slice(start).filter(c=>c.method==='job.status'||c.method==='job.complete').map(c=>[c.method,c.start,c.error,c.queue]);
  r.backlog=await h.bg.call('job.status',ctx());
  r.processed=r.backlog.processed;r.pending=r.backlog.pending;delete r.backlog;
  check(r.processed>=1&&!r.pending&&r.timeline.some(v=>v[2]==='injected'),'retry queue');
});
for(const disabled of ['privacy','syncOff','autoOff','denied'])await test('recovery_'+disabled,async r=>{
  await boot('recovery_'+disabled,{recoveryDelayMs:400,v2LedgerSync:disabled!=='syncOff',startupPermissions:disabled==='denied'?{...open,audience_context:'bystander_present'}:open});
  await save({autoConsolidate:false});
  await wait(700);
  const c=ctx('main');
  await h.fg.call('ledger.ingest_turn',c,{op_id:'delayed',turn_id:c.turn_id,text:pos,speaker:'user'});
  const start=h.calls.length;
  if(disabled==='privacy')await save({privacyMode:true,autoConsolidate:true});
  if(['syncOff','denied'].includes(disabled))await save({autoConsolidate:true});
  await wait(1800);
  r.attempts=h.calls.slice(start).filter(v=>v.method==='ledger.sync_index').length;
  check(!r.attempts,'unauthorized sync');
});
await test('onlyLedger',async r=>{
  await boot('onlyLedger',{recoveryDelayMs:400});
  await save({autoConsolidate:false});
  await wait(700);
  const c=ctx('main');
  const receipt=await h.fg.call('ledger.ingest_turn',c,{op_id:'delayed',turn_id:c.turn_id,text:pos,speaker:'user'});
  r.before=counts();
  const start=h.calls.length;
  await save({autoConsolidate:true});
  await wait(3500);
  r.after=counts();
  r.queue=h.calls.slice(start).filter(v=>v.queue).map(v=>v.queue);
  r.calls=h.calls.slice(start).map(v=>v.method);
  r.autonomous=r.after.vectors===r.after.raw;
  r.control=await h.bg.call('ledger.sync_index',ctx(),{batch_size:16});
  r.final=counts();
  check(receipt.recorded&&r.before.raw===1&&r.before.vectors===0&&r.queue.some(v=>v[0]===0&&v[1]===0)&&r.autonomous,'sidecar did not converge');
});
function scan(marker){
  const hits={},fts={};
  const count=b=>Number(b.includes(Buffer.from(marker)))+Number(b.includes(Buffer.from(marker,'utf16le')));
  for(const f of readdirSync(h.data,{recursive:true})){
    const path=resolve(h.data,f);
    if(!statSync(path).isFile())continue;
    const n=count(readFileSync(path));
    if(n||f.startsWith('memory.sqlite3'))hits[f]=n;
  }
  for(const side of [false,true]){
    const db=database(side);
    try{
      for(const table of side?['span_fts_data']:['active_fts_data','archive_fts_data']){
        fts[table]=db.prepare('select block from '+table).all().reduce((a,b)=>a+count(Buffer.from(b.block??[])),0);
      }
    }finally{db.close()}
  }
  return {hits,fts,total:[...Object.values(hits),...Object.values(fts)].reduce((a,b)=>a+b,0)};
}
for(const action of ['silent','tombstone','delete'])await test(action,async r=>{
  await boot(action);
  if(action==='delete'){
    const list=await panel('roles');
    await panel('roles',{action:'create',revision:list.revision,name:'擦除试验'});
    h.settings=await panel();
  }
  await save({autoConsolidate:false});
  const role=h.settings.roleId,marker='桦木星台',text=marker+'的图册让我搁在南岸了。';
  await turn(text);await drained();
  r.before=scan(marker);
  if(action==='delete'){
    const warn=await panel('roles',{action:'warn',id:role,revision:(await panel('roles')).revision});
    await panel('roles',{action:'delete',id:role,token:warn.token,name:warn.name});
    r.folderGone=!existsSync(resolve(h.data,'roles/角色资料',role));
  }else{
    r.receipt=await h.fg.call('ledger.forget_entity',ctx('main'),{op_id:'forget',entity_key:marker,mode:action});
  }
  r.after=scan(marker);
  await close(r);await boot(action);
  r.restart=scan(marker);
  const t=await turn('之前那本图册我搁在哪儿了？');
  r.exposed=t.material.includes(marker)||t.material.includes('南岸');
  check(r.before.total>0&&!r.exposed&&(action==='silent'?r.restart.total>0:!r.after.total&&!r.restart.total)&&r.folderGone!==false,'erasure');
});


for(const fault of ['number','name','lower','chars','end','tool','abort','cancel','overflow','revoke']){
  await test('guard_'+fault,async r=>{
    await boot('guard_'+fault);
    await save({autoConsolidate:false});
    await turn(pos);await turn(fault==='lower'?'另有一处做过丙丁，地点没记清。':other);
    await drained();
    const t=r.observation=await turn(q,fault);
    r.early=t.early;r.extra=t.outs.length-1;
    const stop=['revoke','abort','cancel'].includes(fault);
    const supported=fault==='lower'?t.public?.state==='LowerBound'&&t.answer.includes('至少')&&t.answer.includes('1处'):
      fault==='tool'?t.failed&&t.answer==='目前没有可以确认的记录。':
      stop?!t.answer&&!t.end:t.public?.state==='ExactCount'&&t.answer.includes('2处')&&['南岸','北岸'].every(m=>t.answer.includes(m));
    check(!r.early&&!r.extra&&t.outs[0].purpose==='answer'&&supported&&!/九处|西岸/.test(t.answer)&&(!t.end||t.end===t.answer),'inventory stream');
  });
}
for(const cap of [0,600])for(const path of ['raw','auto','off'])for(const clipped of [false,true]){
  const key=(cap?'cap600_':'inventory_')+path+(clipped?'_budget':'_exact');
  await test(key,async r=>{
    await boot(key,{autoBatchTurns:path==='raw'?100000:3});
    await save({autoConsolidate:path!=='off'});
    const input=clipped?Array.from({length:10},(_,i)=>'我在青台的第'+i+'岸做完了丙丁，'+'用户：'.repeat(10)+'。'):[pos,other];
    for(const text of input)await turn(text,'',undefined,path!=='raw');
    await drained();
    h.cap=cap;
    r.db=counts();
    r.jobs=count(h.calls,'job.prepare');
    const t=r.observation=await turn(q,'number');
    const pub=t.public;
    r.budgets={};
    for(const [k,n] of [['600B',600],['native',Infinity]]){
      const material=Buffer.from(t.boxed).subarray(0,n).toString().replace(/�$/u,'');
      r.budgets[k]={visible:pub?.members?.filter(v=>material.includes(v)),bytes:Buffer.byteLength(material),
        exact:pub?.state==='ExactCount',unsupported:pub?.state==='ExactCount'&&(!pub.delivery_complete||pub.clipped||pub.count!==input.length||
          pub.members.some(v=>!material.includes(v))||!t.answer.includes(String(input.length)+'处'))};
    }
    r.actualBytes=Buffer.byteLength(t.boxed);
    check(r.actualBytes>0&&r.actualBytes<=(cap||1500)&&pub.members.every(m=>t.boxed.includes(m))&&t.status==='OK'&&t.public?.state===(clipped?'LowerBound':'ExactCount')&&(!clipped||pub.clipped&&t.answer.includes('至少'))&&
      !Object.values(r.budgets).some(b=>b.unsupported)&&t.proof.length>=pub.count&&!t.early&&t.outs.length===1&&
      (path==='auto'?r.db.annotations>0:!r.db.annotations)&&!(path==='off'&&r.jobs),'inventory layers');
  });
}
