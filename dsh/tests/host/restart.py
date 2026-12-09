"""A real DSH process leaves a round pending. The next Web host must finish it without user input."""
import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

from desktop import sse
from live import cli
from panel_desktop import runtime_files

PROJECT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(PROJECT))
from persona_memory.app.demo import creation

OWNER="苔桥展厅插件验收"
FACT=OWNER+"的编号定为「0846」。"


def model():
    class Simulated(BaseHTTPRequestHandler):
        def log_message(self,*_): pass
        def do_POST(self):
            packet=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            answer="我记下了。"
            for msg in packet.get("messages",[]):
                blocks=msg.get("content",[])
                for b in ([{"text":blocks}] if isinstance(blocks,str) else blocks):
                    try: fields=json.loads(b.get("text",""))
                    except (ValueError,TypeError): continue
                    if not isinstance(fields,dict): continue
                    if "writable" in fields:
                        proposals=[creation(r["ref"],FACT,"fact",FACT,[(OWNER,"acceptance_number","0846")],entities=[OWNER])
                                   for r in fields["writable"] if r["text"]==FACT]
                        if proposals: self.server.attempts+=1
                        answer=json.dumps({"proposals":proposals} if self.server.ready else {"fixture":"offline"},ensure_ascii=False)
                    elif "sources" in fields: answer='{"fields":{},"evidence_refs":[]}'
            response=sse(answer)
            self.send_response(200);self.send_header("Content-Type","text/event-stream")
            self.send_header("Content-Length",str(len(response)));self.end_headers();self.wfile.write(response)
    server=ThreadingHTTPServer(("127.0.0.1",0),Simulated)
    server.attempts=0
    server.ready=False
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server


def run(live=False):
    with tempfile.TemporaryDirectory(prefix="dsh-restart-check-") as tmp:
        root=Path(tmp)
        first,second=root/"纸鸢",root/"夜航"
        first.mkdir();second.mkdir()
        directory=root/"data"
        pkg,files=runtime_files()
        install=root/"plugin"
        for name,body in files.items():
            file=install/name
            file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(body)
        fixture=model()
        env={**os.environ,"DSH_HOME":str(root/"dsh"),"PERSONA_MEMORY_DATA":str(directory),
             "PERSONA_MEMORY_PYTHON":sys.executable,"ELECTRON_RUN_AS_NODE":"1","NO_PROXY":"127.0.0.1,localhost",
             "DSH_PERSONA_FIXTURE_UNUSED_KEY":"synthetic-local"}
        for key in ("DEEPSEEK_API_KEY","PERSONA_MEMORY_PROJECT","PERSONA_MEMORY_METRICS"): env.pop(key,None)
        patch=root/"fixture.json"
        common=[{"id":"session-title-llm","disabled":True},{"id":"session-log-deepseek","config":{"enabled":False}},
                {"id":"agent-instructions","disabled":True},{"id":"llm-retry","disabled":True},
                {"insert":[{"id":"restart-fixture","name":(install/"dist/index.js").as_posix(),"config":{"recoveryDelayMs":400}}]}]
        patch.write_text(json.dumps(common+[
            {"id":"llm-deepseek","config":{"baseURL":f"http://127.0.0.1:{fixture.server_port}/anthropic","apiKeyEnv":"DSH_PERSONA_FIXTURE_UNUSED_KEY"}},
            {"id":"llm-deepseek-account","disabled":True},{"id":"agent-default-model","config":{"provider":"deepseek-official","model":"deepseek-flash"}}]),encoding="utf8")
        def ask(cwd,text):
            proc=subprocess.run(cli()+["headless","--patch",str(patch),"--json",text],cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                                capture_output=True,encoding="utf8",errors="replace",timeout=110,check=True)
            return next(e.get("text","") for line in proc.stdout.splitlines() if line.startswith("{")
                        and (e:=json.loads(line)).get("type")=="final")
        dbfile=directory/"memory.sqlite3"
        def sql(statement):
            with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True)) as db:
                return db.execute(statement).fetchone()[0]
        try:
            ask(first,FACT)
            assert fixture.attempts and sql("SELECT count(*) FROM heads WHERE collection='turns'")==1
            assert sql("SELECT count(*) FROM active_docs")==0
            print("First DSH closed with a completed public turn and unfinished extraction.",flush=True)
            fixture.ready=True
            boot=patch
            if live:
                boot=root/"account.json"
                credential_dir=Path(os.environ.get("PERSONA_CONFIGURED_DSH_HOME",Path.home()/".dsh"))
                boot.write_text(json.dumps(common+[
                    {"id":"credentials","disabled":False,"config":{"path":(credential_dir/".credentials.yaml").as_posix()}},
                    {"id":"authorization","disabled":False},{"id":"deepseek-account","disabled":False},
                    {"id":"agent-default-model","config":{"provider":"deepseek-account","model":"deepseek-flash"}}]),encoding="utf8")
            with (root/"restart.log").open("wb") as log:
                child=subprocess.Popen(cli()+["web","--patch",str(boot),"--host","127.0.0.1","--port","0","--no-open"],
                                       cwd=first,env=env,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
                try:
                    deadline=time.monotonic()+(90 if live else 45)
                    area=directory/"roles/角色资料/role-a/长期记忆"
                    matches=[]
                    while time.monotonic()<deadline and child.poll() is None:
                        matches=[p for p in area.rglob("*.md") if p.parent.name=="事实" and "0846" in p.read_text(encoding="utf8")]
                        if matches: break
                        time.sleep(.25)
                    assert len(matches)==1,f"expected one exported fact, got {len(matches)}, host exit {child.poll()}, fixture attempts {fixture.attempts}"
                    assert "纸鸢" in matches[0].read_text(encoding="utf8")
                finally:
                    child.terminate()
                    try: child.wait(timeout=8)
                    except subprocess.TimeoutExpired: child.kill();child.wait()
            answer=ask(second,"苔桥展厅的验收编号是什么？只报编号。")
            assert answer.strip()=="0846",repr(answer)
            assert sql("SELECT count(*) FROM active_docs")==1
            print(f"Idle DSH resumed extraction with {'DeepSeek Flash' if live else 'local simulated model'}; one Markdown fact, original project, third DSH returned 0846 in another workspace.")
        finally:
            fixture.shutdown();fixture.server_close()

if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("--live",action="store_true")
    run(ap.parse_args().live)
