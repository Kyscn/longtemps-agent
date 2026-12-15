"""Run the installed DSH profile against a synthetic loopback Messages endpoint."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DSH = ROOT / "dsh"

def sse(text, tool=False, *, tool_name="persona_query", arguments=None):
    block = {"type":"tool_use","id":"call_fixture","name":tool_name,"input":{}} if tool else {"type":"text","text":""}
    delta = {"type":"input_json_delta","partial_json":json.dumps(arguments if arguments is not None else {"topics":["算法与数据结构"]},ensure_ascii=False)} if tool else {"type":"text_delta","text":text}
    events = [
        {"type":"message_start","message":{"id":"msg-fixture","type":"message","role":"assistant","model":"deepseek-flash","content":[],"usage":{"input_tokens":14,"output_tokens":0}}},
        {"type":"content_block_start","index":0,"content_block":block},
        {"type":"content_block_delta","index":0,"delta":delta},
        {"type":"content_block_stop","index":0},
        {"type":"message_delta","delta":{"stop_reason":"tool_use" if tool else "end_turn"},"usage":{"output_tokens":7}},
        {"type":"message_stop"}]
    return "".join("event: "+e["type"]+"\ndata: "+json.dumps(e,ensure_ascii=False)+"\n\n" for e in events).encode()

def seed_standing(data):
    sys.path.insert(0,str(ROOT))
    from persona_memory.app.demo import Story, START, context, creation
    from persona_memory.app.service import Service
    story=Story.__new__(Story)
    story.counter=0;story.at=START;story.worker=context("fixture-worker",origin="worker")
    story.service=Service(data/"memory.sqlite3",data/"roles")
    for sid,quote,attribute,topics,scope in [
        ("name","以后每轮都叫我小松。",("user","nickname","小松"),[],"every_turn"),
        ("algorithm","以后讲算法时先给手算例子。",("user","explanation","手算例子"),["算法与数据结构"],"topic")]:
        ref=sid+"/1"
        story.append(context(sid),ref,quote,"好的。")
        story.extract(sid,[creation(ref,quote,"agreement",quote,[attribute],entities=[attribute[-1]],
                  agreement_mode="standing",rule_action=quote,applicable_topics=topics,topics=topics,importance=.8)])
        job=story.job("profile",profile_kind="standing",source_refs=[ref])
        record=json.loads(job["messages"][-1]["content"])["standing"][0]
        story.complete(job,{"fields":{"text":quote,"scope":scope,"topics":topics,"memory_ids":[record["id"]]},"evidence_refs":[ref]})
    story.append(context("slow"),"slow/1","我把一本练习册放在桌面上。","好的。")
    return story,story.job("extract",source_session_id="slow")

def seed_archive(data):
    sys.path.insert(0,str(ROOT))
    from persona_memory.app.service import Service
    from persona_memory.app.demo import context
    (data).mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,PYTHONPATH=str(ROOT),PYTHONUTF8="1")
    subprocess.run([sys.executable,str(HERE.parent/"isolation/integration_fixture.py"),"seed",str(data/"memory.sqlite3")],
                   check=True,env=env,cwd=ROOT)
    with Service(data/"memory.sqlite3",data/"roles") as service:
        response=service.handle({"type":"request","contract":"1.0","request_id":"seed","method":"turn.append",
            "context":context("s007"),"payload":{"op_id":"seed-turn","user_event_ref":"s007/124",
                "user_text":"我上周二在松桥面馆吃饭，汤太咸。","assistant_event_ref":"s007/125",
                "assistant_text":"汤的味道重了。","completed_at":"2026-12-01T10:00:00+08:00"}})
        assert response["ok"],response

def run(real, output, scenario=False, revoke=False, deep=False, automatic=False):
    exe = shutil.which("dsh.cmd") or shutil.which("dsh")
    if not exe:
        raise RuntimeError("没有找到已安装的 DSH")
    with tempfile.TemporaryDirectory(prefix="dsh-persona-t07-") as tmp:
        tmp=Path(tmp)
        studio=tmp/"clean-workspace"; studio.mkdir()
        captures=[]; started=time.perf_counter()
        statement="我在松桥面馆吃了清汤面。"
        if automatic:
            sys.path.insert(0,str(ROOT))
            from persona_memory.app.demo import creation
        class Route(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers["content-length"])))
                captures.append({"body":data,"arrival_ms":round((time.perf_counter()-started)*1000,2),
                    "session_id":self.headers.get("x-deepseek-harness-session-id")})
                if not self.path.endswith("/messages"):
                    self.send_error(404);return
                rendered=json.dumps(data.get("messages",[]),ensure_ascii=False)
                independent=not any(t.get("name")=="persona_query" for t in data.get("tools",[]))
                scoped_recall=independent and "准予公开的句子" in json.dumps(data,ensure_ascii=False)
                is_egg = "本场彩蛋" in json.dumps(data,ensure_ascii=False)
                worker_input = {}
                if independent:
                    for message in data.get("messages",[]):
                        if message.get("role") != "user": continue
                        content = message.get("content")
                        blocks = [{"text":content}] if isinstance(content,str) else content or []
                        for block in blocks:
                            try: decoded = json.loads(block.get("text",""))
                            except (ValueError, TypeError): continue
                            if isinstance(decoded,dict) and ("writable" in decoded or "sources" in decoded):
                                worker_input = decoded
                                break
                        if worker_input: break
                is_worker = bool(worker_input)
                use_tool = not is_worker and not is_egg and any(t.get("name")=="persona_query" for t in data.get("tools",[])) and self.server.force_tool and not any(
                    x.get("type")=="tool_result" for m in data.get("messages",[]) for x in m.get("content",[]) if isinstance(x,dict))
                reply="用手算例子解释。" if "手算" in rendered else "已收到。"
                if is_worker:
                    reply='{"proposals":[]}'
                    if automatic:
                        proposals = [creation(row["ref"], statement, "event", statement, [],
                                     topics=["饮食"],entities=["松桥面馆"]) for row in worker_input.get("writable",[])
                                     if statement in row.get("text","")]
                        reply=json.dumps({"proposals":proposals},ensure_ascii=False)
                    sources = worker_input.get("sources",[])
                    if sources and sources[0]["ref"].startswith("initial-"):
                        reply=json.dumps({"fields":{"text":sources[0]["text"],"directions":[]},
                                          "evidence_refs":[sources[0]["ref"]]},ensure_ascii=False)
                    elif sources:
                        reply='{"fields":{},"evidence_refs":[]}'
                if is_egg: reply="合成彩蛋里看见蓝树叶。"
                if scoped_recall or (not independent and "那家店叫松桥面馆。" in rendered):reply="那家店叫松桥面馆。"
                if revoke and not is_worker and "小松" in rendered: reply="小松，"+reply
                payload=sse(reply,use_tool)
                self.send_response(200); self.send_header("Content-Type","text/event-stream")
                self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)
        server=ThreadingHTTPServer(("127.0.0.1",0),Route); server.force_tool=True
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        project=ROOT if real else tmp/"fixture"
        if not real:
            (project/"persona_memory/retrieval").mkdir(parents=True)
            shutil.copy(ROOT/"persona_memory/retrieval/topics.json",project/"persona_memory/retrieval/topics.json")
            shutil.copy(HERE/"service_fixture.py",project/"persona_memory/__main__.py")
        patch=tmp/"overlay.yml"
        layers=["- id: llm-deepseek","  config:",
            "    baseURL: http://127.0.0.1:"+str(server.server_port)+"/anthropic",
            "    apiKeyEnv: DSH_PERSONA_FIXTURE_UNUSED_KEY",
            "- id: llm-deepseek-account","  disabled: true",
            "- id: session-title-llm","  disabled: true",
            "- insert:","    - id: persona-memory","      name: "+json.dumps(str(DSH/"dist/index.js").replace("\\","/"),ensure_ascii=False)]
        if scenario: layers+=["    - id: synthetic-ui-commands","      name: "+json.dumps((HERE/"command-driver.mjs").as_posix(),ensure_ascii=False)]
        patch.write_text("\n".join(layers),encoding="utf8")
        env=dict(os.environ,DSH_HOME=str(tmp/"dsh-home"),DSH_PERSONA_FIXTURE_UNUSED_KEY="synthetic-test-local",
            PERSONA_MEMORY_PROJECT=str(project),PERSONA_MEMORY_DATA=str(tmp/"memory"),PERSONA_MEMORY_PYTHON=sys.executable,
            PYTHONIOENCODING="utf-8",PERSONA_TEST_LOG=str(tmp/"rpc.jsonl"),PERSONA_TEST_STEPS=str(tmp/"steps.jsonl"),PYTHONPATH="")
        env["NO_PROXY"]="127.0.0.1,localhost"
        if os.name=="nt" and Path(exe).suffix.lower()==".cmd":
            install=Path(exe).resolve().parents[4]
            entry=install/"resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
            cmd=[str(install/"DeepSeek Harness.exe"),"--expose-internals",str(entry)]
            env["ELECTRON_RUN_AS_NODE"]="1"
        else:
            cmd=[exe]
        cmd+=["headless","--patch",str(patch),"--json"]
        turns=[];late_result=None
        try:
            if real and scenario:
                draft = tmp/"memory"/"roles"/"角色资料"/"role-a"/"人设"/"初始设定"/"初始人设.md"
                draft.parent.mkdir(parents=True)
                draft.write_text("我是一名虚构的书店店员。",encoding="utf8")
            if revoke: story,late=seed_standing(tmp/"memory")
            prompts=["红黑树怎么旋转","以后别叫我那个昵称。","你好。","你好。"] if revoke else ["红黑树怎么旋转"]
            if automatic:
                prompts=[statement]
            if deep:
                seed_archive(tmp/"memory")
                prompts=["那家店叫什么？","请深度回忆「松桥面馆」那件事，那家店叫什么？","换个话题，聊聊画画。"]
            for index,question in enumerate(prompts):
                if revoke and index==3: late_result=story.complete(late,{"proposals":[]},error="conflict")
                start=len(captures)
                proc=subprocess.run(cmd+[question],cwd=studio,env=env,stdin=subprocess.DEVNULL,capture_output=True,encoding="utf8",errors="replace",timeout=75)
                ev=[json.loads(l) for l in proc.stdout.splitlines() if l.startswith("{")]
                turns.append({"question":question,"answer":next((e.get("text") for e in ev if e["type"]=="final"),None),"requests":[start,len(captures)]})
                if proc.returncode: break
            if revoke: story.service.close()
        finally:
            server.shutdown();server.server_close()
        stdout=proc.stdout.strip()
        events=[json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
        rpc_path=tmp/"rpc.jsonl"
        rpc=[json.loads(l) for l in rpc_path.read_text(encoding="utf8").splitlines()] if rpc_path.exists() else []
        tool_names={t.get("name") for c in captures for t in c["body"].get("tools",[])}
        positives=[x for c in captures for x in c["body"].get("dsh_session_log",{}).get("events",[]) if x["type"]=="tool/result"]
        report={"version":subprocess.check_output([exe,"--version"],text=True).strip(),"mode":"local SQLite" if real else "synthetic Python RPC",
            "model":"synthetic loopback SSE", "exit_code":proc.returncode,"request_count":len(captures),
            "tools":sorted(tool_names),"log_tool_result_positive":len(positives),"rpc_methods":[q["method"] for q in rpc],
            "elapsed_ms":round((time.perf_counter()-started)*1000,1),"events":events,"requests":captures}
        sf=tmp/"steps.jsonl"
        if scenario:
            report["commands"]=[json.loads(l) for l in sf.read_text(encoding="utf8").splitlines()] if sf.exists() else []
            print(proc.stderr[-1400:])
            if real and proc.returncode == 0:
                manual=[row["out"] for row in report["commands"] if row["kind"]=="manual"]
                assert manual and all(row["kind"]=="success" for row in manual), report["commands"]
                published=draft.parent.parent/"当前版本"/"短人设.md"
                assert "我是一名虚构的书店店员。" in published.read_text(encoding="utf8")
        if revoke:
            report.update(turns=turns,late_result=late_result)
            assert len(turns)==4 and "小松" in (turns[0]["answer"] or "") and "手算" in turns[0]["answer"], turns
            for turn in turns[2:]:
                a,b=turn["requests"]
                assert b>a and "小松" not in json.dumps(captures[a:b],ensure_ascii=False) and "小松" not in turn["answer"]
        if deep:
            marker="PRIVATE_ARCHIVE_MARKER_F7C2"
            private=[q for q in captures if marker in json.dumps(q["body"],ensure_ascii=False)]
            main=[q for q in captures if q["body"].get("tools")]
            report.update(turns=turns,private_positive=len(private),main_private=sum(marker in json.dumps(q["body"]) for q in main))
            assert len(private)==1 and not report["main_private"] and turns[1]["answer"]=="那家店叫松桥面馆。",turns
        if automatic:
            from persona_memory.app import Service
            with Service(tmp/"memory/memory.sqlite3",tmp/"memory/roles") as service:
                memories=list(service.store.records({"role_id":"role-a"},"memories").values())
                stored=[m for m in memories if m.get("body")==statement]
                assert len(stored)==1, (len(stored), proc.stderr[-1200:], len(captures))
                assert stored[0]["source"]["project_name"]==studio.name
                report["automatic"]={"source_project":studio.name,"session_attributed":bool(stored[0]["source"]["session_id"]),
                                     "matching_memories":len(stored)}
        if output: output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps({k:v for k,v in report.items() if k not in ("requests","events")},ensure_ascii=False))
        if proc.returncode or len(captures)<2 or not positives or (not real and "turn.append" not in report["rpc_methods"]):
            print(stdout[-1800:]);print(proc.stderr[-2600:]);raise RuntimeError("桌面宿主验收未通过")
        return report

if __name__=="__main__":
    args=argparse.ArgumentParser()
    args.add_argument("--real-service",action="store_true")
    args.add_argument("--commands",action="store_true")
    args.add_argument("--revoke",action="store_true")
    args.add_argument("--deep",action="store_true")
    args.add_argument("--auto",action="store_true",help="verify that a finished turn is extracted without a command")
    args.add_argument("--output",type=Path)
    args=args.parse_args()
    run(args.real_service or args.auto,args.output,args.commands,args.revoke,args.deep,args.auto)

