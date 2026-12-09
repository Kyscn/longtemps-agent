import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";
import test from "node:test";
import {attachPanel} from "../../dist/host/panel.js";

test("the desktop routes delegate only after the DSH connection supplies its owner-only channel",async()=>{
  const routes = new Map(), calls = [];
  const connection = {fetch:{register(route){routes.set(route.path,route);return ()=>routes.delete(route.path);}}};
  attachPanel({inject(names,mount){assert.deepEqual(names,["connection"]);mount({connection,effect:fn=>fn()});}},{
    read(){return {version:"v1"};},
    save(value){calls.push(value);return {version:"v2"};},
    lab(value){return {dataset:value.dataset};},
  });
  const request = (route, data) => {
    const url = "https://localhost/api/persona-memory/"+route;
    return routes.get(new URL(url).pathname).fetch(new Request(url,data===undefined ? {}:{
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data),
    }));
  };
  assert.deepEqual(await (await request("settings")).json(),{version:"v1"});
  const saved=await request("settings",{version:"v1",enabled:true});
  assert.equal(saved.headers.get("Cache-Control"),"no-store");
  assert.deepEqual(calls,[{version:"v1",enabled:true}]);
  assert.deepEqual(await (await request("lab",{dataset:"demo"})).json(),{dataset:"demo"});
  assert.equal((await request("settings",[])).status,400);
  assert.equal((await routes.get("/api/persona-memory/settings").fetch(new Request("https://localhost/",{method:"POST",body:"plain"}))).status,415);
  assert.equal(calls.length,1);
});

test("the browser factory registers DSH sidebar, main view, and plugin config while keeping React external",()=>{
  const wire = {}, pending = [];
  runInNewContext(readFileSync(new URL("../../dist/client.js",import.meta.url),"utf8"),{
    window:{__ModuleLoader__:{load:entry=>{wire.entry=entry;}}},
    setTimeout:callback=>pending.push(callback),
  });
  assert.equal(wire.entry.id,"longtemps-dsh");
  const client = wire.entry.factory(id=>{assert.equal(id,"react");return {};});
  const registrations=[], opened=[];
  let executed, current="source";
  const shell={uiWorkspace:{selection:{getSnapshot:()=>({sessionId:current})},openSession:id=>opened.push(id)},
    commandUi:{decorate(){}},on:(name,handler)=>{assert.equal(name,"command/executed");executed=handler;}};
  client.apply({inject:(_services,mount)=>mount(shell),slots:{
    inject:(name,fn)=>fn(),
    register:(options,render)=>registrations.push({options,render}),
  }});
  assert.equal(registrations.some(entry=>entry.options.name==="settings.section"),false);
  const sidebarEntry = registrations.find(entry=>entry.options.name==="sidebar.panellist");
  const mainEntry = registrations.find(entry=>entry.options.name==="main");
  const configEntry = registrations.find(entry=>entry.options.name==="plugins.bundle.config");
  assert.equal(sidebarEntry?.options.id,"persona-memory");
  assert.equal(mainEntry?.options.key,"persona-memory");
  assert.equal(configEntry?.options.key,"longtemps-dsh");
  assert.equal(mainEntry.render,configEntry.render);
  const target="egg-"+"b".repeat(24);
  executed("source","egg",{kind:"success",text:"彩蛋会话 "+target+"\n继续。"});
  executed("different","egg",{kind:"success",text:"彩蛋会话 "+target+"\n继续。"});
  executed("source","remember",{kind:"success",text:"彩蛋会话 "+target+"\n继续。"});
  executed("source","egg",{kind:"error",text:"彩蛋会话 "+target+"\n继续。"});
  assert.deepEqual(opened,[]);
  assert.equal(pending.length,1);
  pending.shift()();
  assert.deepEqual(opened,[target]);
  executed("source","dream",{kind:"success",text:"彩蛋会话 "+target+"\n继续。"});
  current="another-session";
  pending.shift()();
  assert.deepEqual(opened,[target]);
});
