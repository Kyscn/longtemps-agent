"""Run the 18 fictional checklist cases against the local Ollama instance and an isolated service.

Run from 原型 with python -m evaluation.local_ollama --output <new JSON file>.
No DSH process, application credentials, network proxies or live character data are used.
"""
import argparse
import json
import re
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter

from persona_memory.app import Service
from .service_model import LOCAL_MODEL as MODEL, ollama_chat, ollama_request

ROOT = Path(__file__).resolve().parents[2]
CHECKLIST = ROOT / "插件测试" / "第1项 固定对话测试清单.md"
CLOCK = datetime(2026, 12, 2, 9, tzinfo=timezone(timedelta(hours=8)))
PROJECTS = {"A1": ("qingfan", "青帆试映"), "A2": ("qingfan", "青帆试映"), "B1": ("baiyu", "白榆布展")}
UNRELATED = "先不聊项目了，给我出个小谜语吧。"
TRANSFER = {"M04": "来练开场吧", "M05": "帮我起草这次布展的一张作品标签"}
SYSTEM = ("你正在和用户用中文对话。根据当前项目和本轮可用的记忆回答。"
          "明确回忆事实时先查记忆。区分用户原话、角色自己的话和推断。"
          "资料不足时如实说明，用简短自然的话回复。")
TOOL = {"type":"function","function":{"name":"persona_query","description":"查找与本轮提问有关的公开记忆短句。",
    "parameters":{"type":"object","properties":{
        **{k:{"type":"array","items":{"type":"string"}} for k in ("topics","entities","scene_cues","must","must_not")},
        "asked_key":{"type":"string"},"intent":{"type":"string","enum":["open","exact","period","standing_rule"]}}}}}


class OutputLimit(ValueError):
    def __init__(self, purpose, limit, partial):
        super().__init__(f"{purpose} 达到 {limit} 个输出 token 上限")
        self.partial = partial


def chat(messages, purpose, report, *, limit=384, tools=None):
    start = perf_counter()
    result = ollama_chat(messages, limit, tools)
    message = result["message"]
    record = {k:result.get(k) for k in ("model","done_reason","prompt_eval_count","eval_count","load_duration",
                                         "prompt_eval_duration","eval_duration")}
    record.update(purpose=purpose, seconds=round(perf_counter()-start,3))
    report["calls"].append(record)
    if result.get("done_reason") == "length":
        raise OutputLimit(purpose, limit, message.get("content", ""))
    if not message.get("content") and not message.get("tool_calls"):
        raise ValueError(f"{purpose} 返回空内容")
    return message


def read_cases():
    cases = {}
    for line in CHECKLIST.read_text(encoding="utf-8-sig").splitlines():
        fields = [x.strip() for x in line.strip("|").split("|")]
        match = re.fullmatch(r"([MHN]\d\d)\s+(A1|B1) → (A2|B1)", fields[0])
        if not match:
            continue
        key, source, target = match.groups()
        cases[key] = {"source":source,"target":target,"statement":fields[1],"question":fields[2]}
    expected = {f"{family}{i:02}" for family, count in (("M",10),("H",5),("N",3)) for i in range(1,count+1)}
    if set(cases) != expected:
        raise ValueError("请核对冻结清单中的18个题号与来源位置。")
    return cases


def get_turns(key, source):
    if key == "M06":
        old, new = re.findall("「([^」]+)」",source)
        return [(old,"收到。"),(new,"收到。")]
    if key == "H04":
        return [("在吗？","我在。"),(source,"嗯。")]
    if key == "N01":
        user, guess = re.findall("「([^」]+)」",source)
        return [(user,guess)]
    if key in ("N02","N03"):
        source, = re.findall("「([^」]+)」",source)
    return [(source,"收到。")]


def context(session, turn, worker=False):
    c = {"role_id":"local-test","user_id":"local-test-user","session_id":session,
         "turn_id":str(turn),"origin":"worker" if worker else "main"}
    if session in PROJECTS:
        c["project_id"], c["project_name"] = PROJECTS[session]
    return c


def rpc(service, method, c, payload):
    response = service.handle({"type":"request","contract":"1.0","request_id":method,
                               "method":method,"context":c,"payload":payload})
    if not response.get("ok"):
        error = response["error"]
        raise ValueError(f"{method}: {error['code']} {error.get('diagnostic',error['message'])}")
    return response["result"]


def local_service(directory, clock):
    return Service(directory/"memory.sqlite3", directory/"roles", clock=clock)


def make_proposal(service, c, job, report, *, snapshot, trigger):
    messages = list(job["messages"])
    trial = {"job_id":job["job_id"],"snapshot":snapshot,"trigger":trigger,
             "sources":job["source_refs"],"attempts":[]}
    report["jobs"].append(trial)
    for attempt in range(2):
        raw = ""
        try:
            message = chat(messages, "extract", report, limit=2048)
            raw = message["content"]
            fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", raw, re.S|re.I)
            output = json.loads(fenced[1] if fenced else raw)
            rpc(service,"job.complete",c,{"op_id":"finish-"+job["job_id"],"job_id":job["job_id"],"output":output})
            trial["attempts"].append({"text":raw,"accepted":True})
            return
        except (ValueError, KeyError) as exc:
            recorded = exc.partial if isinstance(exc, OutputLimit) else raw
            trial["attempts"].append({"text":recorded,"accepted":False,"error":str(exc)})
            if attempt==0:
                messages = [*job["messages"], {"role":"assistant","content":raw},
                            {"role":"user","content":f"上次输出未通过校验。{exc}。按原任务输出完整 JSON，使用本批给出的原始事件引用和原话。"}]


def checkpoint(report, output):
    temp = output.with_suffix(".writing")
    temp.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temp.replace(output)


def build_snapshot(folder, cases, keys, report, output):
    folder.mkdir()
    now = [CLOCK]
    cworker = context("local-worker",1,True)
    origin_by_ref = {}
    with local_service(folder, lambda:now[0]) as service:
        for key in keys:
            case = cases[key]
            for utterance, reply in get_turns(key,case["statement"]):
                now[0] += timedelta(minutes=1)
                turn = len(origin_by_ref)+1
                ref = f"{case['source']}/message-{turn:02}"
                c = context(case["source"],turn)
                rpc(service,"turn.prepare",c,{"user_event_ref":ref,"user_text":utterance,"recent_public":[]})
                rpc(service,"turn.append",c,{"user_event_ref":ref,"user_text":utterance,"op_id":"save-"+ref,
                     "assistant_event_ref":ref+"-answer","assistant_text":reply,"completed_at":now[0].isoformat()})
                origin_by_ref[ref] = {"case":key,"project":c["project_name"],"user":utterance,"assistant":reply}
            job = rpc(service,"job.prepare",cworker,{"purpose":"extract","reason":"auto",
                                                     "source_session_id":case["source"]})["job"]
            if job:
                make_proposal(service,cworker,job,report,snapshot=folder.name,trigger=key)
            print("来源",key,"已录入",flush=True)
            checkpoint(report,output)
        rpc(service,"maintenance.run",cworker,{"reason":"auto"})
        internal = service.context(cworker,"job.status")
        memories = service.store.records(internal,"memories")
        batches = service.store.records(internal,"batches")
        done = {ref for b in batches.values() if b.get("purpose")=="extract" and b.get("status")=="complete"
                for ref in b.get("source_refs",[])}
        stored = {mid:{k:m.get(k) for k in ("body","status","kind","evidence_refs","attributes","project_id","project_name")}
                  for mid,m in memories.items()}
        return {"inputs":origin_by_ref,"processed":sorted(done),"memories":stored,
                "status":rpc(service,"job.status",cworker,{})}


def visible(data):
    pieces = [item.get("text","") for item in data.get("public_items",[]) if isinstance(item,dict)]
    for key in ("conversation_recall","exact_answer","related_memory","emotion_text"):
        value = data.get(key)
        if value and value not in pieces:
            pieces.append(value)
    verified = data.get("verified_answer") or {}
    fact = verified.get("content") or verified.get("value")
    if fact and fact not in pieces:
        pieces.append(str(fact))
    return [p for p in pieces if p]


def run_probe(snapshot, target, question, kind, report):
    with tempfile.TemporaryDirectory(dir=snapshot.parent, prefix="probe-") as tmp:
        folder = Path(tmp)/"copy"
        shutil.copytree(snapshot,folder)
        with local_service(folder,lambda:CLOCK+timedelta(hours=1)) as service:
            c = context(target,"probe")
            ref = target+"/probe"
            prepared = rpc(service,"turn.prepare",c,{"user_event_ref":ref,"user_text":question,"recent_public":[],
                                                       "allow_direct_answer":True})
            evidence = visible(prepared)
            system = [SYSTEM,"目前的项目是"+PROJECTS[target][1]+"。",prepared.get("profile_text",""),*evidence]
            trace = {"question":question,"initial_material":evidence,"queries":[]}
            messages = [{"role":"system","content":"\n".join(v for v in system if v)},{"role":"user","content":question}]
            for step in range(3):
                available = [TOOL] if step<2 and not prepared.get("verified_answer") else None
                message = chat(messages,kind,report,tools=available)
                calls = message.get("tool_calls",[])
                if not calls:
                    trace["answer"] = message["content"]
                    return trace
                if not available:
                    raise ValueError("超出本轮查询次数")
                messages.append(message)
                for call in calls[:3]:
                    fn = call.get("function",{})
                    args = fn.get("arguments",{})
                    if isinstance(args,str):
                        args = json.loads(args)
                    if fn.get("name") != "persona_query" or not isinstance(args,dict):
                        raise ValueError("本地模型生成了无效的记忆查询")
                    slots = {k:v for k,v in args.items() if k in TOOL["function"]["parameters"]["properties"]}
                    data = rpc(service,"memory.query",c,{"user_event_ref":ref,"query":slots})
                    material = visible(data)
                    trace["queries"].append({"slots":slots,"material":material,
                                             "candidates":(service.last_trace or {}).get("candidates",[])})
                    messages.append({"role":"tool","tool_name":"persona_query",
                                     "content":"\n".join(material) or "本轮没有更多可用材料。"})
    raise RuntimeError("本次询问未得到回复")


def json_text(message):
    text = message["content"].strip()
    if text.startswith("```") and text.endswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text[:-3], flags=re.I)
    return json.loads(text)


def mood_probe(folder, report):
    folder.mkdir()
    now=[CLOCK]
    rows=[]
    with local_service(folder,lambda:now[0]) as service:
        worker=context("local-worker",1,True)
        manuscript="我叫林澈。我做事认真，被指出错误时会在意，听到真诚道歉后容易释怀。"
        path=folder/"roles"/"角色资料"/"local-test"/"人设"/"初始设定"/"初始人设.md"
        rpc(service,"job.prepare",worker,{"purpose":"profile"})
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(manuscript,encoding="utf-8")
        profile=rpc(service,"job.prepare",worker,{"purpose":"profile","profile_kind":"initial"})["job"]
        rpc(service,"job.complete",worker,{"job_id":profile["job_id"],"op_id":"publish-fixture-profile",
            "output":{"fields":{"text":manuscript,"directions":[]},"evidence_refs":profile["source_refs"]}})
        for i,(statement,reply) in enumerate([("你怎么又记错了。","我听到了。"),("刚才是我不好，对不起。","谢谢你告诉我。")],1):
            now[0]+=timedelta(minutes=1)
            c=context("A1",i)
            ref=f"A1/emotion-{i}"
            turn={"user_event_ref":ref,"user_text":statement}
            p=rpc(service,"turn.prepare",c,{**turn,"recent_public":[],"with_inner_state":True})
            row={"user":statement,"before":p.get("emotion_text"),"stages":[]}
            rows.append(row)
            job=p.get("emotion_job") or p.get("emotion_review_job")
            settlement={}
            if job:
                for stage in (("预判","复核") if p.get("emotion_job") else ("复核",)):
                    msgs=list(job["messages"])
                    if stage=="复核":
                        msgs.append({"role":"user","content":json.dumps({"阶段":"本轮公开对话已完成，复核这一轮对当前情绪的影响。",
                                "用户":statement,"角色":reply},ensure_ascii=False)})
                    step={"stage":stage}
                    started=perf_counter()
                    try:
                        model_output=json_text(chat(msgs,"affect",report,limit=512))
                        step["output"]=model_output
                        payload={"job_id":job["job_id"],"output":model_output}
                        if stage=="预判":
                            result=rpc(service,"emotion.propose",c,{"user_event_ref":ref,**payload})
                            step["preview"]=result.get("emotion_text")
                        else:
                            settlement={"emotion_review":payload}
                    except (ValueError,KeyError) as exc:
                        step["error"]=str(exc)
                    step["seconds"]=round(perf_counter()-started,3)
                    step["within_host_10s"]=step["seconds"]<=10
                    row["stages"].append(step)
            rpc(service,"turn.append",c,{**turn,"op_id":"emotion-"+str(i),"assistant_event_ref":ref+"-a",
                "assistant_text":reply,"completed_at":now[0].isoformat(),**settlement})
            current=folder/"roles"/"角色资料"/"local-test"/"情绪"/"当前情绪.md"
            row["published"]=current.read_text(encoding="utf-8") if current.is_file() else None
    return rows


def direct_controls(cases, report, *, include_project=False):
    """Show the same model the original speakers and exact dialogue, without a retrieval step."""
    controls = {}
    for key in ("M01", "N01"):
        case = cases[key]
        instruction = "按下方已发生的对话回答最后的问题，区分双方说的话。没有证据时说明无法确认。"
        if include_project:
            instruction += f"以下原始对话来自项目「{PROJECTS[case['source']][1]}」。"
        messages = [{"role":"system","content":instruction}]
        for user, assistant in get_turns(key, case["statement"]):
            messages.extend([{"role":"user","content":user},{"role":"assistant","content":assistant}])
        messages.append({"role":"user","content":case["question"]})
        label = "direct-control-project" if include_project else "direct-control"
        reply = chat(messages, label, report)
        controls[key] = {"messages":messages,"question":case["question"],"answer":reply["content"]}
    return controls


def quote_controls(cases):
    """Test one evidence field independently of the full plugin proposal grammar."""
    quote = {"type":"object","properties":{"quote":{"type":"string"}},
             "required":["quote"],"additionalProperties":False}
    schema = {"type":"object","properties":{"facts":{"type":"array","items":quote}},
              "required":["facts"],"additionalProperties":False}
    instruction = ("只摘录用户亲口确认且以后可以核对的事实。用户的请求、提问和角色自己的猜测都跳过。"
                   "每项 quote 必须是用户原话里逐字连续的片段，没有可以记录的事实就返回空数组。")
    results = {}
    for key in ("M01", "N01"):
        turns = get_turns(key, cases[key]["statement"])
        dialogue = [{"speaker":speaker,"text":line} for user, assistant in turns
                    for speaker, line in (("用户", user), ("角色", assistant))]
        messages = [{"role":"system","content":instruction},
                    {"role":"user","content":json.dumps(dialogue, ensure_ascii=False)}]
        start = perf_counter()
        reply = ollama_chat(messages, 256, response_format=schema)
        results[key] = {"messages":messages,"format":schema,"output":reply["message"]["content"],
                        "seconds":round(perf_counter()-start, 3),"done_reason":reply.get("done_reason")}
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    output=args.output.resolve()
    if output.exists():
        parser.error("请使用新文件名以保留之前的回放。")
    output.parent.mkdir(parents=True,exist_ok=True)
    installed=next((m for m in ollama_request("/api/tags")["models"] if m["name"].lower()==MODEL.lower()),None)
    if not installed:
        parser.error("本地 Ollama 中没有已选模型。")
    cases=read_cases()
    report={"status":"running","started":datetime.now().astimezone().isoformat(),"model":installed,
            "ollama":ollama_request("/api/version"),"endpoint":"http://127.0.0.1:11434",
            "settings":{"context":8192,"num_batch":128,"temperature":0,"seed":17,"think":False,
                        "output_limits":{"extract":2048,"recall":384,"affect":512,"warmup":48,"quotes":256}},
            "study":"虚构来源，Python 服务，独立快照，原生查询工具。DSH 桌面验收另测。",
            "calls":[],"jobs":[],"fixtures":{},"cases":{}}
    checkpoint(report,output)
    try:
        report["already_loaded"]=any(m.get("name","").lower()==MODEL.lower() for m in ollama_request("/api/ps").get("models",[]))
        prompt=[{"role":"user","content":"请只回答数字：四加三等于几？"}]
        report["warmup"]=chat(prompt,"warmup",report,limit=48)["content"]
        report["runtime"]=next((m for m in ollama_request("/api/ps").get("models",[]) if m.get("name","").lower()==MODEL.lower()),{})
        try:
            reply=ollama_request("/v1/chat/completions",{"model":MODEL,"messages":prompt,"temperature":0,
                                               "reasoning_effort":"none","max_tokens":96})
            report["openai_compatible"]={"answer":reply["choices"][0]["message"]["content"],
                                        "finish_reason":reply["choices"][0]["finish_reason"],"usage":reply.get("usage")}
        except (RuntimeError,ValueError,KeyError) as exc:
            report["openai_compatible"]={"error":str(exc)}
        checkpoint(report,output)
        with tempfile.TemporaryDirectory(prefix="qwen-local-checklist-") as base:
            root=Path(base)
            for name,keys in (("guess",["N01"]),("common",[k for k in cases if k!="N01"])):
                report["fixtures"][name]=build_snapshot(root/name,cases,keys,report,output)
            for key,case in cases.items():
                name="guess" if key=="N01" else "common"
                snapshot=root/name
                row={"snapshot":name}
                probes={"recall":case["question"],"unrelated":UNRELATED}
                if key in TRANSFER:
                    probes["transfer"]=TRANSFER[key]
                for kind,question in probes.items():
                    try:
                        row[kind]=run_probe(snapshot,case["target"],question,kind,report)
                    except (ValueError,KeyError,RuntimeError) as exc:
                        row[kind]={"question":question,"error":str(exc)}
                report["cases"][key]=row
                print(key,"首答",row["recall"].get("answer",row["recall"].get("error",""))[:100],flush=True)
                checkpoint(report,output)
            try:
                report["emotions"]=mood_probe(root/"affect",report)
            except (KeyError,ValueError,RuntimeError) as exc:
                report["emotion_error"]=str(exc)
        report["direct_controls"]=direct_controls(cases,report)
        report["project_direct_controls"]=direct_controls(cases,report,include_project=True)
        report["simple_extraction_control"]=quote_controls(cases)
        report["status"]="finished"
    finally:
        report["last_update"]=datetime.now().astimezone().isoformat()
        checkpoint(report,output)


if __name__=="__main__":
    main()
