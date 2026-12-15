"""Exercise the installed DSH Web UI and the packaged browser component on a temporary profile."""
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from live import cli
from desktop import sse


HERE = Path(__file__).resolve().parent
DSH = HERE.parents[1]
sys.path.insert(0,str(DSH))
from package_plugin import runtime_files


def local_model(root):
    calls=[]
    target=root/"panel-read.txt"
    witness="PANEL_PROOF_92C1"
    target.write_text(witness,encoding="utf8")
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            if not self.path.endswith("/messages"):
                self.send_error(404);return
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            names={t["name"] for t in body.get("tools",[])}
            blocks=[b for m in body.get("messages",[]) for b in m["content"] if isinstance(b,dict)]
            serialized=json.dumps(blocks,ensure_ascii=False)
            session=self.headers.get("x-deepseek-harness-session-id")
            reply={"proposals":[]}
            for block in blocks:
                try: job=json.loads(block.get("text",""))
                except (TypeError,ValueError): continue
                if isinstance(job,dict) and job.get("sources"):
                    source=job["sources"][0]
                    if source["ref"].startswith("initial-"):
                        reply={"fields":{"text":source["text"],"directions":[]},"evidence_refs":[source["ref"]]}
                        calls.append(("publish",session))
                if isinstance(job,dict) and "本轮观察" in job:
                    observed=job["本轮观察"]
                    if "贬低" in observed:
                        trait="遇到批评会反复琢磨"
                        assert trait in job["角色"]
                        reply={"response":"replace","feelings":[
                            {"cue":"贬低","label":"委屈","intensity":2,"persona_pace":"较慢","persona_quote":trait},
                            {"cue":"贬低","label":"不安","intensity":3}]}
                    elif "安抚" in observed:
                        reply={"response":"replace","feelings":[{"cue":"安抚","label":"安心","intensity":1}]}
                    else:
                        reply={"response":"hold"}
                if isinstance(job,dict) and "本轮公开回复摘录" in job:
                    assert not names
                    calls.append(("mood-review",session))
                    reply={"response":"hold"}
            body_text=json.dumps(body,ensure_ascii=False)
            assert not re.search(r'"(?:input_audio|audio|audio_url)"\s*:|UklGR[A-Za-z0-9+/]{32}',body_text)
            if "本场彩蛋" in json.dumps(body.get("system",[]),ensure_ascii=False):
                private=["EGG_ONLY_RELAY","EGG_ONLY_CRANE","EGG_ONLY_FLUTE"]
                answers=["我收到了口信。","我看到了纸鹤。","我听到了竹笛。"]
                assert not names and not body.get("dsh_session_log")
                current=blocks[-1].get("text","")
                if "角色设定怎么样" in current:
                    assert "《当前角色设定》" in serialized and "第二座虚构灯塔" in serialized
                    calls.append(("librarian-profile",session));out=sse("云帆守着第二座虚构灯塔。")
                elif "聊了什么" in current:
                    supplied=" ".join(b.get("text","") for b in blocks)
                    assert "《主线实录》" in supplied and "前台角色" in supplied and "蓝票在信封里" in supplied,supplied[-2700:]
                    calls.append(("librarian-turns",session));out=sse("你说过「给馆员的蓝票在信封里。」")
                else:
                    assert "PANEL_CHAT" not in body_text
                    index=next(i for i,marker in enumerate(private) if marker in current)
                    calls.append(("egg",session));out=sse(answers[index])
            elif any(marker in body_text for marker in ["EGG_ONLY_","我听到了竹笛。","我收到了口信。"]):
                calls.append(("leak",session));out=sse("意外出现了彩蛋台词。")
            elif names and "PANEL_MEDIA" in serialized:
                calls.append(("media",session));out=sse("已接收虚构验收清单。")
            elif names and "PANEL_AFTER_EGG" in serialized:
                calls.append(("after-egg",session));out=sse("普通聊天已恢复。")
            elif names and "给馆员的蓝票在信封里" in serialized:
                calls.append(("librarian-seed",session));out=sse("蓝票记下了。")
            elif names and "PANEL_OLD_CHECK" in serialized:
                if "read" not in names or "persona_action" in names:
                    out=sse("常规工具未正确恢复。")
                elif any(b.get("type")=="tool_result" and witness in json.dumps(b) for b in blocks):
                    calls.append(("read",session));out=sse("临时文件读取验证成功。")
                elif any(b.get("type")=="tool_result" for b in blocks):
                    out=sse("临时文件未读取成功。")
                else:
                    calls.append(("requested-read",session));out=sse("",True,tool_name="read",arguments={"file_path":str(target)})
            elif names:
                calls.append(("chat",session));out=sse("临时会话已建立。")
            else: out=sse(json.dumps(reply,ensure_ascii=False))
            self.send_response(200);self.send_header("Content-Type","text/event-stream")
            self.send_header("Content-Length",str(len(out)));self.end_headers();self.wfile.write(out)
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server,calls


def run():
    with tempfile.TemporaryDirectory(prefix="persona-panel-browser-") as directory:
        root=Path(directory)
        env={**os.environ, "DSH_HOME":str(root/"host"), "ELECTRON_RUN_AS_NODE":"1",
             "PERSONA_MEMORY_DATA":str(root/"data"), "PERSONA_MEMORY_PYTHON":sys.executable}
        for key in ("DEEPSEEK_API_KEY","PERSONA_MEMORY_PROJECT","PERSONA_MEMORY_METRICS"):
            env.pop(key,None)
        cmd=cli()+["web"]
        subprocess.run(cmd+["--help"],cwd=root,env=env,stdout=subprocess.DEVNULL,check=True)
        profile=root/"host/profiles/web"
        pkg,files=runtime_files()
        install=profile/"node_modules"/pkg["name"]
        for path,body in files.items():
            target=install/path
            target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(body)
        descriptor=profile/"package.json"
        manifest=json.loads(descriptor.read_text(encoding="utf8"))
        manifest["dsh"]["profile"]["bundles"].append(pkg["name"])
        manifest["dependencies"][pkg["name"]]=pkg["version"]
        descriptor.write_text(json.dumps(manifest),encoding="utf8")
        model,calls=local_model(root)
        env.update({"DSH_PERSONA_FIXTURE_UNUSED_KEY":"synthetic-local","NO_PROXY":"127.0.0.1,localhost"})
        overlay=root/"local-model.yml"
        overlay.write_text(json.dumps([
            {"id":"llm-deepseek","config":{"baseURL":f"http://127.0.0.1:{model.server_port}/anthropic","apiKeyEnv":"DSH_PERSONA_FIXTURE_UNUSED_KEY"}},
            {"id":"llm-deepseek-account","disabled":True},
            {"id":"agent-default-model","config":{"provider":"deepseek-official","model":"deepseek-flash"}},
            {"id":"session-title-llm","disabled":True},
        ]),encoding="utf8")
        source=root/"source.md"
        source.write_text("我叫云帆，守着虚构灯塔。",encoding="utf8")
        with wave.open(str(root/"虚构集市.wav"),"wb") as audio:
            audio.setparams((1,2,16000,0,"NONE","not compressed"))
            audio.writeframes(bytes(3200))
        (root/"虚构集市.srt").write_text("1\n00:00:00,000 --> 00:00:00,100\n摊主穿着蓝雨衣。",encoding="utf8")
        (root/"虚构集市.txt").write_text("街口立着一把绯红色雨伞。",encoding="utf8")
        with socket.socket() as ports:
            ports.bind(("127.0.0.1",0))
            port=ports.getsockname()[1]
        url=f"http://127.0.0.1:{port}/"
        log=root/"host.log"
        with log.open("wb") as out:
            server=subprocess.Popen(cmd+["--patch",str(overlay),"--host","127.0.0.1","--port",str(port),"--no-open"],
                cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT)
            try:
                deadline=time.monotonic()+55
                while time.monotonic()<deadline and server.poll() is None:
                    if url in log.read_text(encoding="utf8",errors="replace"):
                        break
                    time.sleep(.3)
                else:
                    raise RuntimeError(f"temporary DSH did not start (exit {server.poll()})")
                browser_env=env.copy()
                browser_env.pop("ELECTRON_RUN_AS_NODE",None)
                launch=re.search(re.escape(url)+r"\?token=([^\s]+)",log.read_text(encoding="utf8",errors="replace"))
                if launch:
                    browser_env["PERSONA_TEST_DSH_BOOTSTRAP"]=launch[1]
                try:
                    subprocess.run(["node",str(HERE/"panel-browser.mjs"),url,str(source)],cwd=root,env=browser_env,check=True,timeout=120)
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
                    print("Local fixture requests:",[kind for kind,_ in calls],file=sys.stderr)
                    lines=log.read_text(encoding="utf8",errors="replace").splitlines()
                    print("\n".join(line for line in lines[-35:] if "token=" not in line),file=sys.stderr)
                    raise
                if env.get("PERSONA_TEST_ROLES_ONLY")=="1":
                    return
                import sqlite3
                from contextlib import closing
                with closing(sqlite3.connect((root/"data/memory.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
                    assert db.execute("SELECT 1 FROM active_docs WHERE json_extract(value,'$.attachment.name')='虚构集市.txt'"
                                      " AND instr(value,'绯红色雨伞')>0").fetchone()
                    saved=list((root/"data/roles/角色资料/role-a/长期记忆/附件").rglob("虚构集市.txt"))
                    assert len(saved)==1 and "绯红色雨伞" in saved[0].read_text(encoding="utf8")
                    voice=db.execute("SELECT value FROM active_docs WHERE json_extract(value,'$.attachment.name')='虚构集市.wav'").fetchone()
                    assert voice and "同次上传字幕" in voice[0] and "蓝雨衣" in voice[0]
                    audio_copy=next((root/"data/roles/角色资料/role-a/长期记忆/附件").rglob("虚构集市.wav"))
                    assert audio_copy.read_bytes()==(root/"虚构集市.wav").read_bytes()
                if env.get("PERSONA_TEST_MEDIA_ONLY")=="1":
                    print("DSH Web upload passed; verified role copy, database and searchable document text.")
                    return
                assert calls[0][0]=="publish",calls
                chats=[sid for kind,sid in calls if kind=="chat"]
                assert chats and any(kind=="read" and sid==chats[0] for kind,sid in calls),calls
                egg_ids=[sid for kind,sid in calls if kind=="egg"]
                assert len(egg_ids)==3 and len(set(egg_ids))==3 and chats[0] not in egg_ids,calls
                assert ("after-egg",chats[0]) in calls and not any(kind=="leak" for kind,_ in calls),calls
                with closing(sqlite3.connect((root/"data/memory.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
                    assert db.execute("SELECT count(*) FROM heads WHERE collection='egg_turns'").fetchone()[0]==6
                    assert {kind for kind,_ in calls}>={"librarian-profile","librarian-turns"}
                    assert not db.execute("SELECT 1 FROM versions WHERE collection IN ('turns','evidence','memories') AND value LIKE '%EGG_ONLY_%' LIMIT 1").fetchone()
            finally:
                server.terminate()
                try: server.wait(timeout=8)
                except subprocess.TimeoutExpired: server.kill();server.wait()
                model.shutdown();model.server_close()


if __name__=="__main__":
    run()
