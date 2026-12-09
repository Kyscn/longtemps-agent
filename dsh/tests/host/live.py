"""Exercise the selected DSH account provider on fictional data in an isolated profile."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]

def pluginentry(id,path):
    return ["    - id: "+id,"      name: "+json.dumps(path.as_posix(),ensure_ascii=False)]

def cli():
    exe=Path(shutil.which("dsh.cmd") or shutil.which("dsh") or "")
    if os.name=="nt" and exe.suffix==".cmd":
        app=exe.resolve().parents[4]
        return [str(app/"DeepSeek Harness.exe"),"--expose-internals",
                str(app/"resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js")]
    return [str(exe)]

def seed_library(root):
    sys.path.insert(0,str(ROOT))
    from datetime import datetime
    from persona_memory.app.service import Service
    from persona_memory.app.demo import context
    with Service(root/"memory.sqlite3",root/"roles") as service:
        def rpc(method,c,p):
            value=service.handle({"type":"request","contract":"1.0","request_id":"fiction","method":method,"context":c,"payload":p})
            assert value["ok"],(method,value.get("error"))
            return value["result"]
        worker=context("local-worker",origin="worker")
        rpc("job.prepare",worker,{"purpose":"profile"})
        text="我叫云岚，是一名旧书装帧师，收藏剧场票根。"
        (root/"roles/角色资料/role-a/人设/初始设定/初始人设.md").write_text(text,encoding="utf8")
        job=rpc("job.prepare",worker,{"purpose":"profile"})["job"]
        rpc("job.complete",worker,{"job_id":job["job_id"],"op_id":"seed-profile","output":{
            "fields":{"text":text,"directions":[]},"evidence_refs":job["source_refs"]}})
        c=dict(context("fiction-west"),project_id="橙湾",project_name="橙湾")
        rpc("turn.append",c,{"op_id":"seed-utterance","user_event_ref":"west/speech","user_text":"我把紫色票根放进了铁盒。",
             "assistant_event_ref":"west/reply","assistant_text":"等看戏时再一起翻。","completed_at":datetime.now().astimezone().isoformat()})
        rpc("maintenance.run",worker,{"reason":"manual"})


def live(output,withdraw=False,librarian=False):
    with tempfile.TemporaryDirectory(prefix="persona-live-dsh-") as d:
        tmp=Path(d); work=tmp/"fiction";work.mkdir()
        configured=Path(os.environ.get("PERSONA_CONFIGURED_DSH_HOME",Path.home()/".dsh"))
        patch=tmp/"live.yml"
        # DSH owns account authentication. No credential value enters the test or report.
        layers=["- id: credentials","  disabled: false","  config:",
            "    path: "+json.dumps((configured/".credentials.yaml").as_posix(),ensure_ascii=False),
            "- id: authorization","  disabled: false","- id: deepseek-account","  disabled: false",
            "- id: agent-default-model","  config:","    provider: deepseek-account","    model: deepseek-flash",
            "- id: session-log-deepseek","  config:","    enabled: false",
            "- id: session-title-llm","  disabled: true","- id: agent-instructions","  disabled: true",
            "- id: llm-retry","  disabled: true","- insert:",*pluginentry("persona-memory",ROOT/"dsh/dist/index.js")]
        if not withdraw:layers+=pluginentry("synthetic-ui-commands",HERE/"command-driver.mjs")
        layers+=pluginentry("synthetic-wire-metrics",HERE/"live-metrics.mjs")
        patch.write_text("\n".join(layers),encoding="utf8")
        met=tmp/"metrics.jsonl";steps=tmp/"steps.jsonl";wire=tmp/"wire.jsonl"
        env=dict(os.environ,ELECTRON_RUN_AS_NODE="1",DSH_HOME=str(tmp/"host"),PYTHONPATH="",
            PERSONA_MEMORY_PROJECT=str(ROOT),PERSONA_MEMORY_DATA=str(tmp/"role-data"),
            PERSONA_MEMORY_PYTHON=sys.executable,PERSONA_MEMORY_METRICS=str(met),PERSONA_TEST_STEPS=str(steps),PERSONA_TEST_WIRE=str(wire))
        task="我上周二在松桥面馆吃饭，汤太咸。"
        if librarian:
            env["PERSONA_TEST_LIBRARY"]="1"
            seed_library(tmp/"role-data")
            task="你好。"
        cmd=cli()+["headless","--patch",str(patch),"--json"]
        turns=[];late_result=None
        if withdraw:
            from desktop import seed_standing
            story,late=seed_standing(tmp/"role-data")
        try:
            prompts=["红黑树怎么旋转？","以后别叫我那个昵称。","你好。","你好。"] if withdraw else [task]
            for i,question in enumerate(prompts):
                if withdraw and i==3:late_result=story.complete(late,{"proposals":[]},error="conflict")
                start=len(wire.read_text().splitlines()) if wire.exists() else 0
                proc=subprocess.run(cmd+[question],cwd=work,env=env,stdin=subprocess.DEVNULL,capture_output=True,encoding="utf8",errors="replace",timeout=210)
                ev=[json.loads(l) for l in proc.stdout.splitlines() if l.startswith("{")]
                turns.append({"question":question,"result":[e for e in ev if e["type"]=="final"],
                    "wire":[json.loads(l) for l in wire.read_text(encoding="utf8").splitlines()[start:]] if wire.exists() else [],
                    "usage":[e["usage"] for e in ev if e.get("usage")]})
                if proc.returncode:break
        finally:
            if withdraw:story.service.close()
        msgs=[json.loads(l) for l in proc.stdout.splitlines() if l.startswith("{")]
        report={"provider":"deepseek-account","model":"deepseek-flash","returncode":proc.returncode,
            "synthetic_question":task,"main_result":[e for e in msgs if e.get("type")=="final"],
            "main_usage":[e.get("usage") for e in msgs if e.get("usage")],
            "independent_calls":[json.loads(l) for l in met.read_text(encoding="utf8").splitlines()] if met.exists() else [],
            "commands":[json.loads(l) for l in steps.read_text(encoding="utf8").splitlines()] if steps.exists() else []}
        sys.path.insert(0,str(ROOT))
        from persona_memory.store.api import open_store
        if (tmp/"role-data/memory.sqlite3").exists():
            db=open_store(str(tmp/"role-data/memory.sqlite3"))
            try:
                c={"role_id":"role-a","origin":"worker"}
                report["committed_memories"]=[{"id":m["memory_id"],"body":m["body"]} for m in db.records(c,"memories").values()]
                report["saved_egg_turns"]=len(db.records(c,"egg_turns"))
            finally:db.close()
        if withdraw:report.update(turns=turns,late_job=late_result)
        if proc.returncode:report["error_summary"]=(proc.stderr or proc.stdout)[-1300:]
        if librarian:
            received={r["kind"]:r["out"] for r in report["commands"] if r["kind"].startswith("library-")}
            print(json.dumps(received,ensure_ascii=False))
            for key,words in (("name",("馆员",)),("character",("旧书","装帧","收藏","票根")),("conversation",("铁盒",))):
                row=received.get("library-"+key,{})
                assert row.get("kind")=="success" and any(w in row.get("text","") for w in words),key
                assert not any(w in row["text"] for w in ("library_request","published_persona","library_user","没找到可核对的人设")),(key,row)
        else:
            print(json.dumps(report,ensure_ascii=False))
        if output:output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")
        return proc.returncode

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",type=Path);p.add_argument("--withdraw",action="store_true")
    p.add_argument("--librarian",action="store_true");args=p.parse_args()
    raise SystemExit(live(args.output,args.withdraw,args.librarian))
