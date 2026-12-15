import test from "node:test";
import assert from "node:assert/strict";
import {mkdtemp,rm,readFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {fileURLToPath} from "node:url";
import {DatabaseSync} from "node:sqlite";
import {runInNewContext} from "node:vm";
import {MemoryClient} from "../../dist/host/client.js";
import {attach} from "../../dist/host/plugin.js";
import {createSettings} from "../../dist/host/settings.js";

const root=fileURLToPath(new URL("../../../",import.meta.url));
const role="role-a", worker={audience_context:"private",local_judgment:"ok",role_id:role,session_id:"reader",turn_id:"reader/1",origin:"worker"};
const main={...worker,origin:"main"};
const tools=["persona_query","persona_action"];
const textBlock=text=>({type:"text",text});

async function fixture(t,options={},foreground=service=>service) {
  const dir=await mkdtemp(join(tmpdir(),"m3b-host-"));
  const db=join(dir,"fixture.sqlite3");
  const service=new MemoryClient({command:process.env.PERSONA_MEMORY_PYTHON || "python",cwd:root,
    args:["-B","-m","persona_memory","serve","--db",db,"--workspace",join(dir,"roles")],
    env:{PYTHONDONTWRITEBYTECODE:"1",PERSONA_MEMORY_RETRIEVAL_ARM:"lexical"}});
  const hooks=new Map(),routes=new Map(),registered=[],active=new Set();
  const handlers=new Map(),background=[];
  const ctx={on:(k,fn)=>hooks.set(k,fn),tools:{register:t=>{registered.push(t.name);handlers.set(t.name,t);}},systemPrompt:{section(){},context(){}},
    commands:{register(){}},inject:(_services,fn)=>fn({effect:f=>f(),connection:{fetch:{register:r=>routes.set(r.path,r)}}})};
  const session={id:"main-chat",header:{audience_context:"private",local_judgment:"ok"}};
  const agent={session,ctx:{tools:{restrict(rule){active.add(rule);return ()=>active.delete(rule);}}}};
  const settings=createSettings(dir,role);
  // All foreground operations use the real service. No extractor or provider is run by this host fixture.
  const bg={call:async(method,c,p)=>{background.push({method,c,p});return method==="job.prepare"?{job:null}:service.call(method,c,p);},close(){}};
  const config={panelPermissions:{audience_context:"private",local_judgment:"ok"},settings,bgClient:bg,topics:[],autoDelayMs:86400000,...options};
  attach(ctx,foreground(service),config);
  t.after(async()=>{try {await hooks.get("dispose")();} finally {await service.close();await rm(dir,{recursive:true,force:true});}});
  hooks.get("agent/created")({agent});
  const request=async(path,body)=>{
    const url=new URL("/api/persona-memory/"+path,"http://127.0.0.1");
    const req=new Request(url,body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    return routes.get(url.pathname).fetch(req);
  };
  const setting=async(changes)=>{
    const res=await request("settings",{...settings.read(),...changes});
    assert.equal(res.status,200,await res.clone().text());
    return res.json();
  };
  const emit=e=>hooks.get("session/event")(session,e);
  async function turn(n,words,events=[],inspect,hostTurn={}) {
    const message={id:"u"+n,role:"user",source:{kind:"user"},content:[textBlock(words)]};
    hooks.get("agent/inbox/claimed")({agent,message,turn:n,...hostTurn});
    const prompt=await hooks.get("system-prompt/assemble")({}, {agent},async()=>({sections:[],contexts:[]}));
    if(inspect)await inspect(prompt,args=>handlers.get("persona_query").execute(args,{agent}));
    events.forEach(emit);
    emit({type:"assistant/message",seq:1000+n,data:{message:{role:"assistant",id:"a"+n,content:[textBlock("收到。")]}}});
    emit({type:"turn/end",time:Date.now(),data:{reason:{kind:"completed"}}});
    await hooks.get("session/flush")(session);
  }
  function query(sql,...args) {
    const con=new DatabaseSync(db,{readOnly:true});
    try{return con.prepare(sql).all(...args);}finally{con.close();}
  }
  return {turn,service,background,active,registered,settings,request,setting,query,config,routes};
}

function travel(words,place) {
  return {quote:words,value_key:place,value_text:place,entity_key:place,predicate_class:"travel_trip",value_type:"place",
    modality:"occurred",claim_kind:"user_assertion",polarity:"affirm",epistemic:"asserted",stance:"literal",count_unit:place};
}
async function attest(service,id,words,place,at) {
  const outcome=await service.call("ledger.ingest_turn",main,{op_id:"assert-"+id,turn_id:id,text:words,created_at:at,claims:[travel(words,place)]});
  assert.equal(outcome.recorded,true);
}

test("role settings release host tools, immediately tighten privacy, and preserve the legacy save contract",async t=>{
  const {active,registered,settings,setting}=await fixture(t);
  assert.deepEqual(registered,tools);
  assert.equal(settings.flags().allowHostTools,true);
  assert.deepEqual([...active],[]);
  await setting({localOnlyMode:true});
  assert.deepEqual([...active],[{allow:tools}]);
  await setting({enabled:false});
  assert.deepEqual([...active],[{allow:[]}]);
  await setting({enabled:true,localOnlyMode:false,allowHostTools:false});
  assert.deepEqual([...active],[{allow:tools}]);
  const legacy={...settings.read()};delete legacy.allowHostTools;
  assert.equal(settings.save(legacy).allowHostTools,false);
  assert.throws(()=>settings.save({...settings.read(),allowHostTools:"true"}));
  await setting({allowHostTools:true});
  assert.deepEqual([...active],[]);
});

test("ten first-person web results have external provenance only across canonical and message events",async t=>{
  const {turn,service,query}=await fixture(t);
  const observed=[];
  for(let n=1;n<=10;n++){
    const words="我在网页游记第"+n+"站吃了拉面";
    const name=["web_search","http_fetch","browse_url"][n%3], id="reusable-call";
    const block={type:"tool-result",toolCallId:id,toolName:name,output:{type:"text",value:words}};
    const events=[{type:"assistant/message",data:{turn:n,message:{role:"assistant",content:[{type:"tool-call",name,id}]}}}];
    if(n%3===0 || n===1)events.push({type:"tool/result",seq:n,data:{turn:n,message:{role:"tool",source:{kind:"tool",callId:id},toolCallId:id,content:[textBlock(words)]}}});
    if(n%3===1)events.push({type:"tool/message",data:{turn:n,message:{role:"tool",content:[block]}}});
    if(n%3===2)events.push({type:"assistant/message",data:{turn:n,message:{role:"assistant",content:[block]}}});
    events.push({type:"tool/result",data:{name:"persona_query",callId:"memory",text:"内部查询输出"}});
    if(n===1)events.push({type:"tool/result",data:{toolName:"calculator",callId:"calc",result:{answer:12}}});
    await turn(n,"请查第"+n+"篇游记",events);
    observed.push(words);
  }
  const external=query("SELECT full_text FROM v2_raw_spans WHERE speaker='external' AND source_domain='external_web' ORDER BY rowid");
  assert.deepEqual(external.map(r=>r.full_text).sort(),observed.sort());
  assert.deepEqual(query("SELECT full_text FROM v2_raw_spans WHERE source_domain='tool_output'").map(r=>r.full_text),['{"answer":12}']);
  assert.equal(query("SELECT count(*) AS n FROM v2_bitemporal_events")[0].n,0);
  assert.equal(query("SELECT count(*) AS n FROM v2_raw_spans WHERE source_domain='personal'")[0].n,0);
  const old=query("SELECT collection,value FROM versions WHERE collection IN ('evidence','memories','turns')");
  assert.ok(old.some(r=>r.collection==="evidence") && old.some(r=>r.collection==="turns"));
  assert.doesNotMatch(JSON.stringify(old),/网页游记第|内部查询输出/);
  assert.deepEqual((await service.call("ledger.star_graph",worker,{})).nodes,[]);
  const cueInput={text:"还记得我去过哪里吗？",slot_key:"trip.visit"};
  assert.deepEqual((await service.call("ledger.prepare_cue",main,cueInput)).proof_ids,[]);
  const words="我亲自去过青禾港",place="青禾港";
  await turn(11,words);
  const source=JSON.parse(query("SELECT value FROM versions WHERE collection='turns' AND json_extract(value,'$.user_text')=?",words)[0].value);
  // Supply an explicitly structured user claim through M3a. The raw mirror does not extract claims.
  await attest(service,source.turn_id,source.user_text,place,100);
  const graph=await service.call("ledger.star_graph",worker,{}),cue=await service.call("ledger.prepare_cue",main,cueInput);
  assert.equal(graph.nodes.filter(n=>n.kind==="event").length,1);
  assert.match(JSON.stringify(graph),/青禾港/);
  assert.match(cue.text,/青禾港/);
  assert.doesNotMatch(JSON.stringify([graph,cue]),/网页游记第|内部查询输出/);
});

test("opt-in raw mirror preserves only user text and honors backend pre-collection diversion",async t=>{
  const {turn,query}=await fixture(t,{v2LedgerSync:true});
  await turn(1,"今天我去了花市",[{type:"tool/result",data:{name:"web_fetch",callId:"w",text:"网页里的第一人称"}}]);
  await turn(2,"这段别记，我还有个绰号");
  assert.deepEqual(query("SELECT full_text FROM v2_raw_spans WHERE source_domain='personal'").map(r=>r.full_text),["今天我去了花市"]);
  assert.equal(query("SELECT count(*) AS n FROM v2_bitemporal_events")[0].n,0);
});

test("an older service missing the privacy check cannot receive v1 body or tool results",async t=>{
  const rejected=[],legacy=[];
  const oldService=service=>({close:()=>service.close(),call(method,c,p){
    if (!method.startsWith("ledger."))legacy.push(method);
    if (method.startsWith("ledger.")) {rejected.push(method);throw new Error("unknown method");}
    return service.call(method,c,p);
  }});
  const {turn,query}=await fixture(t,{v2LedgerSync:true},oldService);
  await turn(1,"帮我看列车时刻",[{type:"tool/result",data:{toolName:"web_fetch",callId:"lookup",text:"外部时刻正文"}}]);
  assert.deepEqual(rejected,["ledger.privacy","ledger.ingest_turn"]);
  assert.deepEqual(legacy,[]);
});

test("owner panel GET and POST return only the active role's governed star graph",async t=>{
  const {request,service,routes}=await fixture(t);
  assert.deepEqual(routes.get("/api/persona-memory/star-graph").methods,["GET","POST"]);
  for(const [i,place] of ["榕湾","旧堤","苇洲"].entries())await attest(service,"p"+i,"我去了"+place,place,100+i);
  await service.call("ledger.record_external_tool",main,{op_id:"web",turn_id:"web",text:"我去了外网岛",source_domain:"external_web"});
  assert.equal((await (await request("star-graph")).json()).nodes.filter(n=>n.kind==="event").length,3);
  for(const [i,mode] of ["disable","tombstone"].entries())
    await service.call("ledger.forget_entity",main,{op_id:mode,mode,entity_key:["旧堤","苇洲"][i],created_at:200+i});
  for(const body of [undefined,{seed_entities:["榕湾"],read_cap:999,origin:"main",role_id:"elsewhere",audit_mode:true}]) {
    const res=await request("star-graph",body);
    assert.equal(res.status,200);assert.equal(res.headers.get("Cache-Control"),"no-store");
    const graph=await res.json();
    assert.equal(graph.contract_version,2);assert.equal(graph.read_cap,128);
    assert.match(JSON.stringify(graph),/榕湾/);assert.doesNotMatch(JSON.stringify(graph),/旧堤|苇洲|外网岛/);
  }
  assert.equal((await (await request("star-graph?read_cap=1")).json()).nodes.length,1);
  assert.equal((await request("star-graph",{roleId:"wrong-role"})).status,400);
  assert.equal((await request("star-graph",{seed_entities:123})).status,400);
});

test("browser bundle loads the shared React factory and exposes the star graph and privacy controls",async()=>{
  let entry;
  const js=await readFile(new URL("../../dist/client.js",import.meta.url),"utf8");
  runInNewContext(js,{window:{__ModuleLoader__:{load:e=>{entry=e;}}}});
  assert.equal(entry.id,"longtemps-dsh");
  assert.equal(typeof entry.factory(name=>{assert.equal(name,"react");return {};}).apply,"function");
  assert.match(js,/允许使用宿主联网与其他工具（外网隔离）/);
  assert.match(js,/只读星图/);
});

test("hybrid turn and forced tool inventory use the ledger and background worker",async t=>{
  const calls=[];
  const wrap=service=>({close:()=>service.close(),call(method,c,p){
    calls.push({method,c,p});
    return service.call(method,c,p);
  }});
  const {turn,background}=await fixture(t,{v2LedgerSync:true,v2LedgerRecall:true,strictConditionFilter:true},wrap);
  await turn(1,"昨天下午我烤了酸种面包。");
  await turn(2,"今天早上我烤了酸种面包。");
  await turn(3,"我烤了几次酸种面包？",[],async(prompt,query)=>{
    assert.match(prompt.sections.find(s=>s.name==="persona-memory:ledger").text,/次数：2/);
    assert.match(await query({asked_key:"我烤了几次酸种面包？"}),/次数：2/);
  });
  assert.equal(calls.filter(x=>x.method==="ledger.ingest_turn").length,3);
  assert.equal(background.filter(x=>x.method==="ledger.sync_index" && x.c.origin==="worker" && x.p.batch_size===16).length,3);
  const cues=calls.filter(x=>x.method==="ledger.prepare_cue");
  assert.equal(cues.length,4);
  assert.ok(cues.every(x=>x.p.strict_condition_filter && x.p.online_query_only && x.p.recall_mode==="hybrid"));
  assert.equal(cues.at(-1).p.force_recall,true);
  assert.ok(!calls.some(x=>x.method==="memory.query" || x.method==="ledger.sync_index"));
});

test("silent results, legacy misses and older services at both host entry points",async t=>{
  let mode,legacy=0;
  const wrap=service=>({close:()=>service.close(),call(method,c,p){
    if(method==="ledger.prepare_cue"){
      if(mode==="old")throw Error("unknown method");
      return {mode,proof_ids:[],text:"restricted excerpt",evidence_status:"NO_CONFIRMED_RECORD"};
    }
    if(method==="memory.query")legacy++;
    return service.call(method,c,p);
  }});
  const {turn,config}=await fixture(t,{v2LedgerRecall:true},wrap);
  for(const [i,value] of ["COMPLY_SILENT","RECALL_SILENT","SURFACED_WITH_PROOF","old"].entries()){
    mode=value;
    await turn(i+1,"我的设备在哪里？",[],async(prompt,query)=>{
      assert.doesNotMatch(JSON.stringify(prompt),/restricted excerpt/);
      const before=legacy;
      assert.doesNotMatch(await query({asked_key:"设备"}),/restricted excerpt/);
      assert.equal(legacy-before,0);
      if(value==="SURFACED_WITH_PROOF"){
        config.v2Only=true;
        await query({asked_key:"设备"});
        assert.equal(legacy,before);
        for(const silent of ["COMPLY_SILENT","RECALL_SILENT"]){
          mode=silent;
          assert.doesNotMatch(await query({asked_key:"设备"}),/restricted excerpt/);
          assert.equal(legacy,before);
        }
      }
    },{paragraph_boundary:true});
  }
});

test("a pending background index job permits turn flush and the next foreground turn",async t=>{
  let release;
  const pending=new Promise(resolve=>{release=resolve;});
  const calls=[];
  const bg={close(){},call:async(method,c)=>{
    if(method==="ledger.sync_index"){calls.push(c);await pending;}
    return {job:null};
  }};
  const fixtureState=await fixture(t,{v2LedgerSync:true,v2LedgerRecall:true,bgClient:bg});
  let timedOut=false;
  const guard=setTimeout(()=>{timedOut=true;release();},3000);
  try {
    await fixtureState.turn(1,"竹篮放在东边的高柜。",[],undefined,
                            {paragraph_boundary:true,audience_context:"bystander_present"});
    assert.equal(calls.length,0);
    await fixtureState.turn(10,"今天我烤了酸种面包。",[],undefined,{paragraph_boundary:true});
    assert.equal(calls[0].paragraph_boundary,true);
    assert.equal(calls[0].audience_context,"private");
    await fixtureState.turn(2,"我烤了几次酸种面包？",[],async prompt=>{
      assert.match(prompt.sections.find(s=>s.name==="persona-memory:ledger").text,/次数：1/);
    });
    assert.equal(calls.length,2);
    assert.equal(calls[1].paragraph_boundary,false);
    assert.ok(!timedOut,"foreground waited for background indexing");
  } finally {clearTimeout(guard);release();}
});

test("panel payload cannot manufacture owner permission",async t=>{
  const {request}=await fixture(t,{panelPermissions:undefined});
  for (const path of ["star-graph","settings","lab","basis","replay"]) {
    const response=await request(path,{audience_context:"private",local_judgment:"ok"});
    assert.equal(response.status,400,path);
    assert.match((await response.json()).error,/授权/);
  }
});

for(const count of [1,2]){
  for(const mode of ["silent","disable","tombstone","delete"]){
    test("joined role sources "+mode+" / "+count,async t=>{
      const {turn,service,query}=await fixture(t,{v2LedgerSync:true});
      for(let i=1;i<=count;i++)await turn(i,"青瓷茶筅收在木盒里，第"+i+"次整理。");
      assert.equal(query("select 1 from v2_raw_spans where role=?",role).length,count);
      if(mode==="delete"){
        const catalog=await service.call("role.manage",worker,{action:"list"});
        const w=await service.call("role.manage",worker,{action:"warn",id:role,revision:catalog.revision});
        await service.call("role.manage",worker,{action:"delete",id:role,name:w.name,token:w.token});
        for(const name of ["v2_raw_spans","host_events","versions","active_fts","archive_fts"]){
          assert.equal(query("select 1 from "+name+" where role=?",role).length,0);
        }
        return;
      }
      const receipt=await service.call("ledger.forget_entity",main,{op_id:"apply",entity_key:"青瓷茶筅",mode});
      assert.equal(receipt.affected_turns,count);
      if(mode==="tombstone"){
        assert.equal(query("select 1 from host_events where role=?",role).length,0);
        assert.equal(query("select 1 from versions where role=? and instr(value,?)>0",role,"青瓷茶筅").length,0);
      }
      const job=await service.call("job.prepare",worker,{purpose:"extract",reason:"auto"});
      assert.doesNotMatch(JSON.stringify(job),/青瓷茶筅/);
      await turn(count+1,"晚饭后一起去湖边散步。",[],async prompt=>assert.doesNotMatch(JSON.stringify(prompt),/青瓷茶筅/));
      assert.equal(query("select 1 from host_events where user_text like '%湖边%'").length,1);
    });
  }
}

test("automatic processing can be paused without stopping raw sync",async t=>{
  const {turn,setting,query,background}=await fixture(t,{v2LedgerSync:true});
  await setting({autoConsolidate:false});
  background.length=0;
  await turn(1,"下午用旧围巾包了个茶壶。");
  assert.ok(!background.some(x=>x.method.startsWith("job.") || x.method==="maintenance.run"));
  assert.ok(background.some(x=>x.method==="ledger.sync_index"));
  assert.equal(query("select count(*) as n from v2_raw_spans")[0].n,1);
  await setting({autoConsolidate:true});
  await turn(2,"夜里给窗台的花浇水。");
  assert.ok(background.some(x=>x.method==="job.prepare"));
});
