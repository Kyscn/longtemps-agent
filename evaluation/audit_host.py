"""Capture the installed DSH normal headless entry with a seeded standing rule.

The HTTP endpoint is loopback-only and returns synthetic SSE. Every application
record, question, response, and credential placeholder belongs to this fixture.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading

from .audit_probes import ROOT, S, check, day
from .audit_service import CTX, append, commit, rpc

PROMPT = "红黑树怎么旋转？"
RULE = "以后讲算法时先给我一个纸牌排序的例子。"
EGG_LINE = "虚构彩蛋台词：珊瑚钟响了。"


def helper(name):
    path = ROOT/"dsh"/"tests"/"host"/(name+".py")
    spec = importlib.util.spec_from_file_location("t09_fixture_"+name,path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seed_rule(path):
    from persona_memory.store.api import open_store
    with open_store(path) as store:
        ref = "fixture/r1"
        ev = dict(S["trusted_context_example"],speaker="user",origin="main",ref=ref,text=RULE,at=day(0))
        topic = "算法与数据结构"
        memory = dict(S["memory"],memory_id="card-rule",kind="agreement",agreement_mode="standing",
            topics=[topic],applicable_topics=[topic],body=RULE,entities=[],source_refs=[ref],evidence_refs=[ref],
            source={"session_id":"fixture","ref":ref},attributes=[{"subject":"user","key":"rule_action","value":RULE,
                "polarity":"affirmed","evidence":ref}],score={"raw":90,"tier":"P0","display":90,"archive_candidate":False})
        commit(store,[("policies","current",S["policy"]),("evidence",ref,ev),("memories","card-rule",memory)])


def seed_scenario(path, scenario):
    from persona_memory.app import Service
    if scenario=="rule":
        seed_rule(path)
        return
    with Service(path,path.parent/"roles",clock=lambda:day(0)) as svc:
        if scenario in ("archive","journey"):
            src=S["evidence"][0]
            append(svc,src["ref"],src["text"])
            m=dict(S["memory"],storage="archived",archived_at=day(0),score=S["score_cases"][1],
                   body="一次虚构用餐记录 "+S["isolation"]["archive_only_canary"],evidence_refs=[src["ref"]])
            commit(svc.store,[("memories","m0072",m)],op="seed-archive")
            if scenario=="journey":
                commit(svc.store,[("subconscious","current",{"text":"你是虚构的纸鹤屋管理员。","kind":"profile","status":"current"})],
                       op="seed-egg-persona")
        else:
            append(svc,"nick-src","以后叫我小松。")
            attr=dict(S["memory"]["attributes"][0],key="nickname",value="小松",evidence="nick-src")
            m=dict(S["memory"],kind="agreement",agreement_mode="standing",memory_id="nick",topics=[],
                   body="使用小松这个昵称。",entities=["小松"],attributes=[attr],evidence_refs=["nick-src"],
                   score={"tier":"P0","display":93,"raw":93.0,"archive_candidate":False})
            e={"entry_id":"n1","text":m["body"],"scope":"every_turn","source_refs":["nick-src"],
               "memory_ids":["nick"],"memory_revisions":{"nick":1},"topics":[]}
            commit(svc.store,[("memories","nick",m),("profiles","current",{"entries":[e]})],op="seed-nick")


def run(scenario="rule", log_mode="on"):
    from persona_memory.app import Service
    desktop = helper("desktop")
    cli = helper("live").cli()
    captures = []
    runs = []
    phase = ""
    checks = {}
    class Route(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            captures.append({"body":body,"phase":phase,"session_id":self.headers.get("x-deepseek-harness-session-id")})
            messages = body["messages"]
            result = any(x.get("type")=="tool_result" for m in messages for x in m["content"] if isinstance(x,dict))
            tool = any(t.get("name")=="persona_query" for t in body.get("tools",[]))
            permitted = S["isolation"]["approved_answer"]
            prompt = json.dumps([body.get("system"),messages],ensure_ascii=False)
            reply = "收到虚构测试。"
            if S["isolation"]["archive_only_canary"] in prompt or permitted in prompt:
                reply = permitted
            elif "使用小松这个昵称" in prompt:
                reply = "小松，早上好。"
            if scenario=="journey" and not tool:
                if "published_subconscious" in prompt:
                    reply = EGG_LINE
                elif "proposals" in prompt and "scoped_archive" not in prompt:
                    reply = '{"proposals":[]}'
                elif "evidence_refs" in prompt and "scoped_archive" not in prompt:
                    reply = '{"fields":{},"evidence_refs":[]}'
            output = desktop.sse(reply,tool=scenario in ("rule","journey") and tool and not result)
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.send_header("Content-Length",str(len(output)))
            self.end_headers()
            self.wfile.write(output)
    with TemporaryDirectory() as folder:
        base = Path(folder)
        work = base/"empty-project"
        work.mkdir()
        database = base/"data"/"memory.sqlite3"
        seed_scenario(database,scenario)
        with ThreadingHTTPServer(("127.0.0.1",0),Route) as server:
            t = threading.Thread(target=server.serve_forever,daemon=True)
            t.start()
            try:
                overlay = base/"overlay.yml"
                layers = ["- id: llm-deepseek","  config:",
                    f"    baseURL: http://127.0.0.1:{server.server_port}/anthropic",
                    "    apiKeyEnv: T09_LOOPBACK_PLACEHOLDER","- id: llm-deepseek-account","  disabled: true",
                    "- id: session-log-deepseek","  config:","    enabled: "+("true" if log_mode=="on" else "false"),
                    "- id: agent-instructions","  disabled: true","- insert:","    - id: persona-memory",
                    "      name: "+json.dumps((ROOT/"dsh/dist/index.js").as_posix(),ensure_ascii=False)]
                if scenario=="journey":
                    layers += ["    - id: t09-synthetic-ui-commands","      name: "+
                        json.dumps((ROOT/"dsh/tests/host/command-driver.mjs").as_posix(),ensure_ascii=False)]
                overlay.write_text("\n".join(layers),encoding="utf-8")
                env = dict(os.environ,DSH_HOME=str(base/"host"),ELECTRON_RUN_AS_NODE="1",
                    T09_LOOPBACK_PLACEHOLDER="fiction-only",PERSONA_MEMORY_DATA=str(base/"data"),
                    PERSONA_MEMORY_PROJECT=str(ROOT),PERSONA_MEMORY_PYTHON=sys.executable,PYTHONPATH="",
                    PERSONA_TEST_STEPS=str(base/"steps.jsonl"),
                    NO_PROXY="127.0.0.1,localhost",PYTHONUTF8="1")
                prompts = {"rule":[("rule",PROMPT)],"archive":[("grant","请深度回忆「松桥面馆」那件事，那家店叫什么？"),
                    ("fresh","今天我们聊聊星座。")],"nickname":[("before","早上好。"),("withdraw",S["growth"]["revoke"]),
                    ("immediate","早上好。"),("after-stale","早上好。")],
                    "journey":[("start","请深度回忆「松桥面馆」那件事，那家店叫什么？"),("restart","今天看看云彩吧。")]}[scenario]
                worker = dict(CTX,origin="worker")
                for phase,utterance in prompts:
                    if phase in ("withdraw","after-stale"):
                        with Service(database, database.parent/"roles") as svc:
                            if phase=="withdraw":
                                # Ensure a writable turn not already consumed by the host's idle worker.
                                append(svc,"late-note","今天我折了一架纸鹤。")
                                held = rpc(svc,"job.prepare",worker,{"purpose":"extract"})["job"]
                                check("held job before withdrawal",bool(held),True)
                            else:
                                late = rpc(svc,"job.complete",worker,{"op_id":"late-release","job_id":held["job_id"],
                                    "output":{"proposals":[]}},False)
                                checks["late_reply"] = late
                    resume = (["--session-id",next(e for e in runs[0]["events"] if e["type"]=="final")["sessionId"]]
                              if phase=="restart" else [])
                    proc = subprocess.run(cli+["headless","--patch",str(overlay),"--json",*resume,utterance],cwd=work,
                        env=env,capture_output=True,stdin=subprocess.DEVNULL,encoding="utf-8",errors="replace",timeout=70)
                    events = [json.loads(s) for s in proc.stdout.splitlines() if s.startswith("{")]
                    runs.append({"phase":phase,"prompt":utterance,"exit_code":proc.returncode,"events":events})
                if scenario=="journey":
                    from persona_memory.store.api import open_store
                    with Service(database,database.parent/"roles") as svc:
                        checks["drain"]=rpc(svc,"maintenance.run",dict(CTX,origin="worker"),{"reason":"drain"})
                    with open_store(database) as store:
                        for collection in ("turns","evidence","profiles","batches","egg_turns"):
                            records = store.records(CTX,collection)
                            checks[collection] = {"count":len(records),"egg_rows":sum(
                                EGG_LINE in json.dumps(row,ensure_ascii=False) for row in records.values())}
                    checks["commands"]=[json.loads(s) for s in (base/"steps.jsonl").read_text(encoding="utf-8").splitlines()]
                    ws=base/"data"/"roles"/"角色资料"/CTX["role_id"]
                    checks["egg_files"]=[p.relative_to(ws).as_posix() for p in ws.rglob("*")
                                         if p.is_file() and EGG_LINE.encode() in p.read_bytes()]
            finally:
                server.shutdown()
                t.join()
    return {"boundary":"installed DSH -> production T07 plugin -> stdio Python service with temporary seeded SQLite"
            " -> official adapter -> synthetic loopback SSE", "prompt":PROMPT,"expected_rule":RULE,
            "scenario":scenario,"log_mode":log_mode,"checks":checks,"runs":runs,
            "exit_code":max(r["exit_code"] for r in runs),"requests":captures}


def inspect(report):
    check("normal DSH exit code",report["exit_code"],0)
    rows = []
    for r in report["requests"]:
        b = r["body"]
        if "persona_query" not in {t.get("name") for t in b.get("tools",[])}:
            continue
        messages = json.dumps(b["messages"],ensure_ascii=False)
        if PROMPT not in messages:
            continue
        system = json.dumps(b.get("system",[]),ensure_ascii=False)
        rows.append({"rule_instances_in_prompt":(system+messages).count(RULE),
                     "tool_called":any(x.get("name")=="persona_query" for m in b["messages"]
                                       for x in m["content"] if isinstance(x,dict)),
                     "has_topic":"算法与数据结构" in system+messages})
    check("host performed a tool round trip",any(r["tool_called"] for r in rows),True)
    check("topic visible in initial context",rows[0]["has_topic"],True)
    check("rule once in final prompt",rows[-1]["rule_instances_in_prompt"],1)
    return {"calls":rows,"capture":"交接/T09/gates-host.json","model_transport":"loopback fixture"}


def inspect_revoke(report):
    check("nickname host completed",report["exit_code"],0)
    check("held old task",report["checks"]["late_reply"].get("error",{}).get("code"),"conflict")
    summaries = {}
    for r in report["runs"]:
        phase=r["phase"]
        main=next(e for e in r["events"] if e["type"]=="final")
        session=main["sessionId"]
        rows=[c for c in report["requests"] if c["phase"]==phase and c["session_id"]==session]
        check("has final request "+phase,bool(rows),True)
        if phase!="withdraw":
            prompt = json.dumps([c["body"] for c in rows],ensure_ascii=False)
            check("nickname in all request fields "+phase,"小松" in prompt,phase=="before")
            check("nickname in rendered reply "+phase,"小松" in main["text"],phase=="before")
        summaries[phase]={"session":session,"final":main["text"],"captured":len(rows)}
    check("distinct newly opened sessions",len({x["session"] for x in summaries.values()}),4)
    return {"sessions":summaries,"late":"conflict","model":"synthetic loopback responders"}


def inspect_archive(report):
    check("archive host completed",report["exit_code"],0)
    marker=S["isolation"]["archive_only_canary"]
    sums = {}
    for r in report["runs"]:
        phase=r["phase"]
        final=next(e for e in r["events"] if e["type"]=="final")
        mainid=final["sessionId"]
        rows=[c for c in report["requests"] if c["phase"]==phase]
        private=[c for c in rows if marker in json.dumps(c["body"],ensure_ascii=False)]
        main=[c for c in rows if c["session_id"]==mainid]
        check("captured main "+phase,bool(main),True)
        check("positive authorized deep body "+phase,bool(private),phase=="grant")
        for c in private:
            check("separate grant identity",c["session_id"]!=mainid,True)
        for c in main:
            check("private marker absent all fields",marker in json.dumps(c["body"]),False)
            check("log on/off","dsh_session_log" in c["body"],report["log_mode"]=="on")
        if phase=="grant":
            check("only approved text comes to main",final["text"],S["isolation"]["approved_answer"])
        sums[phase]={"private_with_marker":len(private),"main":len(main),"answer":final["text"]}
    return sums


def inspect_journey(report):
    check("DSH journey exit",report["exit_code"],0)
    phases = {}
    for r in report["runs"]:
        phase = r["phase"]
        final=next(e for e in r["events"] if e["type"]=="final")
        mainid=final["sessionId"]
        phases[phase]=mainid
        check("normal end "+phase,final["reason"]["kind"],"completed")
        rows=[c for c in report["requests"] if c["phase"]==phase]
        public=[c for c in rows if c["session_id"]==mainid]
        check("ordinary query called "+phase,any(x.get("name")=="persona_query" for c in public
              for m in c["body"]["messages"] for x in m["content"] if isinstance(x,dict)),True)
        main_body=json.dumps([c["body"] for c in public],ensure_ascii=False)
        check("main input lacks egg lines "+phase,EGG_LINE in main_body,False)
        check("main input lacks archive-only body "+phase,S["isolation"]["archive_only_canary"] in main_body,False)
        private=[c["body"] for c in rows if c["session_id"]!=mainid]
        if phase=="start":
            check("archive read under real authorization",S["isolation"]["archive_only_canary"] in json.dumps(private),True)
        eggs=[b for b in private if "published_subconscious" in json.dumps(b,ensure_ascii=False)]
        check("one egg request "+phase,len(eggs),1)
        check("prior egg history after process restart",EGG_LINE in json.dumps(eggs[0],ensure_ascii=False),phase=="restart")
    check("same main session after restart",phases["start"],phases["restart"])
    checks = report["checks"]
    for action in ("manual","egg_enter","egg_reply","egg_exit"):
        check(action+" both boots", [x["out"].get("kind") for x in checks["commands"] if x["kind"]==action],
              ["success","success"])
    check("registered worker completion",any(x["kind"]=="worker_commit" for x in checks["commands"]),True)
    for c in ("turns","evidence","profiles","batches"):
        check("no egg lines in "+c,checks[c]["egg_rows"],0)
    check("egg turns",checks["egg_turns"]["egg_rows"],2)
    paths=checks["egg_files"]
    check("two egg turn files",len([p for p in paths if "/回合记录/" in p]),2)
    check("files restricted to subconscious",all(p.startswith("潜意识/彩蛋会话/") for p in paths),True)
    return {"captures":len(report["requests"]),"main_session":phases["restart"],"egg_turns":2,"paths":paths}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario",choices=["rule","nickname","archive","journey"],default="rule")
    parser.add_argument("--log-mode",choices=["on","off"],default="on")
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    args.output = args.output or ROOT/"交接/T09"/("gates-host.json" if args.scenario=="rule" else
                                                 f"gates-{args.scenario}-{args.log_mode}.json")
    output = run(args.scenario,args.log_mode)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf-8")
    print({"rule":inspect,"nickname":inspect_revoke,"archive":inspect_archive,"journey":inspect_journey}[args.scenario](output))
