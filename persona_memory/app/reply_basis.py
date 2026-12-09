"""Receipts for what a completed public reply actually used, reopened against current evidence."""
import re
from .common import change,require,stable_id


def hidden(s,c):
    return s.store.hidden_targets(c)


def capture(s,c,event,turn,shown,delivered=None,injected_hot_ids=None,injected_care_ids=None):
    from .hot_memory import mentioned,revalidate_offered
    from . import crisis_guard
    basis=[]
    state=event.get("prepared",{}).get("care_state") or {}
    record=state.get("record_id")
    if state.get("active") and isinstance(injected_care_ids,list) and record in injected_care_ids:
        care=crisis_guard.witness(s,c,record)
        if care:
            basis.append({"kind":"关怀提醒","target":record,"ref":care["ref"],"interpretation":crisis_guard.HINT})
    visible=event.get("prepared",{}).get("hot_memory",{}).get("top_memories",[])
    if visible and isinstance(injected_hot_ids,list):
        offered=revalidate_offered(s,c,visible,injected_hot_ids)
        for item in visible:
            mid=item["memory_id"]
            if mid not in offered:
                continue
            # A paraphrase can disclose an offered card without proving a panel citation.
            turn.setdefault("hot_context_sources",[]).append({"target":mid,"ref":item["source_ref"]})
            body=item.get("body","").rstrip("。！？!? ")
            faithful=body.startswith("我") and not body.startswith("我们") and len(body)>3 and "你"+body[1:] in turn["assistant_text"]
            compact = offered[mid].get("compact_body")
            compact_mentioned = bool(compact and mentioned(turn["assistant_text"],{**item,"body":compact}))
            if mentioned(turn["assistant_text"],item) or compact_mentioned or faithful:
                basis.append({"target":mid,"ref":item["source_ref"],"kind":"热记忆","interpretation":"本轮回复提到了这条热记忆。"})
    if shown:
        basis.append({"target":shown["id"],"ref":shown["source_ref"],"kind":"回访",
                      "interpretation":"由这条计划推断此时可以问候，结果当时未知。"})
    prepared=event.get("prepared",{})
    from .mood_evidence import direct_context, valid_quote
    causes=prepared.get("emotion_causes",[])
    asked=bool(prepared.get("mood_cause_visible") or event.get("mood_question"))
    if asked and isinstance(delivered,list):
        offered={(v["ref"],v["label"]) for v in delivered if isinstance(v,dict)
                 and isinstance(v.get("ref"),str) and isinstance(v.get("label"),str)}
        causes=[v for v in causes if (v["ref"],v["label"]) in offered]
    label=(event.get("mood_question") or {}).get("label")
    if asked and label:
        causes=[v for v in causes if v["label"]==label] or causes
    muted=hidden(s,c) if causes else set()
    answer=turn["assistant_text"].strip()
    for cause in causes:
        ref,words=cause["ref"],cause.get("quote")
        anchor=cause.get("event_ref",ref)
        if not answer or not words or {ref,anchor} & muted or not (asked or cause["label"] in answer or words in answer):
            continue
        if anchor!=ref:
            original=s.store.mood_witness(c,anchor) or {}
            if not original.get("text") or original.get("restricted"):
                continue
        if ref==event["ref"]:
            hit={"text":event["text"],"at":event["at"]}
        else:
            hit=s.store.mood_witness(c,ref) or {}
        if (hit.get("restricted") or hit.get("at")!=cause["at"] or
                not valid_quote(direct_context(hit.get("pasted_text_intro",hit.get("text",""))),words)):
            continue
        basis.append({"target":ref,"ref":ref,"event_ref":anchor,"literal":words,"kind":"情绪原因",
                      "interpretation":cause["label"]+"。"+cause["reason"]})
    verified=prepared.get("verified_answer") or {}
    mids=list(dict.fromkeys(i.get("memory_id") for i in event.get("seen",[]) if isinstance(i,dict) and i.get("memory_id")))
    mids.extend(event.get("association_refs",{}))
    mids.extend(event.get("seen_attachments",[]))
    if verified.get("kind")=="identifier" or verified.get("kind")=="field":
        mids.extend(verified.get("memory_ids",[]))
    for row in s.store.get_records(c,mids) if mids else ():
        mid=row["memory_id"]
        if row.get("storage")!="active" or row.get("status")!="current": continue
        if row.get("attachment") and mid in event.get("seen_attachments",()):
            hit=s.store.mood_witness(c,row["source"]["ref"])
            if hit and not hit.get("restricted") and not row.get("attachment_hidden"):
                inline=row["attachment"].get("host_type")=="inline_text"
                basis.append({"target":mid,"ref":row["source"]["ref"],"kind":"长文本摘录" if inline else "附件",
                              "interpretation":"本轮查阅了用户分享的长文本片段。" if inline else "本轮查阅了上传附件的内容。"})
            continue
        if mid in event.get("plan_history",{}):
            from persona_memory.consolidation.atomic import clocks
            for old in s.store.previous_plan_times(c,mid):
                if old in event["plan_history"][mid] and tuple(map(int,old["time"][11:16].split(":"))) in clocks(answer):
                    basis.append({**old,"kind":"原计划","interpretation":"回复对照了这个计划更新前的时间。"})
        actual = event.get("quote_material", {}).get(mid)
        if actual:
            if actual["literal"] in turn["assistant_text"]:
                hit = s.store.quote_witness(c, mid, actual["ref"], actual["literal"])
                if hit:
                    basis.append({"target":mid, "ref":actual["ref"], "literal":actual["literal"],
                                  "kind":"原话来源", "interpretation":"回复引用了可核对的历史发言。"})
            continue
        for ref in row.get("evidence_refs",[]):
            hit=s.store.mood_witness(c,ref)
            if not hit or not hit.get("text") or hit.get("restricted"): continue
            clues=[a["value"] for a in row.get("attributes",[]) if isinstance(a.get("value"),str) and a.get("evidence")==ref]
            if row.get("entry_role")=="plan" and row.get("canonical_text") and row.get("event_time"):
                from persona_memory.consolidation.atomic import clocks, plan_mentions
                minute=tuple(map(int,row["event_time"][11:16].split(":")))
                if minute in clocks(answer) and (plan_mentions(answer,row) or plan_mentions(event["text"],row)):
                    clues.append(answer)
            title=event.get("book_title_material",{}).get(mid)
            if title and title in hit.get("pasted_text_intro",hit["text"]):
                clues.append(title[1:-1] if len(title)>3 else title)
            clues.extend(x for x in re.split(r"[。！？!?\n]",hit["text"]) if 3<=len(x)<=90)
            if hit.get("speaker","user")=="user":
                clues.extend("你"+v[1:] for v in list(clues) if v.startswith("我") and not v.startswith("我们"))
            if any(word in turn["assistant_text"] for word in clues if word):
                kind="关联记忆" if mid in event.get("association_refs",{}) else "长期记忆"
                basis.append({"target":mid,"ref":ref,"kind":kind,"interpretation":"回复采用了这条记录中的内容。"})
                break
    for ref in event.get("speech_refs",[]):
        basis.append({"target":ref,"ref":ref,"kind":"对话记录","interpretation":"对照了发言时间或内容。"})
    return list({(item["target"],item["ref"],item["kind"]):item for item in basis}.values())[:8]


def correction_signal(text):
    if re.search(r"[?？]|假如|假设|如果|要是|是不是|会不会|有没有|是否",text):
        return False
    return bool(re.match(r"^\s*(?:(?:不对|等等|不是)[，,！!。 ]*)?(?:你(?:记错|搞混|弄错)了|不是这样|我(?:可|根本)?没(?:有)?说过(?:这个|这话|那句话)|不对[，, ]*我从没|我从没(?:有)?(?:说|去|做)过)",text))


def attribution(s,c,row,target=None):
    basis=row.get("memory_basis")
    if basis is None:return "unknown", []
    if not basis:return "model_fault", []
    cards=[i for i in basis if i.get("kind") in ("长期记忆","热记忆","关联记忆","原话来源")
           and (target is None or i["target"]==target)]
    if not cards:return "unknown", []
    records={m["memory_id"]:m for m in s.store.get_records(c,[i["target"] for i in cards])}
    matched=[]
    mismatch=False
    answer=row["assistant_text"]
    def normalize(value):
        return re.sub(r"[\s。！？!?，,、：:“”「」]", "", value).removeprefix("〔用户发言〕")
    for item in cards:
        m=records.get(item["target"])
        if not m or m.get("storage")!="active" or m.get("status")!="current":continue
        hit=s.store.mood_witness(c,item["ref"])
        if not hit or hit.get("restricted") or not hit.get("text") or item["ref"] not in m.get("evidence_refs",[]):continue
        clues=[m.get("body","")]
        clues.extend(a["value"] for a in m.get("attributes",[]) if isinstance(a.get("value"),str)
                     and a.get("evidence")==item["ref"] and a["value"] in hit["text"])
        cause=normalize(m.get("body",""))
        if item.get("literal") and item["literal"] in hit["text"] and normalize(item["literal"]) in cause:
            clues.append(item["literal"])
        # Keep speaker and polarity. A shared topic alone does not establish faithful use.
        clauses=[normalize(v) for v in re.split(r"[。！？!?；;\n]",answer) if v.strip()]
        fits=False
        for raw in clues:
            clue=normalize(raw)
            if len(clue)<2:continue
            forms={clue}
            if clue.startswith("我") and hit.get("speaker","user")=="user":
                forms={"你"+clue[1:]}
                if re.search(r"(?:你|您).{0,8}(?:说|提过).{0,2}[“「『\"]"+re.escape(raw.rstrip("。")),answer):
                    forms.add(clue)
            for form in forms:
                if any(form in v and not re.search(r"(?:不是|并非|没有|没|不)$",v.split(form,1)[0]) for v in clauses):
                    fits=True
        if m.get("entry_role")=="plan" and m.get("event_time"):
            from persona_memory.consolidation.atomic import clocks,plan_mentions
            minute=tuple(map(int,m["event_time"][11:16].split(":")))
            fits=minute in clocks(answer) and (plan_mentions(answer,m) or plan_mentions(row.get("user_text",""),m))
        if fits:matched.append(item["target"])
        elif re.search(r"你(?:的|是|曾|当|上次|之前|以前|喜欢|不喜欢|爱|不爱|住|把|放|用|养|亲口)|我(?:记得|喜欢|住)|原话|我们.{0,4}一起",answer):
            mismatch=True
    if matched and mismatch:return "unknown", []
    if matched:return "memory_fault",list(dict.fromkeys(matched))
    return ("model_fault" if mismatch else "unknown"),[]


def mark_cards(c,feedback,targets,edits):
    marked={}
    for target in targets:
        key=stable_id("feedback",c["user_id"],target)
        old=feedback.get(key,{})
        if old.get("wrong"):continue
        version=old.get("wrong_version",0)+1
        edits.append(change("feedback",key,{**old,"target":target,"user_id":c["user_id"],
                                            "wrong":True,"wrong_version":version}))
        marked[target]=version
    return marked


def panel(s,c,p):
    action=p.get("action","read")
    require(action in ("read","mute","wrong","unmute","unwrong") and isinstance(p.get("session"),str)
            and isinstance(p.get("message"),str) and p["session"] and p["message"],"需要选定一条对话回复")
    row=s.store.turn_by_assistant_message(c,p["session"],p["message"])
    if not row:
        require(action=="read","这条回复没有可编辑的依据","not_found")
        return {"items":[],"tracked":False,"attribution":"unknown"}
    snap = s.snapshot(c) if action != "read" else None
    feedback=s.store.records(c,"feedback")
    targets=[]
    unavailable=set()
    result=[]
    for item in row.get("memory_basis",[]):
        from .crisis_guard import witness
        hit=(witness(s,c,item["target"]) if item["kind"]=="关怀提醒" else
             s.store.quote_witness(c,item["target"],item["ref"],item["literal"]) if item.get("kind")=="原话来源"
             else s.store.mood_witness(c,item["ref"]))
        if item["kind"]=="原计划":
            old=next((h for h in s.store.previous_plan_times(c,item["source_card"])
                      if h["ref"]==item["ref"] and h["target"]==item["target"] and h["literal"]==item["literal"]),None)
            hit={**old,"text":old["literal"]} if old else None
        flag=feedback.get(stable_id("feedback",c["user_id"],item["target"]),{})
        if item["kind"]=="情绪原因":
            from .mood_evidence import direct_context, valid_quote
            anchor=item.get("event_ref",item["ref"])
            if anchor!=item["ref"]:
                root=s.store.mood_witness(c,anchor) or {}
                if not root.get("text") or root.get("restricted") or anchor in hidden(s,c):
                    hit=None
            if flag.get("mute") or (hit and item.get("literal") and not valid_quote(
                    direct_context(hit.get("pasted_text_intro",hit.get("text",""))),item["literal"])):
                hit=None
        if not hit or not hit.get("text") or hit.get("restricted"):
            if flag:
                unavailable.add(item["target"])
                if flag.get("mute") or flag.get("wrong"):
                    result.append({"target":item["target"], "kind":item["kind"], "unavailable":True,
                                   "muted":bool(flag.get("mute")), "wrong":bool(flag.get("wrong")),
                                   "mute_version":flag.get("mute_version",0), "wrong_version":flag.get("wrong_version",0)})
            continue
        targets.append(item["target"])
        result.append({**item,"quote":item["literal"] if item["kind"]=="情绪原因" and item.get("literal") else hit["text"][:320],"at":hit["at"],"project":hit["project"],
                       **({"speaker":hit["speaker"]} if "speaker" in hit else {}),
                       "session":hit["session_id"],"muted":bool(flag.get("mute")),"wrong":bool(flag.get("wrong")),
                       "mute_version":flag.get("mute_version",0),"wrong_version":flag.get("wrong_version",0)})
    reply_id=row["turn_ref"]
    selected=p.get("target")
    fault,used=attribution(s,c,row,selected if selected!=reply_id else None)
    if action=="read":
        reply_feedback = feedback.get(stable_id("feedback",c["user_id"],reply_id),{})
        return {"attribution":reply_feedback.get("attribution",fault),"tracked":"memory_basis" in row,"items":result,"first_reply_ms":row.get("first_reply_ms"),
                "wrong":bool(reply_feedback.get("wrong")), "wrong_version":reply_feedback.get("wrong_version",0)}
    target=p.get("target") or reply_id
    flag = action.removeprefix("un")
    existing = feedback.get(stable_id("feedback",c["user_id"],target),{})
    if target in unavailable and action == "wrong" and existing.get("wrong"):
        return panel(s,c,{**p,"action":"read"})
    require(target in targets or target in unavailable and action.startswith("un") or target==reply_id and flag=="wrong","当前回复无此依据","denied")
    if flag=="wrong" and fault=="model_fault" and not (action=="unwrong" and existing.get("wrong")):
        target=reply_id
    key=stable_id("feedback",c["user_id"],target)
    value=feedback.get(key,{})
    desired = action == flag
    version_field = flag + "_version"
    version = value.get(version_field, 0)
    expected = p.get("expected_version")
    require(expected is None or type(expected) is int and expected >= 0, "反馈版本无效")
    if bool(value.get(flag)) != desired:
        require(expected is None or expected == version, "反馈已变更，请重新打开", "conflict")
        revised = {**value, "user_id":c["user_id"], "target":target, flag:desired, version_field:version+1}
        care=any(i["kind"]=="关怀提醒" and i["target"]==target for i in row.get("memory_basis",()))
        if care:
            revised["care_feedback_at"]=c["at"]
        edits = [change("feedback", key, revised)]
        if not care and action == "unmute" and version == 0:
            previous = s.store.followup_before_panel_mute(c, target, key)
            if previous:
                edits.append(change("followups", target, previous))
        if action=="wrong":
            revised["attribution"]=fault
            if target==reply_id and used:
                revised["corrected_cards"]=mark_cards(c,feedback,used,edits)
        if action=="unwrong" and target==reply_id:
            for card,ver in value.get("corrected_cards",{}).items():
                k=stable_id("feedback",c["user_id"],card)
                v=feedback.get(k,{})
                if v.get("wrong") and v.get("wrong_version")==ver:
                    edits.append(change("feedback",k,{**v,"wrong":False,"wrong_version":ver+1}))
            revised.pop("corrected_cards",None)
            revised.pop("attribution",None)
        op = stable_id("reply-feedback-state",c["user_id"],reply_id,target,flag,version,desired)
        case = None
        if flag == "wrong":
            from .regression_capture import stage
            case = stage(s, c, row, target, revised, edits, desired, used if target == reply_id else ())
        s.commit(c,op,snap,edits,regression_case=case,
                 correction_metric="user_correction_"+fault if action=="wrong" and fault!="unknown" else None)
        if flag=="mute" and any(i.get("kind")=="情绪原因" and target in (i["ref"],i.get("event_ref")) for i in row.get("memory_basis",())):
            from .inner_life import refresh
            refresh(s,c)
        if target.startswith("media-"):
            s.export(c["role_id"])
    from .hot_memory import refresh_snapshot
    refresh_snapshot(s,{**c,**{k:row[k] for k in ("project_id","project_name") if k in row}},
                     unmuted=target if action=="unmute" and not any(i["kind"]=="关怀提醒" and i["target"]==target for i in result) else None)
    return panel(s,c,{**p,"action":"read"})
