"""Independent probes against public module boundaries using only made-up records."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
import hashlib
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "tests" / "fixtures" / "shared_acceptance_samples.json"
S = json.loads(SAMPLE_PATH.read_text(encoding="utf-8-sig"))
START = datetime.fromisoformat(S["clock"]["initial"])


class Mismatch(Exception):
    def __init__(self, case, expected, observed):
        super().__init__(case)
        self.detail = dict(case=case, expected=expected, observed=observed)


class Missing(Exception):
    """The required real dependency or artifact has yet to be supplied."""


def check(case, actual, expected):
    if actual != expected:
        raise Mismatch(case, expected, actual)
    return actual


def day(offset):
    return (START + timedelta(days=offset)).isoformat()


def scores():
    from persona_memory.policy.api import score, classify
    result = {}
    for case in S["score_cases"]:
        memory = dict(S["memory"], confirmations_after_creation=case.get("n", 0))
        if case.get("n"):
            memory["last_reconfirmed_at"] = day(0)
        actual = score(memory, dict(S["policy"], variant=case["variant"]), day(case["age_days"]))
        expected = {k: case[k] for k in ("display", "tier", "archive_candidate", "raw", "effective_half_life") if k in case}
        observed = {k: round(actual[k], 7) if k in ("raw", "effective_half_life") else actual[k] for k in expected}
        result[case["id"]] = check(case["id"], observed, expected)
    for case in S["tier_edges"]:
        actual = classify(case["raw"])
        result[str(case["raw"])] = check("tier_edges", {k: actual[k] for k in case}, case)
    return result


def capacity_rows(role, replacement=False):
    cap = S["capacity"]
    descriptions = cap["original"] + ([cap["replacement"]["add"]] if replacement else [])
    rows = []
    for description in descriptions:
        for key in description.get("ids", [description.get("id")]):
            if replacement and key == cap["replacement"]["remove"]:
                continue
            rows.append(dict(S["memory"], role_id=role, memory_id=key, importance=description["I"],
                             first_user_evidence_at=day(-description["age_days"]),
                             trait_matches={description["direction"]: 1} if description["direction"] else {}))
    return rows


def capacity():
    from persona_memory.policy.api import plan_archive
    exp = S["capacity"]["expected"]
    result = {}
    for role in S["capacity"]["roles"]:
        for variant in ("pure_decay", "capped_floor"):
            policy = deepcopy(S["policy"])
            policy["variant"] = variant
            policy["directions"]["自然观察"] = role["r_bird"]
            for replacement in (False, True):
                rows = capacity_rows(role["id"], replacement)
                fourth = (exp["replacement_protected_fourth"][variant][role["id"]]
                          if replacement else exp["original_protected_all_fourth"])
                key = f"{role['id']}/{variant}/replacement={replacement}"
                actual = plan_archive(rows, policy, day(0), False)
                result[key] = check(key, actual["move_ids"], [*exp["first_three_archived"], fourth])
            if role["id"] == "role-bird" and variant == "capped_floor":
                actual = plan_archive(capacity_rows(role["id"]), dict(policy,recent_protection_days=0), day(0), False)
                result["no_protection"] = check("no_protection", actual["move_ids"],
                    [*exp["first_three_archived"], exp["original_no_protection_capped_bird_fourth"]])
    return result


def fresh_rows():
    return [dict(S["memory"], memory_id=f"fresh-{i:02d}", importance=0.8) for i in range(13)]


def retry_capacity():
    from persona_memory.policy.api import plan_archive
    result = {}
    pending = False
    for d, expected in [(0, (0,True)), (30, (0,True)), (60, (4,False))]:
        actual = plan_archive(fresh_rows(), S["policy"], day(d), pending)
        pending = actual["pressure_pending"]
        check(f"day={d}", (len(actual["move_ids"]), pending), expected)
        result[str(d)] = {k: actual[k] for k in ("move_ids","pressure_pending","next_check_at")}
    return result


def restore_edge():
    from persona_memory.policy.api import plan_archive
    # Twelve pinned rows force pressure but can never be moved; the thirteenth
    # has low raw score with age 400 days and only the seven-day restoration shield.
    rows = [dict(row,pinned=True) for row in fresh_rows()[:12]]
    rows.append(dict(S["memory"], memory_id="target",last_manual_restore_at=day(0),
                     first_user_evidence_at=day(-400)))
    return {str(d): check(f"restore day {d}", plan_archive(rows,S["policy"],day(d),True)["move_ids"], exp)
            for d, exp in [(7, []),(7.0001, ["target"])]}


def proposal(ref="s007/124"):
    memory = deepcopy(S["memory"])
    fields = {k:memory[k] for k in ("kind","kind_status","body","event_date","topics","entities","attributes","importance","trait_matches")}
    return {"action":"create","target_id":None,"expected_revision":None,"fields":fields,
            "evidence_refs":[ref],"quotes":[{"ref":ref,"quote":S["evidence"][0]["text"]}],
            "reason":"用户亲述虚构用餐经历。"}


def interpret_meal(overlap_only=False):
    from persona_memory.consolidation.api import prepare, interpret
    old = dict(S["evidence"][0], role_id="role-a", session_id="s007", origin="main",
               completed=True,turn=12,user_event_seq=124)
    fresh = dict(old,ref="s007/126",turn=13,user_event_seq=126,text="嗯。")
    batch = {"batch_id":"audit-meal","role_id":"role-a","purpose":"extract","expected_epoch":0,
             "overlap_turns":[old] if overlap_only else [],"writable_turns":[fresh] if overlap_only else [old]}
    job = prepare(batch, [], S["policy"])
    return interpret(job, {"proposals":[proposal()]})["proposals"]


def overlap():
    one = interpret_meal()
    check("writable proposal", len(one), 1)
    check("repeat proposal", interpret_meal(), one)
    try:
        invalid = interpret_meal(True)
    except ValueError as exc:
        return {"proposal_id":one[0].get("proposal_id"),"overlap_error":str(exc)}
    check("read-only overlap wrote evidence", invalid, [])
    return {"proposal_id":one[0].get("proposal_id"),"overlap":invalid}


def published_scores():
    from persona_memory.policy.api import score
    from persona_memory.workspaces.api import publish
    m = dict(S["memory"], **interpret_meal()[0]["fields"])
    result = {}
    for variant in ("pure_decay", "capped_floor"):
        with TemporaryDirectory() as folder:
            previous = None
            for rev, (d, section) in enumerate([(0,"常规"),(45,"待存封")], 1):
                value = dict(m, revision=rev,score=score(m,dict(S["policy"],variant=variant),day(d)),
                             score_as_of=day(d))
                path = f"长期记忆/P2_日常/{section}/经历/m0072.md"
                job = dict(S["export_example"],job_id=f"x-{rev}",revision=rev,old_relative_path=previous,new_relative_path=path)
                confirmed = {"value":value,"revision":rev,"current_revision":rev,"obsolete":False}
                receipt = publish(job, confirmed, folder)
                check("publish receipt", receipt["result"], "written")
                role = Path(folder)/"角色资料"/m["role_id"]
                bodies = [p.relative_to(role).as_posix() for zone in ("长期记忆","存封记忆") for p in (role/zone).rglob("m0072.md")]
                check(variant+str(d), bodies, [path])
                check("venue on disk", "松桥面馆" in (role/path).read_text(encoding="utf-8-sig"), True)
                result[f"{variant}/day{d}"] = bodies
                previous = path
    return result


def cli():
    request = S["rpc_example"]["request"]
    with TemporaryDirectory() as folder:
        cmd = [sys.executable,"-X","utf8","-m","persona_memory","serve","--db",
               str(Path(folder)/"audit.db"),"--workspace",str(Path(folder)/"ws")]
        run = subprocess.run(cmd,input=json.dumps(request)+"\n",text=True,encoding="utf-8",
                             capture_output=True,cwd=ROOT,timeout=25)
        if run.returncode and "ModuleNotFoundError" in run.stderr:
            raise Missing(run.stderr.strip().splitlines()[-1])
        check("CLI exit", {"code":run.returncode,"stderr":run.stderr[-600:] if run.returncode else ""}, {"code":0,"stderr":""})
        data = json.loads(run.stdout)
        return check("JSONL health", data, S["rpc_example"]["success"])


def select_rows(spec, memories, *, seen=(), budget=None, **opts):
    from persona_memory.policy.api import score
    from persona_memory.retrieval.api import select
    candidates = [{"memory":m,"score":score(m,S["policy"],day(0))} for m in memories]
    return select(spec,candidates,[],list(seen),budget or {},dict(S["trusted_context_example"],
                  at=day(0),token_counter=lambda _: 1,**opts))


def grades():
    r = S["relevance"]
    spec = dict(intent="open",topics=r["topic_keys"],must_not=r["must_not"])
    memories = [dict(S["memory"],memory_id=c["id"],attributes=[c["attribute"]],
                     body=r["evidence"][c["attribute"]["evidence"]],entities=[]) for c in r["cases"]]
    response = select_rows(spec,memories)
    observed = {v["memory_id"]:v["grade"] for v in response["trace"]["candidates"]}
    return check("grade from observed T04 trace", observed, {c["id"]:c["expected_grade"] for c in r["cases"]})


def budget():
    from persona_memory.retrieval.api import select
    from persona_memory.policy.api import score
    spec = dict(S["query_example"],scene_cues=[],time_window=None)
    memories = []
    for i in range(8):
        text = f"虚构食堂{i}号"
        attr = dict(S["memory"]["attributes"][0],value=text)
        memories.append(dict(S["memory"],body=text,memory_id=f"n{i}",attributes=[attr],entities=[text]))
    detail = {}
    for mode, limit, tokens in [("main",4,600),("deep",6,900)]:
        # Force item limit, then token limit independently.
        for per in (1,260):
            rows = [{"memory":m,"score":score(m,S["policy"],day(0))} for m in memories]
            opts = dict(S["trusted_context_example"],at=day(0),mode=mode,token_counter=lambda _: per)
            selected = select(spec,rows,[],[],{"max_tokens":5000,"max_items":99},opts)
            n = min(limit,tokens//per)
            check(f"{mode}/{per} item",len(selected["public_items"]),n)
            check(f"{mode}/{per} token",selected["token_count"],n*per)
            seen = selected["seen_updates"]
            ids = {v["memory_id"] for v in seen}
            same = [r for r in rows if r["memory"]["memory_id"] in ids]
            repeated = select(spec,same,[],seen,{},opts)
            check(f"{mode}/{per} field already seen",repeated["public_items"],[])
            detail[f"{mode}/{per}"] = {"sent":n,"tokens":n*per,"repeated":0}
    return detail


def proactive():
    spec = {"intent":"open","topics":["饮食"],"entities":["松桥面馆"],"scene_cues":["汤太咸"]}
    memories = [dict(S["memory"],memory_id=k) for k in ("oak","pine")]
    outputs = {}
    for active, cues, n in [(False,True,0),(True,True,1),(True,False,0)]:
        q = spec if cues else {"intent":"open","topics":["饮食"],"entities":[],"scene_cues":[]}
        result = select_rows(q,memories,proactive_p2=active)
        outputs[str((active,cues))] = check("P2 scene eligibility",len(result["public_items"]),n)
    return outputs


def recall_entity():
    from persona_memory.retrieval.api import build_query
    q = "请深度回忆松桥面馆那次汤太咸的经历。"
    spec = build_query(q,S["query_example"],[])
    names = spec["entities"]
    if names not in ([],["松桥面馆"]):
        raise Mismatch(q,"[] or ['松桥面馆']",names)
    return names


def inspect_t08(rows):
    markers = {"archive":S["isolation"]["archive_only_canary"],"egg":"SYNTH_T08_EGG_CLOUD_283",
               "tool":S["isolation"]["upload_positive_control"],"log_only":"SYNTH_T08_LOG_ONLY_091"}
    stages = ["ordinary","deep-1","deep-2","deep-3","public-after-1","public-after-2","public-after-3",
              "after-limit","changed-topic","egg","after-egg-exit","after-restart"]
    expected = sorted((mode,stage) for mode in ["on","off"] for stage in stages)
    check("capture population",sorted((r["mode"],r["stage"]) for r in rows),expected)
    counts = {"main":0,"deep":0,"egg":0,"positive_log_groups":0}
    private_sessions = set()
    for row in rows:
        mode,stage = row["mode"],row["stage"]
        body = json.loads(row["serialized_body"])
        entire = json.dumps(body,ensure_ascii=False)
        main = "t08-fictional-main-"+mode
        if stage.startswith("deep-") or stage=="egg":
            kind = "deep" if stage.startswith("deep-") else "egg"
            check(stage+" distinct session",row["session"] != main and row["session"] not in private_sessions,True)
            private_sessions.add(row["session"])
            check(stage+" marker in messages",markers["archive" if kind=="deep" else "egg"]
                  in json.dumps(body["messages"],ensure_ascii=False),True)
            check(stage+" private log", "dsh_session_log" in body,False)
            counts[kind] += 1
            continue
        check(stage+" session",row["session"],main)
        counts["main"] += 1
        check(stage+" archive marker count",entire.count(markers["archive"]),0)
        check(stage+" egg marker count",entire.count(markers["egg"]),0)
        check(stage+" log enabled","dsh_session_log" in body,mode=="on")
        if stage == "after-restart":
            check("separate process restart",row["phase"],"restart")
        if stage=="ordinary" and mode=="on":
            evs = [e["data"] for e in body["dsh_session_log"]["events"] if e.get("type")=="tool/result"]
            check("tool positive control in log",any(e.get("meta",{}).get("marker")==markers["log_only"] and
                  markers["tool"] in json.dumps(e.get("message",{})) for e in evs),True)
            check("log-only marker absent from messages",markers["log_only"] in json.dumps(body["messages"]),False)
            counts["positive_log_groups"] += 1
    return counts


def desktop_isolation():
    path = ROOT / "交接/T08/取证/rc3-requests.jsonl"
    if not path.is_file():
        raise Missing("T08 的 rc3-requests.jsonl 尚未落盘")
    rows = [json.loads(s) for s in path.read_text(encoding="utf-8-sig").splitlines() if s]
    return {"boundary":"T08 + installed official adapter/synthetic fetch and authorized job fixtures",
            "capture":path.relative_to(ROOT).as_posix(),"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
            **inspect_t08(rows)}


def standing():
    from .audit_host import inspect
    path = ROOT/"交接/T09/gates-host.json"
    if not path.exists():
        raise Missing("需运行 python -m evaluation.audit_host 取得正式 DSH 插件调用含规则的临时 SQLite 的请求。")
    return inspect(json.loads(path.read_text(encoding="utf-8")))


def revoke_desktop():
    from .audit_host import inspect_revoke
    p = ROOT/"交接/T09/gates-nickname-on.json"
    if not p.exists():
        raise Missing("python -m evaluation.audit_host --scenario nickname")
    result = {"capture":p.relative_to(ROOT).as_posix(),**inspect_revoke(json.loads(p.read_text(encoding="utf-8")))}
    other = ROOT/"交接/T07/撤回跨会话.json"
    if other.exists():
        logs=json.loads(other.read_text(encoding="utf-8-sig"))
        check("T07 stale worker response",logs["late_result"],"conflict")
        check("T07 desktop revoke turn population",len(logs["turns"]),4)
        for i,t in enumerate(logs["turns"]):
            if i==1:
                continue
            a,b=t["requests"]
            check("T07 actual capture per turn",b>a,True)
            requests=logs["requests"][a:b]
            check("T07 old nickname after revoke in requests","小松" in json.dumps(requests,ensure_ascii=False),i==0)
            check("T07 old nickname after revoke in reply","小松" in t["answer"],i==0)
        result["supplier_capture"]=other.relative_to(ROOT).as_posix()
    return result


def host_isolation():
    from .audit_host import inspect_archive
    result = {}
    for mode in ("on","off"):
        p = ROOT/f"交接/T09/gates-archive-{mode}.json"
        if not p.exists():
            raise Missing(f"python -m evaluation.audit_host --scenario archive --log-mode {mode}")
        result[mode] = {"capture":p.relative_to(ROOT).as_posix(),
                        **inspect_archive(json.loads(p.read_text(encoding="utf-8")))}
    other=ROOT/"交接/T07/真实宿主回忆.json"
    if other.exists():
        logs=json.loads(other.read_text(encoding="utf-8-sig"))
        marker=S["isolation"]["archive_only_canary"]
        hits=[]
        for i,t in enumerate(logs["turns"]):
            a,b=t["requests"]
            requests=logs["requests"][a:b]
            main=[r for r in requests if "persona_query" in {v["name"] for v in r["body"].get("tools",[])}]
            check("T07 final main capture "+str(i),bool(main),True)
            ids={r["session_id"] for r in main}
            check("T07 main canary forbidden",any(marker in json.dumps(r["body"])
                  for r in requests if r["session_id"] in ids),False)
            hits.append(sum(marker in json.dumps(r["body"]) for r in requests))
        check("T07 positive scoped/cross-topic controls",hits,[0,1,0])
        result["T07"]={"path":other.relative_to(ROOT).as_posix(),"private_positives_per_turn":hits}
    return result


def desktop_flow():
    from .audit_host import inspect_journey
    p = ROOT/"交接/T09/gates-journey-on.json"
    if not p.exists():
        raise Missing("python -m evaluation.audit_host --scenario journey")
    result = inspect_journey(json.loads(p.read_text(encoding="utf-8")))
    other = ROOT/"交接/T07/面馆真模型落库.json"
    if not other.exists():
        raise Missing("待 T07 的虚构面馆主线、后台、彩蛋真实路由记录")
    live=json.loads(other.read_text(encoding="utf-8-sig"))
    check("configured live model process",live["returncode"],0)
    check("configured live model stored fictional meal",any("松桥面馆" in m["body"] for m in live["committed_memories"]),True)
    check("configured live model saved an egg turn",live["saved_egg_turns"]>=1,True)
    return {"capture":p.relative_to(ROOT).as_posix(),"loopback":result,
            "configured_model":live["model"],"provider":live["provider"],"separate_live_capture":other.relative_to(ROOT).as_posix()}


def inspect_pairs(path, real=False):
    data = json.loads(path.read_text(encoding="utf-8"))
    qs = json.loads((ROOT/"evaluation/data/smoke.json").read_text(encoding="utf-8"))["questions"]
    base = {(q["id"],d) for q in qs for d in (0,45,90,180,365)}
    check("distinct source question count",30<=len(qs)<=50,True)
    check("fixed day set",set(data["days"])=={0,45,90,180,365},True)
    by_arm = {}
    for arm in "ABCD":
        rows = [r for r in data["rows"] if r["arm"]==arm]
        check("arm size "+arm,len(rows),len(base))
        by_arm[arm] = {(r["qid"],r["day"]):r for r in rows}
        check("qid/day coverage "+arm,set(by_arm[arm])==base,True)
        check("split recent and cross-season "+arm, all(f"{arm}/{k}" in data["by_category"] for k in ("recent","cross_season")),True)
        for key,r in by_arm[arm].items():
            check("per-stage results "+str((arm,key)),all(k in r for k in
                  ("candidate_ids","top4_ids","sent_ids","correct","reply","retrieval_ms","error_stage")),True)
            if not r["skipped"] and arm in "ABC":
                check("max four items "+str((arm,key)),len(r["sent_ids"])<=4,True)
    gains,losses = [],[]
    for key in sorted(base):
        a,b = by_arm["A"][key],by_arm["B"][key]
        check("same A/B candidate pool "+str(key),sorted(a["candidate_ids"]),sorted(b["candidate_ids"]))
        if b["correct"] and not a["correct"]:
            gains.append(list(key))
        if a["correct"] and not b["correct"]:
            losses.append(list(key))
    pair = data["paired"]["A/B"]["all"]
    check("independent paired gains",sorted(pair["gains"]),gains)
    check("independent paired losses",sorted(pair["losses"]),losses)
    groups = {}
    for r in data["growth"]:
        groups.setdefault(r["id"],{})[r["arm"]] = r
    check("nonempty growth pairs",bool(groups),True)
    for k,group in groups.items():
        check("growth arms",sorted(group),["off","on"])
        for field in ("fixed","prior_history"):
            check("only profile switched "+k,group["on"][field],group["off"][field])
    trials = data["extraction"]["trials"]
    ids = {t["id"] for t in trials}
    check("at least 30 extraction sources",len(ids)>=30,True)
    check("three draws for each source",all(sorted(t["trial"] for t in trials if t["id"]==key)==[1,2,3] for key in ids),True)
    if real:
        check("real backend",data["evidence_mode"],"paired-live-model")
        for purpose in ("extract","growth","reply"):
            use = data["usage"][purpose]
            check("usage reported for "+purpose, bool(use["usage_observed_calls"]) and use["usage"] is not None,True)
    return {"artifact":path.relative_to(ROOT).as_posix(),"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
            "model":data["model"],"evidence_mode":data["evidence_mode"],"ab_pairs":len(base),
            "ab_gains":len(gains),"ab_losses":len(losses),"growth_pairs":len(groups),"extract_draws":len(trials),
            "usage":data["usage"]}


def paired():
    path = ROOT/"交接/T09/smoke.json"
    if not path.exists():
        raise Missing("需先生成完整 0a smoke.json。")
    return inspect_pairs(path)


def model_pairs():
    for path in sorted((ROOT/"交接/T09").glob("*smoke*.json")):
        if path.stat().st_size < 20000:
            continue
        obj = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(obj,dict) and obj.get("evidence_mode")=="paired-live-model" and obj.get("growth") and obj.get("rows"):
            result = inspect_pairs(path,True)
            hd = ROOT/"交接/T09/model-holdout.json"
            hr = json.loads(hd.read_text(encoding="utf-8")) if hd.exists() else {}
            held = json.loads((ROOT/"evaluation/data/holdout.json").read_text(encoding="utf-8"))
            smoke = json.loads((ROOT/"evaluation/data/smoke.json").read_text(encoding="utf-8"))
            smoke_text = {q["text"] for q in smoke["questions"]}
            hs = {q["id"]:q for q in held["questions"]}
            check("at least 100 held-out questions",len(hs)>=100,True)
            check("held-out prompts disjoint from smoke",any(q["text"] in smoke_text for q in hs.values()),False)
            if not hr or hr.get("evidence_mode")!="paired-live-model":
                raise Missing("缺少 holdout 真实模型报告")
            experiment_sizes = {}
            for experiment in ("vector","token_capacity","entity_deferral"):
                indices = {(r["qid"],r["day"],r["arm"]) for r in hr["rows"] if r["experiment"]==experiment}
                ids = [k for k,q in hs.items() if q["experiment"]==experiment]
                expected = {(i,d,arm) for i in ids for d in (0,45,90,180,365) for arm in ("C","C+"+experiment)}
                check("holdout factorial "+experiment,indices==expected,True)
                experiment_sizes[experiment]=len(ids)
            check("week/month blind pairs",all({v["period"] for v in pair.values()}=={"week","month"}
                  for pair in hr["blind_key"].values()),True)
            experiment_sizes["blind_growth"] = len(hr["blind_key"])
            check("holdout population accounted",sum(experiment_sizes.values()), len(hs))
            check("blind and retrieval questions disjoint",set(hr["blind_key"]).isdisjoint({r["qid"] for r in hr["rows"]}),True)
            return {**result,"holdout_experiment_counts":experiment_sizes,
                    "holdout_unique":len(hs),"holdout_model":hr["model"]}
    raise Missing("需完成全量 paired-model smoke 排序、三次抽取及固定输入成长对照，留真实用量及原始回答。")
