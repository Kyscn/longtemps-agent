"""Owner-scoped, disposable projection over committed evidence and turn receipts."""
from contextlib import nullcontext
import json
import re

from . import crisis_guard
from .common import instant, stable_id
from .service import check_persisted_role
from persona_memory.persona.render import effective_at
from persona_memory.store.api import Store


def _json(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def _row(db,c):
    return db.execute("SELECT * FROM hot_memory_snapshots WHERE role=? AND user_id=?",(c["role_id"],c["user_id"])).fetchone()


def _ensure(db,c):
    check_persisted_role(db,c["role_id"])
    db.execute("INSERT OR IGNORE INTO hot_memory_snapshots(role,user_id,cooldown_json,updated_at) VALUES(?,?,?,?)",
               (c["role_id"],c["user_id"],_json({"pending":[]}),c["at"]))


class HotMemoryStore(Store):
    """Publish the cooldown projection in the existing turn transaction, alongside its export."""
    def _queue(self,db,role,requested,updated):
        turns=[turn for (collection,_),(prior,turn) in updated.items() if collection=="turns" and prior is None
               and turn.get("completed") and turn.get("hot_tracking")]
        receipts=super()._queue(db,role,requested,updated)
        for (collection,_),(_,value) in updated.items():
            if collection=="feedback" and value.get("care_feedback_at"):
                crisis_guard.feedback(db,role,value)
        for turn in turns:
            c={"role_id":role,"user_id":turn["user_id"],"at":turn["completed_at"]}
            if turn.get("origin")=="main":
                crisis_guard.completed(db,c,turn)
            update_cooldown_on_append(self,c,mentioned_ids=turn.get("hot_mentions",[]),user_text=turn["user_text"],
                                      turn_counter=None,transaction=db)
        return receipts


def _flags(s,db,c,targets=None):
    if targets is None:
        rows=s.store._records(db,c["role_id"],"feedback").values()
    else:
        keys=(stable_id("feedback",c["user_id"],target) for target in set(targets) if target)
        rows=(s.store._visible_current(db,c["role_id"],"feedback",key) or {} for key in keys)
    return s.store._restricted(db,c["role_id"])[0] | {r["target"] for r in rows if r.get("user_id")==c["user_id"] and (r.get("mute") or r.get("wrong"))}


def _exempt(m):
    from persona_memory.policy.api import high_risk
    return bool(m.get("pinned")), high_risk(m)


def _tail_class(m):
    if m.get("pinned"):
        return "pinned"
    if (m.get("high_risk") or re.search(r"过敏|禁忌|anaphylax|allerg|contraindicat",
            " ".join(str(m.get(key) or "") for key in ("title","body")), re.I)
            or any(a.get("key") in {"allergy","contraindication","medical_limit","medical_restriction","医疗限制","用药禁忌"}
                   for a in m.get("attributes", ()))):
        return "safety"
    return "interaction" if m.get("kind") == "agreement" else "background"


def _compact_rule(body):
    # Only delete literal spans. Never send the first half of a conditional rule.
    intro = re.match(r"^(?:跟你说(?:个|件)?(?:严肃的|正事)|先说好|说好了|提醒一下)(?:[，,](?:一直算数|先说好))?[：:]",body)
    if intro:
        body = body[intro.end():]
    for pattern in (r"你都(?=不许|不能|不要)", r"就算我(?=口头)", r"也(?=不许|必须)", r"才算数(?=[。.!！]?$)"):
        body = re.sub(pattern, "", body)
    return body


def _scope_query(s,db,c,query,recent_public):
    if not re.fullmatch(r"(?:那就|就|那)?(?:照办|照做|按前面说的|按刚才说的|按这个来|这么办|这样做)[吧啊呀。！! ]*", query.strip()):
        return query
    # A short confirmation refers to the latest turn. An intervening private
    # turn or a change of subject must not revive an older public instruction.
    if recent_public is None:
        rows=db.execute(
            "SELECT v.value FROM heads h JOIN versions v USING(role,collection,key,revision) "
            "WHERE h.role=? AND h.collection='turns' AND h.retired=0 "
            "AND json_extract(v.value,'$.session_id')=? AND json_extract(v.value,'$.user_id')=? "
            "AND julianday(json_extract(v.value,'$.completed_at'))<=julianday(?) "
            "ORDER BY json_extract(v.value,'$.turn') DESC LIMIT 1",
            (c["role_id"],c["session_id"],c["user_id"],c["at"]))
        recent_public=[json.loads(row[0]) for row in rows]
    if not recent_public:
        return query
    turn=recent_public[-1]
    if (turn.get("role_id")!=c["role_id"] or turn.get("user_id")!=c["user_id"]
            or turn.get("session_id")!=c["session_id"] or turn.get("project_id")!=c.get("project_id")
            or turn.get("origin")!="main" or not turn.get("completed") or not turn.get("user_record_public")
            or any(turn.get(k) for k in ("private","local_only","sensitive","care_source"))
            or instant(turn["completed_at"])>instant(c["at"])
            or _flags(s,db,c,[turn.get(k) for k in ("turn_ref","user_event_ref","assistant_event_ref")])):
        return query
    witness = s.store._mood_witness(db,c,turn["user_event_ref"]) or {}
    if not witness.get("text") or witness.get("restricted"):
        return query
    return witness["text"]+" "+query


def _in_scope(m, query, at):
    from datetime import date
    cutoff = re.search(r"截[至到]\s*(?:(\d{4})[年-])?(\d{1,2})[月-](\d{1,2})",query)
    if cutoff:
        try:
            day=date(int(cutoff[1] or at[:4]),int(cutoff[2]),int(cutoff[3])).isoformat()
        except ValueError:
            return False
        if any(str(m.get(k) or "")[:10]>day for k in ("first_user_evidence_at","valid_from","effective_from")):
            return False
    if re.search(r"约定|边界|规矩|规则",query) and re.search(r"备份|复述|回顾|列出.{0,5}(?:约定|边界|规矩|规则)|(?:哪些|什么|哪条)(?:长期|既有)?(?:约定|边界|规矩|规则)|(?:约定|规矩)(?:有哪些|是什么)",query):
        return True
    topics = [x for x in (m.get("applicable_topics") or m.get("topics") or []) if x and x!="未归类"]
    if any(t.casefold() in query.casefold() for t in topics):
        return True
    body = (m.get("rule_action") or "")+" "+m["body"]
    if re.search(r"起草|代拟|代写|草拟",body) and re.search(r"对外|发布|发给|发送",body):
        deliverable=r"数据|复盘|报告|结论|结果|稿件|材料|文案|版本"
        external=r"对外|外发|外部|收件人|客户|供应商|主管|发布|发给"
        action=r"起草|润色|撰写|整理|改写|草拟|代写|帮.{0,12}写|(?:帮我|请|打算|准备).{0,12}(?:发给|发送)"
        rule_question=r"边界|约定|规矩|规则|如何执行|允许|禁止|能不能"
        return bool(re.search(external,query) and re.search(deliverable,query)
                    and (re.search(action,query) or re.search(rule_question,query)))
    if re.search(r"夜里|夜间|晚上",body) and "工作" in body:
        return bool(re.search(r"夜里|夜间|晚上|半夜|深夜",query) and re.search(r"工作|项目|进度|加班",query))
    if re.search(r"辞职|转行|辞了",body):
        return bool(re.search(r"辞职|离职|转行|跳槽|换工作",query))
    from persona_memory.retrieval.lexical import terms
    return any(len(t)>=3 and t in query for t in terms(body) if t not in {"一直算","直算数","以后都","的时候","的时候我","不要再","你不要"})


def _eligible(s,db,c,m,lineage,hidden):
    from persona_memory.consolidation.graylist import state
    if m.get("user_record") or state(m) != "green":
        return None
    role,user=c["role_id"],c["user_id"]
    mid=m.get("memory_id");src=m.get("source") or {};refs=m.get("evidence_refs") or []
    if (not mid or mid in hidden or not refs or set(refs)&hidden or m.get("role_id",role)!=role or
        m.get("status")!="current" or m.get("storage","active")!="active" or not effective_at(m,c["at"]) or
        m.get("attachment_hidden") or m.get("draft") or m.get("pending_clarification") or m.get("needs_clarification") or
        m.get("confirmed") is False or m.get("kind_status") in ("draft","pending","unconfirmed","uncertain") or
        m.get("evidence_mode") in ("hypothetical","reported","inferred") or m.get("origin","main")!="main" or
        m.get("collection")=="egg_turns" or not isinstance(src,dict) or src.get("origin","main")!="main" or
        src.get("role_id",role)!=role or src.get("user_id",user)!=user or m.get("source_user",user)!=user or
        (m.get("attachment") or {}).get("source_user",user)!=user or
        ((m.get("attachment") or m.get("private")) and not (m.get("source_user") or src.get("user_id") or
                                                           (m.get("attachment") or {}).get("source_user"))) or
        m.get("speaker",src.get("speaker","user"))!="user" or lineage in ("third_party","uncertain") or m.get("owner_role") in ("third_party","uncertain")):
        return None
    deadlines=[m.get("expires_at")]
    if m.get("entry_role")=="plan" or m.get("kind")=="plan":
        deadlines.extend((m.get("event_time"),m.get("event_date")))
    for when in filter(None,deadlines):
        if (when<c["at"][:10] if len(when)==10 else instant(when)<=instant(c["at"])):
            return None
    if m.get("plan_state") not in (None,"active"): return None
    locations=[src,*m.get("source_contexts",())]
    for ref in refs:
        hit=s.store._mood_witness(db,c,ref) or {}
        if (not hit.get("text") or hit.get("restricted") and not hit.get("only_hidden_slice")
                or not any(x["memory_id"]==mid for x,_ in hit.get("memories",()))):
            return None
        source=s.store._visible_current(db,role,"evidence",ref) or {}
        locations.append(source)
    projects={p["project_id"] for p in locations if p.get("project_id")}
    global_scope=m.get("scope") in ("global","every_turn") and not m.get("attachment") and not m.get("private")
    if m.get("scope") == "project":
        from persona_memory.provenance import project_fields, project_visible
        if not project_visible(m, project_fields(c.get("project_id")).get("project_id")):
            return None
    elif not global_scope and projects-{c.get("project_id")}:
        return None
    body=(m.get("canonical_text") or m.get("body") or "").strip()
    if not body: return None
    pinned,risk=_exempt(m)
    stamp=m.get("last_reconfirmed_at") or m.get("first_user_evidence_at")
    age=max(0,(instant(c["at"])-instant(stamp)).total_seconds()/86400) if stamp else 365
    heat=round(4*int(pinned)+2*int(risk)+float(m.get("importance") or .2)+1/(1+age/14),6)
    category=_tail_class(m)
    return dict(tail_class=category, **({"compact_body":_compact_rule(body)} if category=="interaction" else {}),
                memory_id=mid,body=body if category=="interaction" else body[:180],kind=m.get("kind","fact"),heat_score=heat,pinned=pinned,
                high_risk=category=="safety" or (risk and category!="interaction"),source_ref=refs[0],source_refs=list(refs),revision=m.get("revision"))


def revalidate_offered(s,c,items,injected):
    """Reopen only cards actually offered and injected, even after the next refresh."""
    valid={}
    with s.store._transaction() as db:
        for item in items[:3]:
            mid=item["memory_id"]
            if mid not in injected:
                continue
            row=db.execute("SELECT d.value,l.owner_role FROM active_docs d JOIN memory_lineage l "
                           "ON l.role=d.role AND l.memory_id=d.key WHERE d.role=? AND d.key=?",
                           (c["role_id"],mid)).fetchone()
            if not row:
                continue
            memory=json.loads(row[0])
            if memory.get("revision")!=item.get("revision"):
                continue
            hidden=_flags(s,db,c,[mid,*memory.get("evidence_refs",[])])
            current=_eligible(s,db,c,memory,row[1],hidden)
            if current:
                valid[mid]=current
    return valid


def refresh_snapshot(s,c,*,unmuted=None):
    from .inner_life import current_emotion
    # Read the mood outside the write lock, then validate its revision before publishing.
    for attempt in range(3):
        mind=s.store.role_mind(c);rev=mind["mood"].get("revision")
        _,_,causes=current_emotion(s,c,mind)
        items=[{k:v for k,v in x.items() if k in ("label","degree","ref","event_ref","at")} for x in causes]
        role=c["role_id"]
        with s.store._transaction() as db:
            check_persisted_role(db,role)
            epoch=s.store._epoch(db,role)
            if (s.store._visible_current(db,role,"subconscious","mood") or {}).get("revision")!=rev:
                continue
            hidden=s.store._hidden_targets(db,role,c["user_id"]);selected=[]
            for raw,owner in db.execute("SELECT d.value,l.owner_role FROM active_docs d LEFT JOIN memory_lineage l "
                    "ON l.role=d.role AND l.memory_id=d.key WHERE d.role=? AND d.status='current'",(role,)):
                m=json.loads(raw);item=_eligible(s,db,c,m,owner,hidden)
                if item:selected.append(item)
        selected.sort(key=lambda x:(x["tail_class"] not in ("safety","pinned"),-x["heat_score"],x["memory_id"]))
        tone="、".join(x["label"]+"（"+x["degree"]+"）" for x in items) or "平静"
        mood={"items":items,"revision":rev,"emotion_text":tone,"emotion_tone":tone}
        if getattr(s.store, "read_only", False):
            return selected[:3]
        with s.store._transaction(True) as db:
            _ensure(db,c)
            if s.store._epoch(db,role)!=epoch:continue
            row=_row(db,c)
            if unmuted:
                db.execute("UPDATE memory_lineage SET cooldown_until_turn=0 WHERE role=? AND memory_id=?",(role,unmuted))
                cooldown=json.loads(row["cooldown_json"])
                cooldown["pending"]=[mid for mid in cooldown.get("pending",[]) if mid!=unmuted]
                db.execute("UPDATE hot_memory_snapshots SET cooldown_json=? WHERE role=? AND user_id=?",
                           (_json(cooldown),role,c["user_id"]))
            db.executemany("UPDATE memory_lineage SET heat_score=?,updated_at=? WHERE role=? AND memory_id=?",
                           ((x["heat_score"],c["at"],role,x["memory_id"]) for x in selected))
            db.execute("UPDATE hot_memory_snapshots SET snapshot_version=snapshot_version+1,source_epoch=?,mood_json=?,"
                       "top_memories_json=?,updated_at=? WHERE role=? AND user_id=?",
                       (s.store._epoch(db,role),_json(mood),_json(selected[:3]),c["at"],role,c["user_id"]))
            crisis_guard.sync(db,c)
            return _row(db,c)["snapshot_version"]
    return None


def mentioned(answer,item):
    text=answer or ""; body=item.get("body","").strip("。！？!? ")
    return bool(item["memory_id"] in text or body and body in text or any(
        len(piece)>=4 and piece in text for piece in re.split(r"[，。；！？,;!?\n]",body)))


def _engaged(text,m):
    cues=[x for x in (m.get("entities") or []) if isinstance(x,str) and len(x)>=2]
    cues.extend(x for x in (m.get("tags") or []) if isinstance(x,str) and len(x)>=2)
    from persona_memory.retrieval.lexical import terms
    shared=set(terms(m.get("canonical_text") or m.get("body","")))&set(terms(text))
    return any(x in text for x in cues) or any(len(x)>=3 for x in shared)


def update_cooldown_on_append(s,c,*,mentioned_ids,user_text,turn_counter,transaction=None):
    """Advance once in the same SQLite transaction that first creates the completed turn."""
    store=getattr(s,"store",s)
    with (nullcontext(transaction) if transaction is not None else store._transaction(True)) as db:
        _ensure(db,c)
        row=_row(db,c)
        counter=row["turn_counter"]+1 if turn_counter is None else turn_counter
        if counter<=row["turn_counter"]:return row["turn_counter"]
        previous=json.loads(row["cooldown_json"]).get("pending",[])
        current=list(dict.fromkeys(mentioned_ids))
        role=c["role_id"]
        for mid in set(previous+current):
            memory=store._visible_current(db,role,"memories",mid,live_only=True)
            if not memory:continue
            if mid in current:
                db.execute("UPDATE memory_lineage SET last_mentioned_turn=?,updated_at=? WHERE role=? AND memory_id=?",
                           (counter,c["at"],role,mid))
            if any(_exempt(memory)):continue
            if _engaged(user_text,memory):
                db.execute("UPDATE memory_lineage SET cooldown_until_turn=0 WHERE role=? AND memory_id=?",(role,mid))
            elif mid in current:
                db.execute("UPDATE memory_lineage SET cooldown_until_turn=? WHERE role=? AND memory_id=?",(counter+3,role,mid))
            else:
                db.execute("UPDATE memory_lineage SET cooldown_until_turn=? WHERE role=? AND memory_id=? AND cooldown_until_turn=0",
                           (counter+3,role,mid))
        db.execute("UPDATE hot_memory_snapshots SET turn_counter=?,cooldown_json=? WHERE role=? AND user_id=?",
                   (counter,_json({"pending":current}),role,c["user_id"]))
        return counter


def read_snapshot(s,c,*,filter_cooldown=True,query_text=None,recent_public=None):
    return _snapshot(s,c,True,filter_cooldown,query_text,recent_public)


def read_state(s,c):
    return _snapshot(s,c,False)


def _snapshot(s,c,history,filter_cooldown=True,query_text=None,recent_public=None):
    from . import mood_dynamics as dynamics
    result={"mood":{"emotion_text":"平静","emotion_tone":"平静","items":[]},"top_memories":[],"care_state":{},
            "turn_counter":0,"snapshot_version":0,"source_epoch":0}
    with s.store._transaction() as db:
        row = _row(db,c) if history else None
        dirty = history and row is not None and row["source_epoch"] < 0
    preview = refresh_snapshot(s,c) if dirty else None
    result["care_state"]=crisis_guard.read(s,c)
    with s.store._transaction() as db:
        row=(_row(db,c) if history else db.execute(
            "SELECT mood_json,turn_counter,snapshot_version,source_epoch FROM hot_memory_snapshots WHERE role=? AND user_id=?",
            (c["role_id"],c["user_id"])).fetchone())
        if row:
            for k in ("snapshot_version","source_epoch","turn_counter"):result[k]=row[k]
        role=c["role_id"]
        mood=json.loads(row["mood_json"]) if row else {}
        top=json.loads(row["top_memories_json"])[:3] if history and row else []
        if dirty and getattr(s.store, "read_only", False):
            top = preview or []
        stored=s.store._visible_current(db,role,"subconscious","mood") or {}
        live={x["ref"]:x for x in dynamics.live(stored.get("items",[]),c["at"]) if instant(x["at"])<=instant(c["at"])} if stored.get("user_id")==c["user_id"] else {}
        if mood.get("revision")!=stored.get("revision"):
            # A pre-upgrade database or a legacy writer may have no corresponding cached mood.
            mood={"revision":stored.get("revision"),"items":[{k:v for k,v in x.items() if k in ("label","ref","event_ref","at")}
                    for x in live.values()]}
        targets=[k for x in top for k in (x["memory_id"],x.get("source_ref"))]
        targets.extend(k for x in mood.get("items",[]) for k in (x["ref"],x.get("event_ref")))
        for x in top:targets.extend(x.get("source_refs",[]))
        hidden=_flags(s,db,c,targets)
        items=[]
        if mood.get("revision")==stored.get("revision"):
            for x in mood.get("items",[]):
                if x["ref"] not in live or {x["ref"],x.get("event_ref")}&hidden:continue
                hit=s.store._mood_witness(db,c,x["ref"]) or {}
                anchor=x.get("event_ref") or x["ref"]
                root=hit if anchor==x["ref"] else (s.store._mood_witness(db,c,anchor) or {})
                if hit.get("text") and not hit.get("restricted") and root.get("text") and not root.get("restricted"):
                    items.append({**x,"degree":dynamics.degree(live[x["ref"]],c["at"])})
        if items:
            tone="、".join(x["label"]+"（"+x["degree"]+"）" for x in items)
            result["mood"]={"emotion_text":tone,"emotion_tone":tone,"items":items}
        scope_query=None
        for cached in top:
            mid=cached["memory_id"]
            rec=db.execute("SELECT d.value,l.owner_role,l.cooldown_until_turn FROM active_docs d JOIN memory_lineage l "
                       "ON l.role=d.role AND l.memory_id=d.key WHERE d.role=? AND d.key=?",(role,mid)).fetchone()
            if not rec:continue
            m=json.loads(rec[0])
            if m.get("revision")!=cached.get("revision") or (filter_cooldown and rec[2]>row["turn_counter"] and _tail_class(m) not in ("safety","pinned") and not any(_exempt(m))):continue
            current=_eligible(s,db,c,m,rec[1],hidden)
            if not current:continue
            if current["tail_class"]=="interaction" and query_text is not None:
                if scope_query is None:
                    scope_query=_scope_query(s,db,c,query_text,recent_public)
                if not _in_scope(m,scope_query,c["at"]):continue
            result["top_memories"].append(current)
    return result
