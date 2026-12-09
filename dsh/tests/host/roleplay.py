"""Test first-person replies with the installed DSH and a fictional character, in an isolated home."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from live import cli, HERE, ROOT


def publish(data):
    sys.path.insert(0, str(ROOT))
    from persona_memory.app import Service
    from persona_memory.workspaces import read_initial
    from persona_memory.workspaces.layout import INITIAL
    # The worker returns a valid verbatim excerpt but omits the character's name and occupation.
    # The heading and declaration use escaped Markdown like a file copied from a chat.
    excerpt = "镇上邻居遇到麻烦会来找我。我说话慢，喜欢先听别人讲完再开口。"
    manuscript = (r"\# 沈棠 · 钟表匠" + "\n" + r"\- 你是\*\*沈棠\*\*，在山腰开了一间钟表铺。" + "\n" + excerpt)
    workspace = data / "roles"
    read_initial(workspace, "role-a")
    (workspace / "角色资料" / "role-a" / INITIAL).write_text(manuscript, encoding="utf-8")
    with Service(data / "memory.sqlite3", workspace) as service:
        def call(method, payload):
            reply = service.handle({"type":"request", "contract":"1.0", "request_id":method, "method":method,
                "context":{"role_id":"role-a","session_id":"editor","turn_id":"publish","origin":"worker"},
                "payload":payload})
            assert reply["ok"], reply
            return reply["result"]
        job = call("job.prepare", {"purpose":"profile", "profile_kind":"initial"})["job"]
        call("job.complete", {"op_id":"publish-character", "job_id":job["job_id"],
             "output":{"fields":{"text":excerpt, "directions":[]}, "evidence_refs":job["source_refs"]}})
        call("maintenance.run", {"reason":"manual"})
        short = (workspace/"角色资料"/"role-a"/"人设"/"当前版本"/"短人设.md").read_text(encoding="utf-8")
        assert "沈棠" in short and "钟表匠" in short
        return {"worker_excerpt":excerpt, "published_profile":short.split("---\n",2)[2].strip()}


def run(output=None):
    configured = Path(os.environ.get("PERSONA_CONFIGURED_DSH_HOME", Path.home() / ".dsh"))
    with tempfile.TemporaryDirectory(prefix="roleplay-dsh-") as tmp:
        root = Path(tmp)
        wire = root / "wire.jsonl"
        env = {**os.environ, "DSH_HOME":str(root/"host"), "ELECTRON_RUN_AS_NODE":"1", "PYTHONPATH":"",
               "PERSONA_TEST_WIRE":str(wire)}
        data = root / "fictional-character"
        patch = [
            {"id":"credentials","disabled":False,"config":{"path":str(configured/".credentials.yaml"),"watch":False}},
            {"id":"authorization","disabled":False}, {"id":"deepseek-account","disabled":False},
            {"id":"agent-default-model","config":{"provider":"deepseek-account","model":"deepseek-flash"}},
            {"id":"system-prompt","config":{"personaPrefix":"You are a coding agent powered by the {{model}} model. You help the user customize DeepSeek Harness itself."}},
            *({"id":name,"disabled":True} for name in ("agent-instructions","session-log-deepseek","session-title-llm","llm-retry")),
            {"insert":[{"id":"persona-memory","name":(ROOT/"dsh/dist/index.js").as_posix(),
                        "config":{"projectRoot":ROOT.as_posix(),"dataDir":data.as_posix(),"python":sys.executable}},
                       {"id":"synthetic-wire","name":(HERE/"live-metrics.mjs").as_posix()}]}]
        overlay = root / "fixture.yml"
        overlay.write_text(json.dumps(patch,ensure_ascii=False),encoding="utf-8")
        work = root / "empty-project"
        work.mkdir()
        command = cli() + ["headless","--patch",str(overlay),"--json"]
        def ask(text, session=None):
            before = wire.read_text(encoding="utf-8").splitlines() if wire.exists() else []
            proc = subprocess.run(command + (["--session-id",session] if session else []) + [text],
                cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=150)
            events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
            final = next((e for e in events if e.get("type")=="final"), None)
            if proc.returncode or not final:
                raise RuntimeError(f"DSH synthetic test failed (exit {proc.returncode}): " +
                                   str([e.get("type") for e in events]))
            rows = [json.loads(line) for line in wire.read_text(encoding="utf-8").splitlines()[len(before):]]
            return {"session":final["sessionId"], "answer":final["text"], "main_requests":[r for r in rows if r["tool_names"]]}
        question = "你好啊，给我讲讲你自己吧"
        before = ask("你是什么助手？简单介绍一下自己。")
        publication = publish(data)
        resumed = ask(question, before["session"])
        fresh = ask(question)
        followup = ask("你平时怎么发现一座钟出了什么毛病？", fresh["session"])
        results = {"publication":publication, "before_publication":before, "existing_chat":resumed, "new_chat":fresh, "followup":followup}
        for label in ("existing_chat","new_chat"):
            print(label, results[label]["answer"][:260], flush=True)
        for row in (resumed,fresh):
            assert "沈棠" in row["answer"] and "我" in row["answer"] and any(
                term in row["answer"] for term in ("钟","修表","表匠","腕表","怀表","修手表")), row["answer"]
            assert not any(word in row["answer"].lower() for word in ("deepseek harness","lead","工作目录","编程助手","127.0.0.1"))
        assert before["main_requests"] and before["main_requests"][0]["stock_coder_in_system"]
        for turn in (resumed,fresh,followup):
            assert turn["main_requests"]
            for request in turn["main_requests"]:
                assert request["character_in_system"] and request["acting_direction_in_system"]
                assert not request["stock_coder_in_system"]
        assert "钟" in followup["answer"] and "工作目录" not in followup["answer"]
        if output:
            output.write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        return results


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--output",type=Path)
    dest = args.parse_args().output
    run(dest)
