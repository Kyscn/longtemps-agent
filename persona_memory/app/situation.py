"""Scoped context for extraction. Model-visible candidate handles are assigned by the host."""
import json
from datetime import datetime
from .common import change,instant,require
from .reply_basis import hidden
from persona_memory.consolidation.jobs import MAX_PREVIOUS,_previous,encoded
from persona_memory.retrieval.lexical import terms
from persona_memory.retrieval.vector import CharacterNgrams,_unit_vector,embedding_text

def visible(m,snap,c,*,allow_archive=False):
    if m.get("role_id")!=c["role_id"] or m.get("status")!="current" or (not allow_archive and m.get("storage")!="active"):return False
    if (m.get("attachment") or {}).get("host_type")=="inline_text" or m.get("attachment_hidden"):return False
    if (m.get("source_user") or (m.get("source") or {}).get("user_id",c["user_id"]))!=c["user_id"]:return False
    refs=m.get("evidence_refs",[])
    if m.get("entry_role") == "plan" and m.get("owner_role") in ("third_party", "uncertain"):
        return False
    blocked=set(snap["profiles"].get("current",{}).get("revoked_refs",()))
    return bool(refs) and all(r not in blocked and (ev:=snap["evidence"].get(r)) and ev.get("origin","main")=="main"
                and ev.get("speaker","user")=="user" and ev.get("user_id","local-user")==c["user_id"] and ev.get("status","current")=="current" for r in refs)

def related(s,c,snap,query,*,semantic=False):
    from persona_memory.retrieval.relevance import fuse
    spec={"natural_recall":True,"requires_user_witness":True,"query_text":query,"keywords":terms(query)}
    rows=[r for r in s.store.active_candidates(c,spec,c["at"]) if visible(r["memory"],snap,c)]
    if not rows:return []
    if semantic:
        cos,details=s.embedding.similarities(s.store,c["role_id"],query,rows)
        provider=details["provider"]
    else:
        vectors=CharacterNgrams().encode([query,*[embedding_text(r["memory"]) for r in rows]])
        q=_unit_vector(vectors[0])
        cos={r["memory"]["memory_id"]:sum(q.get(k,0)*w for k,w in _unit_vector(v).items())
             for r,v in zip(rows,vectors[1:])}
        provider="character-ngrams"
    hits=fuse(spec,rows,cos,provider)
    return [snap["memories"][k] for k in sorted(hits,key=lambda k:(-hits[k]["rrf"],k))[:5] if k in snap["memories"]]

def summary(m):
    return {k:m[k] for k in ("memory_id","revision","body","canonical_text","event_time","event_date","entry_role","plan_state","tags","owner_role","owner_name") if k in m}

def build_situation(s,c,snap,turns,writable,existing):
    muted=hidden(s,c)
    def allowed(m):
        return visible(m,snap,c) and m["memory_id"] not in muted and muted.isdisjoint(m.get("evidence_refs",()))
    existing={k:r for k,r in existing.items() if k not in muted and muted.isdisjoint(r["memory"].get("evidence_refs",()))}
    previous=[t for t in turns if t["session_id"]==writable[0]["session_id"] and t["turn"]<writable[0]["turn"]][-3:]
    refs={t["user_event_ref"] for t in previous}
    recent=sorted((m for m in snap["memories"].values() if refs.intersection(m.get("evidence_refs",())) and allowed(m)),
                  key=lambda m:m.get("first_user_evidence_at",""),reverse=True)[:6]
    plans=[m for m in s.store.active_plans(c,c["at"]) if allowed(m)]
    nearby=related(s,c,snap," ".join(t["user_text"] for t in writable)[:2000])
    groups={"active_plans":plans,"recent_session_cards":recent,"related_cards":nearby}
    prev=dict(existing)
    def register(m):
        mid=m["memory_id"]
        if len(prev)>=MAX_PREVIOUS and mid not in list(prev)[:MAX_PREVIOUS]:return False
        prev.setdefault(mid,{"memory":m})
        return True
    now=instant(writable[-1].get("at") or c["at"])
    if now.utcoffset().total_seconds()==0:now=now.astimezone()
    view={"local_now":now.isoformat(timespec="minutes")+" (周"+"一二三四五六日"[now.weekday()]+")"}
    for key,mems in groups.items():view[key]=[summary(m) for m in mems if register(m)]
    for key in ("recent_session_cards","related_cards"):
        for row in view[key]:
            row["neighbors"]=[{"memory_id":v["memory_id"],"relation":v["relation"]} for v in s.store.visible_neighbors(c,[row["memory_id"]],3)
                              if allowed(v["memory"]) and register(v["memory"])]
    from .inner_life import mood_projection
    from .mood_dynamics import strength_at
    mood=snap.get("subconscious",{}).get("mood",{})
    active,_=mood_projection(mood,snap["profiles"].get("current",{}),c)
    view["active_mood"]=[]
    for item in active:
        refs={item["ref"],item.get("event_ref",item["ref"])}
        if refs & muted:continue
        witnesses=[s.store.mood_witness(c,ref) or {} for ref in refs]
        if all(h.get("text") and not h.get("restricted") for h in witnesses):
            view["active_mood"].append({"label":item["label"],"intensity":round(strength_at(item,c["at"]),3)})
    return view,prev

def memory_lookup(s,c,p):
    from .conversation import profile_snapshot
    query=p["query"];require(isinstance(query,str) and 1<=len(query.strip())<=200,"补查需要简短关键词")
    snap=profile_snapshot(s,c,s.snapshot(c));reg=snap["batches"].get(p["job_id"],{})
    require(reg.get("purpose")=="extract" and reg.get("status")=="prepared" and reg.get("worker_session")==c["session_id"]
            and reg.get("worker_user")==c["user_id"],"补查任务不属于本会话","denied")
    job=reg["job"];require(job["expected_epoch"]==snap["epoch"],"任务已更新","conflict")
    require(not reg.get("memory_lookup_used"),"本任务的补查机会已用完")
    inputs=json.loads(job["messages"][1]["content"])
    candidates={r["memory_id"]:r for r in inputs["candidates"]}
    found=related(s,c,snap,query,semantic=True)
    result=[]
    materials=[]
    for m in found:
        materials.append(m)
        row=summary(m);neighbors=[]
        for hop in s.store.visible_neighbors(c,[m["memory_id"]],3):
            if not visible(hop["memory"],snap,c):continue
            materials.append(hop["memory"])
            neighbors.append({**summary(hop["memory"]),"relation":hop["relation"]})
            candidates.update(_previous([hop["memory"]],c["role_id"]))
        candidates.update(_previous([m],c["role_id"]))
        result.append({**row,"neighbors":neighbors})
    inputs["candidates"]=list(candidates.values())
    messages=[job["messages"][0],{"role":"user","content":encoded(inputs)}]
    job={**job,"messages":messages,"expected_epoch":snap["epoch"]+1}
    key=p["job_id"]
    from .jobs import private_sources
    local_only=bool(reg.get("local_only") or private_sources(snap,(),materials))
    s.commit(c,"lookup-"+key,snap,[change("batches",key,{**reg,"local_only":local_only,"job":job,"memory_lookup_used":True})])
    return {"cards":result,**({"local_only":True} if local_only else {})}
