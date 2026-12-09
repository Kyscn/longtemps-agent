import re
from .common import change, require, stable_id


def egg_binding(snap,c):
    matches = [b for b in snap.get("bindings",{}).values() if b.get("state") == "egg"
               and b.get("egg_session_id") == c["session_id"] and b.get("role_id") == c["role_id"]
               and b.get("library_user","local-user") == c.get("user_id","local-user")]
    require(len(matches)==1, "未绑定彩蛋会话","denied")
    return matches[0]


def target(s,c,e,b,hint=None):
    """仅在真实用户指明且唯一匹配的既有公开事件上建立授权。"""
    text = e["text"]
    turns = [t for t in s.store.records(c,"turns").values() if t["user_event_ref"] != e["ref"]
             and t.get("user_id","local-user")==c.get("user_id","local-user")]
    seen = {t["user_event_ref"]: t["user_text"] for t in turns if not
            re.search(r"回忆|恢复|放回|退出|哪[家个]|什么|[？?]",t["user_text"])}
    if isinstance(hint,dict):
        hint = hint.get("text") or hint.get("entity") or hint.get("user_event_ref")
    clues = re.findall(r"[「“『](.{2,100}?)[」”』]",text)
    if isinstance(hint,str) and len(hint)>=2 and hint in text:
        clues.append(hint)
    for term in clues:
        found = [ref for ref,utterance in seen.items() if term in utterance or term == ref]
        if len(found) == 1:
            return found[0],"same" if not b or b.get("target_event_id") == found[0] else "unrelated"
    from persona_memory.retrieval.api import build_query
    parsed = build_query(text,{"at":c["at"]},[])
    for clue in [*parsed["entities"],*parsed["scene_cues"]]:
        matching = [ref for ref,old in seen.items() if clue in old]
        if len(matching)==1:
            return matching[0],"same" if not b or b.get("target_event_id") in (None,matching[0]) else "unrelated"
    # 从过去公开事件中识别对象，可匹配用户以自然命令开头的完整问句。
    hits = [ref for ref,utterance in seen.items() if any(
            name in text for name in build_query(utterance,{"at":c["at"]},[])["entities"])]
    if len(hits)==1:
        return hits[0], "same" if not b or b.get("target_event_id") in (None,hits[0]) else "unrelated"
    if b and b.get("target_event_id") and re.search("那家店|那家面馆|那次|同一件事|这件事",text):
        return b["target_event_id"],"same"
    if re.search("回忆(?:一下|这件事|那件事)",text):
        last = max((t for t in turns if t["session_id"]==c["session_id"]),key=lambda t:t["turn"],default={})
        focus = last.get("discussed_event_ref")
        if focus in seen:
            return focus,"same"
    return None, "unrelated" if re.search("换个|换话题|聊聊|说说别的",text) else "ambiguous"


def stepped(s,c,e,snap,intent,hint=None):
    from persona_memory.sessions.api import transition as step
    b = egg_binding(snap,c) if c["origin"]=="egg" else snap["bindings"].get(c["session_id"])
    if b and b.get("state")=="egg":
        require(b.get("library_user","local-user")==c["user_id"],"会话属于其他用户","denied")
    if b and b.get("state") in ("recall_once","recall_continuous") and b.get("service_instance") != s.instance:
        b = None
    recall = bool((b or {}).get("recall_mode")) or bool(re.search("回忆|存封",e["text"]))
    ref, relation = target(s,c,e,b,hint) if recall else (None,"ambiguous")
    cursor = (b or {}).get("cursors",{}).get(c["session_id"],{})
    seq = cursor.get("seq",0)+1
    if cursor.get("ref")==e["ref"]:
        seq = cursor["seq"]
    event = {**c,"speaker":"user","user_text":e["text"],"user_event_ref":e["ref"],"turn_seq":seq,
             "target_event_id":ref,"relation":relation,"intent":intent,
             "egg_session_id":(b or {}).get("egg_session_id") or stable_id("egg",c["role_id"],c["session_id"])}
    binding = step(b,event,c["at"])
    binding["service_instance"] = s.instance
    binding["library_user"] = c["user_id"]
    return binding


def persist(s,c,snap,b,op,r):
    main = b.get("main_session_id") or c["session_id"]
    changes,exports = [change("bindings",main,b)],[]
    if b["state"]=="egg" and "current" not in snap["subconscious"]:
        changes.append(change("subconscious","current",{"kind":"profile","status":"current",
                              "source":"service_default","text":"我负责核对并整理这位角色的记忆。"}))
        exports.append({"object_kind":"subconscious","object_id":"current"})
    return s.commit(c,op,snap,changes,exports=exports,result=r)


def advance_event(s,c,e,snap):
    old = snap["bindings"].get(c["session_id"])
    if not old or old.get("user_event_ref")==e["ref"]:
        return
    if old.get("state") == "egg":
        require(any(word in e["text"] for word in ("退出","返回","离开")), "请使用已绑定彩蛋会话","denied")
        return
    if old.get("state") in ("recall_once","recall_continuous"):
        b = stepped(s,c,e,snap,"continue")
        persist(s,c,snap,b,stable_id("advance",c["session_id"],e["ref"]),{})


def transition(s,c,p):
    e = s.event(c,p["user_event_ref"])
    snap = s.snapshot(c)
    aliases = {"recall_continue":"recall_continuous","egg_enter":"enter_egg","egg_exit":"exit","followup":"continue"}
    intent = aliases.get(p["intent"],p["intent"])
    b = stepped(s,c,e,snap,intent,p["target_hint"])
    r = {"state":b["state"],"remaining_turns":b["remaining_turns"]}
    if b["state"]=="egg":
        r["egg_session_id"] = b["egg_session_id"]
    return persist(s,c,snap,b,p["op_id"],r)


def egg_route(s,c,p):
    """Resolve this host session's own route, including bindings made by older plugins."""
    action = p["action"]
    require(action in ("locate","enter","exit"), "未知彩蛋操作")
    snap = s.snapshot(c)
    sid = c["session_id"]
    if c["origin"] == "egg":
        matches = [row for row in snap["bindings"].values()
                   if row.get("role_id")==c["role_id"] and row.get("egg_session_id")==sid]
        require(len(matches)==1, "没有绑定的彩蛋会话","denied")
        binding = matches[0]
    else:
        binding = snap["bindings"].get(sid,{})
    if binding:
        require(binding.get("library_user","local-user")==c["user_id"],"会话属于其他用户","denied")
    parent = binding.get("main_session_id") or sid
    active = binding.get("state")=="egg"
    route = {"main_session_id":parent, "egg_session_id":binding.get("egg_session_id") if active else None}
    if action=="locate":
        return route
    require(isinstance(p.get("op_id"),str) and p["op_id"], "缺少操作标识")
    if (action=="enter")==active:
        return s.commit(c,p["op_id"],snap,[],result=route)
    require(action=="exit" or c["origin"]=="main", "请从原聊天重新进入彩蛋","denied")
    # Register the user's slash command without running the public or private chat
    # preparation. In particular, leaving an egg must never request a model reply.
    event = s.register(c,{"user_event_ref":sid+"/"+c["turn_id"],
                          "user_text":"进入彩蛋" if action=="enter" else "退出彩蛋"})
    updated = stepped(s,c,event,snap,"enter_egg" if action=="enter" else "exit")
    route["egg_session_id"] = updated["egg_session_id"] if updated["state"]=="egg" else None
    return persist(s,c,snap,updated,p["op_id"],route)


def access(s,c,e,snap):
    from persona_memory.sessions.api import authorize
    b = egg_binding(snap,c) if c["origin"]=="egg" else snap["bindings"].get(c["session_id"],{})
    request = {**c,"user_event_ref":e["ref"],"scope":"archive_scoped","purpose":"deep_reply",
               "target_event_id":b.get("target_event_id"),"grant_id":b.get("grant_id"),
               "main_session_id":b.get("main_session_id",c["session_id"])}
    require(b.get("service_instance")==s.instance and authorize(b,request,c["at"])["allowed"],
            "没有本轮授权","denied")
    return {**c,"access":request,"user_event_ref":e["ref"]},b


def prepare(s,c,p):
    from persona_memory.retrieval.api import build_query, select
    e = s.event(c,p["user_event_ref"])
    snap = s.snapshot(c)
    ac,b = access(s,c,e,snap)
    job_id = stable_id("recall",s.instance,c["role_id"],c["session_id"],e["ref"],p["query"],snap["epoch"])
    prior = s.recall_jobs.get(job_id)
    if prior:
        return {"job":prior[3]}
    spec = build_query(e["text"],{**p["query"],"at":c["at"]},[])
    archive = s.store.archive_candidates(ac,spec,c["at"])
    active = s.store.active_candidates(c,spec,c["at"])
    def visible(row):
        a = row.get("memory",row).get("attachment")
        return not a or a.get("source_user")==c["user_id"]
    archive, active = [r for r in archive if visible(r)], [r for r in active if visible(r)]
    allowed = [r.get("memory",r)["memory_id"] for r in archive]
    opts = {**c,"mode":"deep","phase":"tool","scope":"archive_scoped","archive_ids":allowed,
            "deep_serializer":lambda m,_: "[scoped_archive]\n"+m["body"],
            "allowed_tiers":["P0","P1","P2"]}
    budget = e.setdefault("recall_budget",{"max_items":6,"max_tokens":900,"used_items":0,"used_tokens":0})
    seen = e.setdefault("recall_seen",[])
    sel = select(spec,archive+active,[],seen,budget,opts)
    seen.extend(sel["seen_updates"])
    budget["used_items"] += len(sel["public_items"])
    budget["used_tokens"] += sel["token_count"]
    # 公开答复仅允许用户本轮所问、有原话依据的单个属性，独立请求可见相关原文。
    asked = spec.get("asked_key")
    refs, messages, answers = [], [], []
    accepted = {v["memory_id"]:item["text"] for v,item in zip(sel["seen_updates"],sel["public_items"])}
    attributes = {v["memory_id"]:v.get("answer_attributes",[]) for v in sel["trace"]["candidates"] if v.get("selected")}
    for r in archive+active:
        m = r.get("memory",r)
        if m["memory_id"] not in accepted:
            continue
        attrs = attributes.get(m["memory_id"],[])
        for a in attrs:
            val = str(a["value"])
            answers.append(f"那家店叫{val}。" if asked=="venue_name" else val)
        refs.append(m["memory_id"])
        archived = m["storage"]=="archived"
        messages.append({"role":"user","source":"scoped_archive" if archived else "approved_context",
                         "source_ref":m["memory_id"],"target_event_id":b["target_event_id"],"role_id":c["role_id"],
                         "content":m["body"] if archived else accepted[m["memory_id"]]})
    messages.append({"role":"user","source":"current_user","content":e["text"]})
    job = {"job_id":job_id,
           "role_id":c["role_id"],"purpose":"deep_reply","target_event_id":b["target_event_id"],
           "source_refs":refs,"messages":messages,"public_answers":list(dict.fromkeys(answers)),
           "expected_epoch":snap["epoch"],"output_kind":"public_answer"}
    s.recall_jobs[job["job_id"]] = (c["session_id"],c["turn_id"],e["ref"],job)
    return {"job":job}


def complete(s,c,p):
    saved = s.recall_jobs.get(p["job_id"])
    require(saved and saved[:2] == (c["session_id"],c["turn_id"]), "没有可交付的回忆","denied")
    e = s.event(c,saved[2])
    snap = s.snapshot(c)
    access(s,c,e,snap)
    job = saved[3]
    require(job["role_id"]==c["role_id"] and snap["epoch"] == job["expected_epoch"],"回忆已过期","conflict")
    output = p["output"]
    ans = output.get("public_answer") if isinstance(output,dict) else output
    published = ans if ans in job["public_answers"] else "我想不起来了。"
    if c["origin"]=="egg":
        e["recall_public_answer"] = published
    return {"public_answer":published}


def restore_rows(s,c,e,snap,hint,action):
    # 恢复必须由本人点明此前的真实事件。内部查询只取有该事件依据的条目。
    ref,_ = target(s,c,e,None,hint)
    from persona_memory.sessions.intent import is_indirect
    indicators = {"restore":"恢复|移回|放回","pin":"置顶|记牢|牢牢记住","confirm":"确认|确实|的确|我记得"}
    if (not ref or is_indirect(e["text"]) or e["text"].rstrip().endswith(("?","？")) or
            not re.search(indicators[action],e["text"])):
        return []
    return s.store.for_restore({**c,"access":{**c,"scope":"manual_restore","target_event_id":ref}},ref)


def egg_summary(c,previous,current):
    session = c["session_id"]
    history = sorted((r for r in previous.values() if r.get("session_id")==session
                      and r.get("user_id","local-user")==c["user_id"]),key=lambda t:t["turn"])
    history.append(current)
    # 保留本场开头及最近的线索，每个摘录都可按引用回到本场原录。
    sample = history if len(history)<=9 else [history[0],*history[-8:]]
    parts = [{"ref":t["turn_ref"],"turn":t["turn"],
              "text":f"第{t['turn']}回，用户「{t['user_text'][:64]}」，角色「{t['assistant_text'][:96]}」。"}
             for t in sample]
    return stable_id("egg-summary",session), {"kind":"egg_summary","origin":"egg","egg_session_id":session,
           "session_id":session,"turn_count":current["turn"],"at":c["at"],"excerpts":parts,
           "source_refs":[s["ref"] for s in parts],"text":"\n".join(s["text"] for s in parts)}


def egg_requested_materials(s,c,e,snap,history):
    """Route optional, specifically requested public materials into this egg only."""
    from persona_memory.sessions.intent import is_indirect
    from persona_memory.retrieval.api import build_query,select
    from .librarian import muted_sources,safe_turn
    from .reflections import asks_about_reflections, reflection_followup, reflection_material
    text = e["text"]
    if is_indirect(text):
        return []
    result = []
    def add(source,ref,body):
        if isinstance(body,str) and body.strip():
            result.append({"role":"user","source":source,"source_ref":ref,"role_id":c["role_id"],"content":body})
    reflection = asks_about_reflections(text)
    if reflection_followup(text) and history:
        reflection = asks_about_reflections(history[-1].get("user_text", ""))
    if reflection:
        add("reflection_note", stable_id("observations", c["role_id"], snap["epoch"]), reflection_material(s,c,snap))
    if not re.search("看|读|查|看看|告诉我|说说",text):
        return result
    if "原则摘要" in text:
        add("principle_summary","current-principles",snap["policy"].get("principle_summary"))
    if "主线" in text and ("原话" in text or "片段" in text):
        blocked = set(snap.get("profiles",{}).get("current",{}).get("revoked_refs",()))
        rows = [r for r in s.store.records(c,"turns").values() if r["user_event_ref"] in text
                and r.get("user_id","local-user")==c["user_id"] and r.get("origin")=="main"
                and r.get("completed") is True and r["user_event_ref"] not in blocked]
        if len(rows)==1:
            r = rows[0]
            hit=safe_turn(s,c,r,muted_sources(s,c))
            if hit:
                add("pointed_main_excerpt",r["user_event_ref"],hit["user"][:400])
    if "活跃记忆" in text or "长期记忆" in text:
        spec = build_query(text,{"at":c["at"]},[])
        rows = s.store.active_candidates(c,spec,c["at"])
        muted=muted_sources(s,c)
        rows=[r for r in rows if r.get("memory",r).get("memory_id") not in muted and
              (refs:=r.get("memory",r).get("evidence_refs")) and not muted.intersection(refs) and
              all((hit:=s.store.mood_witness(c,ref)) and hit.get("text") and not hit.get("restricted") for ref in refs)]
        selected = select(spec,rows,[],[],{"max_items":4,"max_tokens":600,"used_items":0,"used_tokens":0},
                          {**c,"mode":"egg","phase":"tool","scope":"active"})
        for i,item in enumerate(selected["public_items"]):
            add("active_item",stable_id("egg-active",e["ref"],i),item["text"])
    return result


def egg(s,c,p,e,snap):
    from persona_memory.sessions.api import authorize
    from .egg_transcript import verified_reply
    from . import librarian
    b = egg_binding(snap,c)
    if b.get("user_event_ref") != e["ref"]:
        b = stepped(s,c,e,snap,"ordinary")
        persist(s,c,snap,b,stable_id("egg-event",c["session_id"],e["ref"]),{})
        snap=s.snapshot(c)
    req = {**c,"user_event_ref":e["ref"],"scope":"egg","purpose":"egg_reply"}
    require(authorize(b,req,c["at"])["allowed"],"彩蛋未授权","denied")
    subs = snap["subconscious"].get("current",{})
    require(subs.get("text") and subs.get("status","current")=="current","潜意识人设尚未发布","unavailable")
    from .inner_life import authority
    messages = [{"role":"user","source":"published_subconscious","source_ref":"subconscious-current",
                 "role_id":c["role_id"],"content":authority(snap)+"\n"+subs["text"]}]
    history = sorted((t for t in s.store.records(c,"egg_turns").values()
                      if t.get("session_id")==c["session_id"] and t.get("user_id","local-user")==c["user_id"]),
                     key=lambda t:t.get("turn",0))
    e.pop("main_quote_check",None)
    e.pop("catalog_reply",None)
    e.pop("catalog_inventory",None)
    materials=librarian.materials(s,c,e,b,snap)
    if "catalog_reply" not in e and not e.get("catalog_inventory"):
        materials=egg_requested_materials(s,c,e,snap,history)+materials
    has_lookup=any(m["source"] in ("library_user","library_reply","main_lookup_notice") for m in materials)
    refreshed=[]
    verifying_main=False
    if "catalog_reply" not in e and not e.get("catalog_inventory") and not has_lookup and history and librarian.FOLLOW.search(e["text"]):
        refreshed,verifying_main=librarian.verify_previous(s,c,e,b,snap,history)
        existing={(m["source"],m["source_ref"]) for m in materials}
        materials.extend(m for m in refreshed if (m["source"],m["source_ref"]) not in existing)
    e["library_refs"]=list(dict.fromkeys(m["source_ref"] for m in materials if m["source"]=="library_user"))
    if materials: e["consulted_library"]=True
    ready=None
    miss=any(m["source"]=="main_lookup_notice" for m in materials)
    if e["library_refs"] and not miss and re.search("刚刚|刚才|最近|上个对话|上一段|原话和具体时间",e["text"]):
        ready="recent"
    elif not miss and not e["library_refs"] and librarian.PROFILE.search(e["text"]) and not librarian.MAIN.search(e["text"]) and any(m["source"]=="published_persona" for m in materials):
        ready="profile"
    messages.extend(materials)
    # A legacy summary may join the assistant's invention and the user's words in a single
    # string. Retain the same first-turn + recent context, with the original speaker roles.
    excerpts = history if len(history) <= 9 else [history[0], *history[-8:]]
    # Earlier roleplay may repeat a fact that was withdrawn or archived since then.
    if ready or "catalog_reply" in e or e.get("catalog_inventory") or any(m["source"] == "reflection_note" for m in materials):
        excerpts = []
    for t in excerpts:
        for k,role in (("user_text","user"),("assistant_text","assistant")):
            if k=="assistant_text" and (refreshed or t.get("consulted_library")):
                continue
            if t.get(k):
                messages.append({"role":role,"source":"egg_history","source_ref":t["turn_ref"],
                                 "role_id":c["role_id"],"egg_session_id":c["session_id"],"content":t[k]})
    if e.get("recall_public_answer"):
        messages.append({"role":"user","source":"recall_public_answer","source_ref":e["ref"],
                         "role_id":c["role_id"],"content":e["recall_public_answer"]})
    refs = list(dict.fromkeys(m["source_ref"] for m in messages))
    messages.append({"role":"user","source":"current_user","content":e["text"]})
    access_req = {**c,"user_event_ref":e["ref"],"scope":"archive_scoped","purpose":"deep_reply",
                  "target_event_id":b.get("target_event_id")}
    if "catalog_reply" in e:
        checked=e["catalog_reply"]
    elif librarian.NAME.fullmatch(e["text"].strip()):
        checked = "叫我馆员就好。我替这座记忆馆照看藏书，也喜欢陪你翻翻旧事。"
    else:
        checked = None if e.get("catalog_inventory") or e["library_refs"] or verifying_main or librarian.MAIN.search(e["text"]) else verified_reply(e["text"], history)
        if checked and librarian.INTERNAL_WORD.search(checked):
            checked = "这条彩蛋发言含有内部查询标记，我无法向你逐字复述。"
    return {"profile_text":"","rule_topics":[],"public_items":[],
            **({"egg_verified_answer":checked} if checked else {}),
            "recall_available":bool(not checked and not e.get("recall_public_answer") and authorize(b,access_req,c["at"])["allowed"]),
            "budget":{"max_items":4,"max_tokens":600,"used_items":0,"used_tokens":0},
            "egg_job":{"job_id":stable_id("egg-job",c["session_id"],e["ref"]),
                       "purpose":"egg_reply","role_id":c["role_id"],"egg_session_id":c["session_id"],
                       **({"main_quote_check":e["main_quote_check"]} if "main_quote_check" in e else {}),
                       **({"catalog_inventory":True} if e.get("catalog_inventory") else {}),
                       **({"library_ready":ready} if ready else {}),
                       "source_refs":refs,"messages":messages,"output_kind":"public_answer"}}
