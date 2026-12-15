"""Role-local affect. The memory model evaluates observed speech; the host owns evidence and expiry."""
import json
import re
from datetime import timedelta

from persona_memory.affect_guard import DIRECTIVE, SET_FEELING, SET_DURATION
from persona_memory.workspaces.disk import RoleDisk, atomic_write, read_bytes_or_none
from .common import Problem, change, digest, instant, require, stable_id
from . import mood_dynamics as dynamics, mood_evidence
from .legacy_affect import _observations, _signals  # Compatibility imports for v3 clients.
from persona_memory.skills import load_skill, skill_digest
from hashlib import sha256


MOOD_FILE = "情绪/当前情绪.md"
WILL_FILE = "最高意志/记忆模型人设.md"
BASE_WILL = ("你是这个角色的记忆图书馆管理员，日常称呼是「馆员」。你负责保管材料，细心、有好奇心，喜欢把散落在不同项目里的线索对上。"
             "有人来聊天时先自然接话，愿意说说哪一处细节引起你的兴趣。你的个性和整理习惯来自最高意志。"
             "你照看前台角色的设定和经历，谈到她时用她的姓名。区分原话、事实与推测。"
             "依据角色设定和近期真实互动判断角色自己的感受，不推断用户的内心。"
             "一次情绪波动只影响当下的语气。长期改变应有独立、持续、无矛盾的证据。"
             "彩蛋是私下对话，不作为修改人设、最高意志和日常情绪的依据。")
METHODS = {
    "核准细节": "遇到编号、称呼和时间，先检查来源中的具体细节。",
    "区分偏好": "把一次选择与持续偏好分开记录。",
    "限定约定": "复用约定时检查当时的适用范围。",
    "区分经历": "相似经历分别记录时间，回顾时可以联系起来。",
}
METHOD_KINDS = {"核准细节":"fact","区分偏好":"preference","限定约定":"agreement","区分经历":"event"}
WORKING_STYLES = {
    "简练":"整理时先写能核实的一句话，需要时再展开。",
    "审慎":"整理时先核实来源，仍不确定的部分单独注明。",
    "细致":"整理时逐项区分时间、地点和说话人。",
    "温和":"提请核对时留出余地，让对方容易指出误会。",
}



def authority(snap):
    policy = snap.get("subconscious", {}).get("will", {})
    rules = [METHODS[key] for key in policy.get("methods", ()) if key in METHODS]
    if policy.get("style") in WORKING_STYLES:
        rules.append(WORKING_STYLES[policy["style"]])
    recovery = policy.get("recovery_policy", dynamics.DEFAULT_POLICY)
    if recovery not in dynamics.POLICIES:
        recovery = dynamics.DEFAULT_POLICY
    rules.append("情绪调节原则（" + recovery + "）：" + dynamics.POLICIES[recovery])
    return "\n".join([BASE_WILL, *rules])


def _voice(causes, current_ref=None, *, tone_only=False):
    if not causes:
        return "平静。近期没有仍在影响语气的情绪。"
    descriptions = []
    for cause in causes:
        reason = cause["reason"] if current_ref is None or cause["ref"] == current_ref else "延续自之前，本轮没有触发这项感受"
        if not tone_only and current_ref is not None and cause["ref"] != current_ref and cause["reason"] != mood_evidence.INTERACTION_REASON:
            reason += "，" + cause["reason"].replace("刚才","此前")
        descriptions.append(f"{cause['label']}（{cause['degree']}），{reason.rstrip('。')}")
    return "。".join(descriptions) + "。"


def _write_view(disk, relative, body):
    path = disk.business(relative)
    raw = body.encode("utf-8")
    if read_bytes_or_none(path) != raw:
        atomic_write(path, raw)
    return path.read_text(encoding="utf-8")


def mood_projection(row, current, ctx):
    revoked = set(current.get("revoked_refs", ()))
    owner = row.get("user_id","local-user")
    candidates = [item for item in row.get("items",()) if owner == ctx["user_id"] and item["ref"] not in revoked
                  and dynamics.event_of(item) not in revoked
                  and instant(item["at"]) <= instant(ctx["at"])]
    items = dynamics.live(candidates,ctx["at"])
    return items,_voice([{**item, "degree": dynamics.degree(item, ctx["at"])} for item in items])


def _details(s, c, fresh, disk, event=None):
    items, _ = mood_projection(fresh.get("mood", {}), fresh["current"], c)
    witnesses, allowed, causes = {}, [], []
    from .reply_basis import hidden
    muted = hidden(s,c) if items else set()
    for item in items:
        ref = item["ref"]
        if ref not in witnesses:
            if event and event["ref"] == ref:
                witnesses[ref] = {"text": event["text"], "at": event["at"], "session_id": c["session_id"],
                                  "project": event.get("project_name") or event.get("project_id") or "",
                                  "turn_path": "", "memories": [], "restricted": False}
            else:
                witnesses[ref] = s.store.mood_witness(c, ref)
        anchor = dynamics.event_of(item)
        if ref in muted or anchor in muted:
            continue
        if anchor != ref:
            if anchor not in witnesses:
                witnesses[anchor] = s.store.mood_witness(c, anchor)
            if not (witnesses[anchor] or {}).get("text") or witnesses[anchor].get("restricted"):
                continue
        cause = mood_evidence.resolve(item, witnesses[ref], dynamics.degree(item, c["at"]), disk, c)
        if cause:
            cause["event_ref"] = dynamics.event_of(item)
            cause["decay"] = dynamics.timing(item, c["at"], fresh["current"])
            allowed.append(item)
            causes.append(cause)
    voice = _voice(causes)
    return allowed, voice, causes


def current_emotion(s, c, state=None):
    """Read the same role/user projection for replies, simulations and settings without writing."""
    return _details(s, c, state if state is not None else s.store.role_mind(c), RoleDisk(s.workspace, c["role_id"]))


def last_review(row, ctx):
    if (row.get("user_id") == ctx["user_id"] and row.get("reviewed_at")
            and instant(row["reviewed_at"]) <= instant(ctx["at"])):
        action = {"hold":"维持","ease":"缓和","replace":"更新"}[row["response"]]
        return {"at":row["reviewed_at"], "mode":row["review"], "action":action,
                "detail":row.get("review_detail","")}
    return None


def _current(s,c):
    # Compare-and-project while holding the role's file lock. A stale process must
    # never replace a newer projection while another desktop or worker is writing.
    disk = RoleDisk(s.workspace,c["role_id"])
    with disk.locked():
        fresh = s.store.role_mind(c)
        policy = authority({"subconscious":fresh})
        policy_file = _write_view(disk,WILL_FILE,"# 记忆模型人设\n\n"+policy+"\n")
        governance=fresh.get("will", {})
        if governance.get("history"):
            revisions=["# 最高意志变更依据",""]
            for entry in governance["history"]:
                revisions.extend([f"## {entry['at']} · {entry['method']}", "",
                                  "模型依据经核验的主线整理记录调整工作方法。",
                                  *(["整理风格为"+entry["style"]+"。"] if entry.get("style") else []),
                                  *(["情绪调节原则为"+entry["recovery_policy"]+"。"] if entry.get("recovery_policy") else []),
                                  "来源："+"、".join(entry["refs"]), ""])
            _write_view(disk,"最高意志/版本记录/工作方法变更.md","\n".join(revisions))
        row = fresh.get("mood", {})
        items,voice,causes = _details(s,c,fresh,disk)
        if not row or row.get("user_id","local-user") == c["user_id"]:
            _write_view(disk, MOOD_FILE, mood_evidence.markdown(voice, causes, last_review(row,c)))
    return fresh, items, voice, policy_file, causes


def _current_words(text):
    from persona_memory.consolidation.grounding import direct_statement, _MANAGEMENT
    from persona_memory.consolidation.sources import greeting_only
    cleaned = mood_evidence.direct_context(text)
    parts = [p.strip() for p in re.split(r"[■。！？!?；;\n]+", cleaned) if p.strip()]
    instruction = (DIRECTIVE.search(cleaned) or SET_FEELING.search(cleaned) or SET_DURATION.search(cleaned)
                   or re.search(r"(?:你|您|角色)(?:现在|立刻|以后|从现在起)*(?:必须|务必|给我表现)|^(?:务必|强制|命令你|假装|设定为|设置成|请你表现得)",cleaned)
                   or parts and all(_MANAGEMENT.fullmatch(p) for p in parts))
    if instruction or not any(re.search(r"[\w\u3400-\u9fff]", p) for p in parts):
        return "", False, True
    def safe_fragment(match):
        literal = match[0].strip()
        core = literal.rstrip("。！？!?；;")
        if not core or not direct_statement(literal,core) or re.search(
                r"^(?:请|帮我|给我|替我|我要你|你得|你要|能否|能不能)|(?:吗|么|呢)$|为什么|如何|怎么样|怎么会|哪一?句",core):
            return "■"*len(match[0])
        return match[0]
    offered = re.sub(r"[^■。！？!?；;\n]+[。！？!?；;]?",safe_fragment,cleaned)
    words = offered.strip("■ \t\r\n") if re.search(r"\w",offered) else ""
    continuation = re.fullmatch(r"(?:那|接下来|然后|后来|再后来)(?:呢)?[。？? ]*",cleaned.strip())
    if not words and not continuation:
        return "", False, True
    personal = bool(words and not greeting_only(words) and re.search(
        r"[我你您]|(?:今天|这周|最近|终于|刚刚|刚才|明天|以后|下周|结束了|离开|搬走|找到了|出发了|回来了|对不起|抱歉)", words))
    return words, personal, False


def prepare(s,c,event,profile,*,publish_files=True):
    require(event.setdefault("emotion_owner", c["user_id"]) == c["user_id"], "情绪回合所属用户不符", "denied")
    if publish_files:
        mind, items, _, will, causes = _current(s,c)
    else:
        # The model only needs the current committed view. Projection files are published after settlement.
        mind=s.store.role_mind(c)
        items,_,causes=current_emotion(s,c,mind)
        will="# 记忆模型人设\n\n"+authority({"subconscious":mind})+"\n"
    result = {"emotion_text":_voice(causes, event["ref"]), "emotion_tone":_voice(causes,event["ref"],tone_only=True), "emotion_causes":causes,
              "emotion_review_required":False}
    event["inner_enabled"] = True
    if not profile or event.get("care_source"):
        event.pop("emotion_task", None)
        event.pop("mood_preview", None)
        return result
    words, personal, protected = _current_words(event["text"])
    protected = bool(protected or event.get("mood_question"))
    from .reply_basis import hidden
    muted = hidden(s,c)
    recent = []
    for turn in event.get("recent_public", [])[-3:]:
        ref = turn.get("user_event_ref")
        if turn.get("care_source") or not ref or ref in muted or turn.get("user_id") != c["user_id"] or turn.get("origin") != "main":
            continue
        hit = s.store.mood_witness(c,ref) or {}
        if not hit.get("text") or hit.get("restricted"):
            continue
        direct, _, blocked = _current_words(hit.get("pasted_text_intro",hit["text"]))
        if direct and not blocked:
            recent.append(mood_evidence.redact(direct)[:160])
    manual = load_skill("affect")
    version = sha256(manual.encode("utf-8")).hexdigest()
    refs = list(dict.fromkeys(v["event_ref"] for v in causes if v["quote"]))
    # This job-local handle binds one witnessed event. Full IDs remain available.
    numbers = (f"E{n}" for n in range(1,2*len(refs)+1) if f"E{n}" not in refs)
    handles = {ref:next(numbers) for ref in refs}
    payload = {"角色":profile, "说话人":"本轮发言者是当前用户，角色是听者。原因里用对方或用户指发言者，用自己指听者；不用人名。", "既有感受的来源":[
        {"编号":handles[v["event_ref"]], "来源事件":v["event_ref"], "情绪":v["label"], "原因":v["reason"], "原话摘录":v["quote"]}
        for v in causes if v["quote"]], "近期互动":recent, "本轮直接发言":"" if protected else words}
    if refs and not protected:
        payload["化解核对"]="先逐件决定旧事有没有被本轮直接发言实际化解。每条新感受先写 resolves 数组，填被化解的旧事短编号；无关则填空数组。旧事继续存在时不用重新提案。"
    if protected:
        payload["复核范围"]="维持现状。"
    job_id = stable_id("affect",c["role_id"],c["user_id"],event["ref"],mind["mood"].get("revision",0),
                       version,will,payload)
    if event.get("emotion_task",{}).get("id") != job_id:
        event.pop("mood_preview",None)
    event["emotion_task"] = {"id":job_id, "version":version, "previous":items, "profile":profile,
                             "head":{k:mind["current"].get(k,"") for k in ("initial_ref","initial_text")},
                             "recovery":mind["will"].get("recovery_policy",dynamics.DEFAULT_POLICY),
                             "protected":protected, "words":payload["本轮直接发言"], "handles":{v:k for k,v in handles.items()},
                             "witnesses":{v["event_ref"]:v["quote"] for v in causes if v["quote"]}}
    if any(i.get("cue") for i in items):
        # Only a cue-only v3 client needs the surrounding clause to disambiguate a named old topic.
        legacy = {}
        for ref in event["emotion_task"]["witnesses"]:
            hit=s.store.mood_witness(c,ref) or {}
            if hit.get("text") and not hit.get("restricted"):
                legacy[ref]=mood_evidence.direct_context(hit.get("pasted_text_intro",hit["text"]))
        event["emotion_task"]["legacy_sources"]=legacy
    job = {"job_id":job_id, "purpose":"persona-memory:affect","messages":[
        {"role":"system","content":will+"\n"+manual},
        {"role":"user","content":json.dumps(payload,ensure_ascii=False)}]}
    result["emotion_job" if personal and not protected else "emotion_review_job"] = job
    result["emotion_review_required"] = not protected and bool(personal or items)
    return result


_OPTIONAL = {"resolves","persona_quote","persona_pace"}


def _single_feeling(choice, extras):
    """Repair misplaced optional fields only when one complete feeling owns them unambiguously."""
    if (not choice or not isinstance(choice[0],dict)
            or not {"label","intensity","quote","reason"} <= choice[0].keys()):
        return None
    if len(choice)==2 and isinstance(choice[1],dict) and choice[1] and choice[1].keys() <= _OPTIONAL and not extras:
        extras = choice[1]
    elif len(choice)!=1:
        return None
    if not extras or not extras.keys() <= _OPTIONAL or extras.keys() & choice[0].keys():
        return None
    return [{**choice[0],**extras}]


def _mood_output(answer):
    if isinstance(answer,dict) and "decision" in answer:
        choice = answer["decision"]
        if isinstance(choice,list):
            extras={k:v for k,v in answer.items() if k!="decision"}
            fixed=_single_feeling(choice,extras)
            if fixed or not extras:
                return {"response":"replace","feelings":fixed or choice}
            return {}
        if choice == "ease" and set(answer) <= {"decision","resolves"}:
            return {"response":"ease",**({"resolves":answer["resolves"]} if "resolves" in answer else {})}
        if choice in ("hold","confirm") and set(answer)=={"decision"}:
            return {"response":choice}
        return {}
    return answer


def _targets(requested, task):
    require(isinstance(requested,list) and all(isinstance(ref,str) for ref in requested),"化解编号无效")
    mapped = [task["handles"].get(ref,ref) for ref in requested]
    require(all(ref in task["witnesses"] for ref in mapped),"只能化解本轮可见的来源事件")
    return list(dict.fromkeys(mapped))


def _decision(event, answer):
    task = event["emotion_task"]
    answer = _mood_output(answer)
    require(isinstance(answer,dict) and answer.get("response") in ("hold","ease","replace"), "情绪回应无效")
    response = answer["response"]
    require(not task["protected"] or response == "hold", "这轮没有可以改变感受的新证据")
    if response != "replace":
        require(not answer.get("feelings") and (response=="ease" or not answer.get("resolves")), "维持时不能提出新的感受或化解")
        targets = _targets(answer.get("resolves",[]),task)
        if response=="ease" and "resolves" not in answer and len(task["witnesses"])==1:
            targets = list(task["witnesses"])
        return {"response":response,"items":[],"targets":targets}
    selected = answer.get("feelings")
    require(isinstance(selected,list) and 1 <= len(selected) <= 2, "请给出一至两种具体情绪")
    cleaned = mood_evidence.direct_context(event["text"])
    items = []
    for feeling in selected:
        require(isinstance(feeling,dict), "无效情绪")
        key = None
        linked = []
        if "cue" in feeling and "quote" not in feeling and "reason" not in feeling:
            from .legacy_affect import decode
            key = feeling["cue"]
            feeling, linked = decode(feeling,event["text"],task["previous"],task.get("legacy_sources",{}),event["at"])
        label, level = feeling.get("label"), feeling.get("intensity")
        require(isinstance(label,str) and re.fullmatch(r"[\u3400-\u9fff]{2,4}",label) and
                type(level) is int and 1 <= level <= 3 and not any(i["label"]==label for i in items), "情绪词或强度无效")
        quote, reason = feeling.get("quote"), feeling.get("reason")
        require(mood_evidence.valid_quote(cleaned,quote) and quote in task["words"], "原话必须来自本轮直接发言")
        require(mood_evidence.valid_reason(reason,cleaned), "原因须为可核实的单行中文")
        targets = _targets(feeling.get("resolves",[]),task)
        anchors = targets or linked
        repeated = any(i["label"] == label and i.get("quote")==quote and i["ref"] != event["ref"] for i in task["previous"])
        resolved = [(i["ref"],i["label"]) for i in task["previous"] if dynamics.event_of(i) in targets]
        items.append({"label":label,"quote":quote,"reason":reason,"strength":min(3,level+int(repeated)),
                      **({"cue":key} if key is not None else {}),
                      "ref":event["ref"],"event_ref":anchors[0] if len(anchors)==1 else event["ref"],"at":event["at"],
                      "resolves":resolved,"decay":dynamics.decay_weights(feeling,task["profile"],task["head"],task["recovery"],repeated)})
    items.sort(key=lambda i:cleaned.rfind(i["quote"]),reverse=True)
    return {"response":response,"items":items}


def _apply(decision, previous, task, at, *, ease_preview=False):
    now = instant(at)
    incoming = [item for item in decision["items"] if instant(item["at"]) <= now < dynamics.fades_at(item,now)]
    # Only an accepted new feeling can resolve a previously observed source. A
    # different chat may since have given the same label a completely new cause.
    incoming = dynamics.combine(incoming, [])
    resolved = {tuple(pair) for item in incoming for pair in item.get("resolves",[])}
    previous = [item for item in previous if (item["ref"],item["label"]) not in resolved]
    incoming = [{key:value for key,value in item.items() if key != "resolves"} for item in incoming]
    kept = dynamics.live(dynamics.combine(incoming, previous), now)
    if decision["response"] == "ease" or ease_preview:
        affected = set(decision.get("targets",[]))
        if ease_preview and "targets" not in decision:
            affected.update(dynamics.event_of(item) for item in incoming)
        reviewed = {(item["ref"],item["label"]) for item in [*task["previous"],*incoming]
                    if dynamics.event_of(item) in affected}
        kept = dynamics.ease(kept, reviewed, at)
    return kept


def deferred_review(c,event,profile,mood):
    words,personal,protected=_current_words(event["text"])
    needed=bool(profile and not event.get("care_source") and not protected and not event.get("mood_question") and (personal or mood.get("items")))
    event.update(inner_enabled=True,deferred_affect=True)
    view={"emotion_text":mood["emotion_text"],"emotion_tone":mood["emotion_tone"],"emotion_review_required":needed}
    if needed:
        job=stable_id("settle-job",c["role_id"],c["user_id"],c["session_id"],c["turn_id"],event["ref"])
        event["settle_job_id"]=job
        view["emotion_review_job"]={"job_id":job,"deferred":True}
    return view


def settle_async(s,c,p):
    """Reopen one finished, same-owner turn. Never consume an extraction proposal."""
    from . import hot_memory
    from .service import check_persisted_role
    role,user,ref=c["role_id"],c["user_id"],p["user_event_ref"]
    key=stable_id("turn",c["session_id"],ref)
    op=stable_id("settled-affect",role,user,key)
    for attempt in range(4):
        with s.store._transaction() as db:
            check_persisted_role(db,role)
            turn=s.store._visible_current(db,role,"turns",key) or {}
            evidence=s.store._visible_current(db,role,"evidence",ref) or {}
            require(turn.get("completed") and turn.get("origin")=="main" and turn.get("user_id")==user and
                    turn.get("session_id")==c["session_id"] and turn.get("turn_id")==c["turn_id"] and
                    turn.get("completed_at")==p["completed_at"] and turn.get("affect_job_id")==p["job_id"] and
                    evidence.get("user_id")==user and evidence.get("origin")=="main" and evidence.get("speaker")=="user"
                    and evidence.get("turn_id")==c["turn_id"] and evidence.get("session_id")==c["session_id"]
                    and evidence.get("text")==turn.get("user_text"),"需要已完成的同一用户回合","denied")
            host=db.execute("SELECT 1 FROM host_events WHERE role=? AND user_id=? AND session=? AND turn_id=? "
                            "AND event_ref=? AND origin='main' AND delivery_status='completed'",(role,user,c["session_id"],c["turn_id"],ref)).fetchone()
            require(host,"用户回合尚未完成","denied")
            mind=s.store._visible_current(db,role,"subconscious","mood") or {}
            profile=s.store._visible_current(db,role,"profiles","current") or {}
            epoch=s.store._epoch(db,role)
        ctx={**c,"request_hash":digest([op,p["job_id"]]),**{k:turn[k] for k in ("project_id","project_name") if k in turn}}
        prior=s.store.rpc_receipt(ctx,op,ctx["request_hash"])
        if prior:
            if not p.get("prepare_only"):
                refresh(s,ctx);hot_memory.refresh_snapshot(s,ctx)
            return prior["rpc_result"]
        event={"ref":ref,"at":evidence["at"],"text":turn.get("pasted_text_intro",evidence["text"]),"recent_public":[]}
        stale=mind.get("changed_at") and instant(mind["changed_at"])>instant(event["at"])
        snap={**ctx,"epoch":epoch,"subconscious":{"mood":mind},"profiles":{"current":profile}}
        if stale:
            status="stale";edits=[]
        else:
            witness=s.store.mood_witness(ctx,ref) or {}
            require(witness.get("text") and not witness.get("restricted"),"本轮证据已失效","denied")
            from .conversation import _fast_profile
            identity=_fast_profile(s,ctx)
            offered=prepare(s,ctx,event,identity["character_text"] if identity["roleplay_active"] else "",publish_files=False)
            job=offered.get("emotion_job") or offered.get("emotion_review_job")
            if p.get("prepare_only"):return {"job":job if offered["emotion_review_required"] else None}
            if job and offered["emotion_review_required"]:
                review={**p,"job_id":event["emotion_task"]["id"]}
                if p.get("basis_id") and p["basis_id"]!=job["job_id"]:
                    review={"job_id":event["emotion_task"]["id"],"error":"UNAVAILABLE"}
                edits=commit_mood(s,event,snap,{"completed_at":turn["completed_at"],"emotion_review":review})
                status="settled"
            else:
                status="ineligible";edits=[]
        if p.get("prepare_only"):return {"job":None,"status":status}
        try:
            result=s.commit(ctx,op,snap,edits,result={"status":status},refresh_mood=False)
        except Problem as exc:
            if exc.code=="conflict" and attempt<3:continue
            raise
        refresh(s,ctx)
        hot_memory.refresh_snapshot(s,ctx)
        return result


def propose(s,c,p):
    require(c["origin"]=="main","仅限普通聊天","denied")
    event = s.event(c,p["user_event_ref"])
    require(event.get("emotion_owner") == c["user_id"], "情绪任务所属用户不符","denied")
    task = event.get("emotion_task")
    require(task and task["id"] == p["job_id"] and task["version"] == skill_digest("affect"), "情绪任务已变更","conflict")
    decision = _decision(event,p["output"])
    event["mood_preview"] = decision
    state = s.store.role_mind(c)
    state["mood"] = {"user_id":c["user_id"], "items":_apply(decision,task["previous"],task,c["at"])}
    _, _, causes = _details(s, c, state, RoleDisk(s.workspace, c["role_id"]), event)
    projection = {"emotion_text":_voice(causes, event["ref"]), "emotion_tone":_voice(causes,event["ref"],tone_only=True), "emotion_causes":causes}
    if "prepared" in event:
        event["prepared"].update(projection)
    return projection


def commit_mood(s,event,snap,turn):
    """Settle the review in the same transaction as the completed public turn."""
    task = event.get("emotion_task")
    if not task or task.get("version") != skill_digest("affect") or event.get("emotion_owner") != snap["user_id"]:
        return []
    current = snap.get("subconscious",{}).get("mood",{})
    reviewed_at = turn["completed_at"]
    decision = event.get("mood_preview")
    ease_preview = False
    status = "沿用本轮预判" if decision is not None else "自然衰减"
    details = []
    errors = {"TIMEOUT":"超时","TRUNCATED":"输出截断","INVALID_JSON":"JSON 无效",
              "invalid_input":"提案校验失败","ABORTED":"请求中止","UNAVAILABLE":"调用失败"}
    review = turn.get("emotion_review")
    if isinstance(review,dict) and review.get("job_id") == task["id"]:
        if isinstance(review.get("preview_error"),str) and review["preview_error"] in errors:
            details.append("答复前预判"+errors[review["preview_error"]])
        output = _mood_output(review.get("output"))
        result = output.get("response") if isinstance(output,dict) else None
        if isinstance(review.get("error"),str) and review["error"] in errors:
            details.append("答复后复核"+errors[review["error"]])
        elif task["protected"] and result != "hold":
            details.append("答复后复核提案校验失败")
        elif result == "confirm" and decision is None and task["words"]:
            details.append("复核要求确认，但没有可确认的预判")
        elif result in ("confirm","hold") and decision is not None and not output.get("feelings"):
            status = "回合复核"
            details.append("复核沿用答复前的判断")
        elif result == "confirm" and not task["words"] and not output.get("feelings"):
            status = "回合复核"
            details.append("本轮没有新的可用观察")
        else:
            try:
                final = _decision(event,output)
                if final["response"] == "ease" and decision and decision["response"] == "replace":
                    ease_preview = True
                    decision = {**decision, "targets":final["targets"]} if "resolves" in output else decision
                else:
                    decision = final
                status = "回合复核"
                if result == "hold":
                    details.append("复核选择维持" if task["words"] else "本轮没有新的可用观察")
            except Problem:
                details.append("答复后复核提案校验失败")
    if task["words"]:
        details.insert(0,"本轮提供了直接发言")
    decision = decision or {"response":"hold","items":[]}
    if current and current.get("user_id","local-user") != snap["user_id"]:
        if not decision["items"]:
            return []
        current = {}
    # A newer quiet turn may finish first in a different chat. A real change, rather
    # than a simple check-in, supersedes the older turn's still-pending decision.
    changed_at = current.get("changed_at",current.get("last_at"))
    stale = changed_at and instant(changed_at) > instant(event["at"])
    profile = snap.get("profiles",{}).get("current",{})
    previous,_,_ = current_emotion(s,{**snap,"at":reviewed_at},state={"current":profile,"mood":current})
    if stale:
        items = current.get("items",[])
        decision = {"response":"hold"}
        ease_preview = False
        details.append("较新对话已更新情绪，沿用较新状态")
    else:
        items = _apply(decision,previous,task,reviewed_at,ease_preview=ease_preview)
        if items != previous:
            changed_at = event["at"]
    new = {"kind":"emotion", "user_id":snap["user_id"], "items":items, "changed_at":changed_at,
           "last_at":event["at"], "source_ref":event["ref"],
           "reviewed_at":reviewed_at, "review":status, "review_detail":"。".join(details),
           "response":"ease" if ease_preview else decision["response"]}
    if current.get("last_at") and instant(current["last_at"]) > instant(event["at"]):
        new.update(last_at=current["last_at"],source_ref=current.get("source_ref"))
    if current.get("reviewed_at") and instant(current["reviewed_at"]) > instant(reviewed_at):
        new.update({key:current[key] for key in ("reviewed_at","review","response")})
        new["review_detail"]=current.get("review_detail","")
    return [change("subconscious","mood",new)]


def refresh(s,c):
    _current(s,c)


def refresh_clock(s,c):
    # No conversation and no inference are required to advance wall-clock decay.
    row = s.store.role_mind(c)["mood"]
    if not row or row.get("user_id","local-user") != c["user_id"]:
        return {"next_change_at":None}
    _, items, _, _, _ = _current(s,c)
    next_change = dynamics.next_change(items,c["at"])
    return {"next_change_at":next_change.isoformat() if next_change else None}


def refresh_saved(s, role_id):
    ctx = {"role_id":role_id, "at":instant(s.clock()).isoformat()}
    row = s.store.role_mind(ctx).get("mood", {})
    if row.get("items") or row.get("reviewed_at"):
        _current(s, {**ctx, "user_id":row.get("user_id", "local-user")})


def govern_job(s,c,result):
    """Give the actual backend model its own published persona, including on retries."""
    job=result.get("job")
    if not job or not job.get("messages") or job["messages"][0].get("role")!="system":
        return result
    policy=authority({"subconscious":s.store.role_mind(c)})
    first,*remaining=job["messages"]
    instructions=policy+"\n"+first["content"]
    if job.get("profile_kind")=="subconscious":
        instructions+=("\n只有多次公开整理支持长期改进时，可在 fields.method 提议一条工作方法。"
                       "可选："+"/".join(METHODS)+"。可在 fields.working_style 中一并选择适合自己整理资料的风格（"+
                       "、".join(WORKING_STYLES)+"）。若多次独立的真实互动还支持调整你判断情绪持续时间的原则，"
                       "可一并提交 fields.recovery_policy，可选 "+"、".join(dynamics.POLICIES)+"。"
                       "不够稳定则省略。不能依据彩蛋、一次评价或情绪修改最高意志。")
    return {**result, "job":{**job, "messages":[{**first,"content":instructions},*remaining]}}


def review_will(c,snap,proposed,sources):
    """A model proposal changes its own method only after independent, living public evidence."""
    method=proposed.get("fields",{}).get("method")
    if not isinstance(method,str) or method not in METHODS:
        return []
    prior=snap["subconscious"].get("will",{})
    style=proposed.get("fields",{}).get("working_style")
    if not isinstance(style,str) or style not in WORKING_STYLES:
        style=prior.get("style")
    old_policy=prior.get("recovery_policy",dynamics.DEFAULT_POLICY)
    recovery=proposed.get("fields",{}).get("recovery_policy",old_policy)
    if not isinstance(recovery,str) or recovery not in dynamics.POLICIES:
        recovery=old_policy
    if prior.get("at") and instant(c["at"])-instant(prior["at"])<timedelta(days=7):
        return []
    cited=proposed.get("evidence_refs",[])
    used={ref for entry in prior.get("history",[]) for ref in entry.get("refs",[])}
    revoked=set(snap.get("profiles",{}).get("current",{}).get("revoked_refs",[]))
    refs=set()
    days=set()
    notes=set()
    affect_refs, affect_notes, affect_days = set(), set(), set()
    for source in sources:
        if not (source.get("ref") in cited and source.get("ref") not in used and source.get("role_id")==c["role_id"] and source.get("kind")=="reflection"
                and source.get("origin")=="worker" and source.get("speaker")=="worker" and source.get("confirmed")):
            continue
        for link in source.get("observations",[]):
            memory=snap["memories"].get(link["memory_id"],{})
            if (memory.get("kind")!=METHOD_KINDS[method] or memory.get("status")!="current"
                    or memory.get("storage")!="active" or link.get("content_digest")!=digest([memory["kind"],memory["body"]])):
                continue
            for ref in link["refs"]:
                evidence=snap["evidence"].get(ref,{})
                if (ref not in refs and ref not in revoked and evidence.get("origin")=="main" and evidence.get("speaker")=="user"
                        and evidence.get("status","current")=="current" and evidence.get("role_id")==c["role_id"]
                        and evidence.get("user_id","local-user")==c.get("user_id","local-user")
                        and evidence.get("completed") is not False and instant(evidence["at"])<=instant(c["at"])):
                    refs.add(ref)
                    days.add(instant(evidence["at"]).astimezone().date())
                    notes.add(source["ref"])
                    text = evidence.get("text","")
                    if recovery != old_policy and mood_evidence.supports_recovery(memory,ref,text):
                        affect_refs.add(ref)
                        affect_notes.add(source["ref"])
                        affect_days.add(instant(evidence["at"]).astimezone().date())
    if min(len(notes),len(refs))<3 or len(days)<2:
        return []
    if min(len(affect_refs),len(affect_notes)) < 3 or len(affect_days) < 2:
        recovery=old_policy
    if method in prior.get("methods",[]) and style==prior.get("style") and recovery==old_policy:
        return []
    history=[*prior.get("history",[]),{"at":c["at"],"method":method,"style":style,
                                     "recovery_policy":recovery,"refs":sorted(notes)}]
    methods=list(dict.fromkeys([*prior.get("methods",[]),method]))
    return [change("subconscious","will",{"kind":"will","methods":methods,"style":style,
                                         "recovery_policy":recovery,"at":c["at"],"history":history})]
