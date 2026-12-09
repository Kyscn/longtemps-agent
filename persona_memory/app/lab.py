"""Owner-only, read-only inspection using the production selection and scoring functions."""
from .common import instant, require
from persona_memory.policy.api import score
from persona_memory.provenance import source_scope
from persona_memory.retrieval.api import build_query, select
from persona_memory.retrieval.named_fact import named_fact_query


DEMO_AT = "2026-12-01T12:00:00+08:00"
DEFAULT_QUERY = "松桥面馆，还记得吗？"
UNKNOWN = ""
REASONS = {"selected":"入选", "item_limit":"本轮条数已满", "token_limit":"本轮字数预算已满",
           "irrelevant_or_conflict":"无相关证据或与查询冲突", "rule_not_applicable":"约定不适用",
           "covered_or_no_public_fields":"没有可补充的公开字段", "proactive_p2_ineligible":"未满足主动提起条件",
           "preference_agreement_limit":"偏好条数已满", "proactive_p2_limit":"日常层条数已满"}


def _demo():
    records = []
    for key, project, label, session, venue, fact, day, importance in [
        ("menu","harbor","海港笔记","harbor-a","松桥面馆","我点了清汤面。",22,.6),
        ("hours","harbor","海港笔记","harbor-b","松桥面馆","中午十一点开门。",19,.8),
        ("window","hill","山居手记","hill-a","松桥面馆","门口有一排木椅。",25,1),
        ("books","hill","山居手记","hill-a","石桥书店","周末可以借书。",26,.8)]:
        at = f"2026-11-{day}T10:00:00+08:00"
        records.append({"memory_id":key,"role_id":"lab","revision":1,"kind":"event","status":"current",
                        "storage":"active","entities":[venue],"body":venue+"："+fact,"event_date":at[:10],
                        "topics":["饮食"] if venue=="松桥面馆" else [],"importance":importance,
                        "source":{"session_id":session,"project_id":project,"project_name":label,"ref":session+"/1"},
                        "trait_matches":{},"first_user_evidence_at":at})
    return records


def preview(service, ctx, p):
    dataset = p.get("dataset","demo")
    require(dataset in ("current","demo"), "未知测试数据")
    at = instant(p.get("at") or (DEMO_AT if dataset=="demo" else ctx["at"])).isoformat()
    query = p.get("query", DEFAULT_QUERY if dataset=="demo" else "")
    require(isinstance(query,str), "查询应为文字")
    limit = p.get("max_items", 3)
    require(type(limit) is int and 1 <= limit <= 4, "本轮条数应为 1–4")
    if dataset=="demo":
        memories, policy, role = _demo(), {}, "lab"
    else:
        memories = [m for m in service.rows(ctx) if m.get("status")=="current" and m.get("storage")=="active"]
        policy, role = service.snapshot(ctx)["policy"], ctx["role_id"]
    projects, sessions = {}, {}
    for m in memories:
        for source in [m.get("source") or {}, *(m.get("source_contexts") or [])]:
            project = source.get("project_id") or UNKNOWN
            projects[project] = source.get("project_name") or project or "来源项目未记录"
            session = source.get("session_id")
            if session:
                sessions[session] = {"id":session,"name":session,"project":project}
    project = p.get("project",next(iter(projects),UNKNOWN))
    if project not in projects:
        project = next(iter(projects), UNKNOWN)
    choices = [s for s in sessions.values() if s["project"]==project]
    session = p.get("session",choices[0]["id"] if choices else "")
    if session and session not in {s["id"] for s in choices}:
        session = choices[0]["id"] if choices else ""
    selection_ctx = {**ctx,"at":at,"role_id":role,"session_id":session,"project_id":project,
                     "mode":"main","scope":"active","phase":"tool","policy":policy}
    spec = build_query(query,{"at":at},[])
    scores = {m["memory_id"]:score(m,policy,at) for m in memories}
    if dataset=="demo":
        candidates = [{"memory":m,"score":scores[m["memory_id"]]} for m in memories]
    else:
        spec = named_fact_query(spec)
        candidates = service.store.active_candidates(selection_ctx,spec,at)
    result = select(spec,candidates,[],[],{"max_items":limit,"max_tokens":600},selection_ctx)
    trace = {row["memory_id"]:row for row in result["trace"]["candidates"]}
    rows = []
    for m in memories:
        key = m["memory_id"]
        value, hit = scores[key], trace.get(key,{})
        source = m.get("source") or {}
        scope, priority = source_scope(m,selection_ctx)
        reason = "未进入召回候选" if value["current"] else "在所选时间尚未生效或已过期"
        rows.append({"id":key,"text":m.get("body",""),"project":source.get("project_name") or source.get("project_id") or "来源项目未记录",
                     "session":source.get("session_id",""),"scope":scope,"priority":priority,
                     "score":round(value["raw"],2),"base":value["base"],"half_life":value["effective_half_life"],
                     "tier":value["tier"],"relevance":hit.get("grade",0),"selected":bool(hit.get("selected")),
                     "rank":hit.get("selection_order"),"reason":REASONS.get(hit.get("decision"),reason),
                     "created_at":m.get("first_user_evidence_at")})
    rows.sort(key=lambda r: (r["rank"] or 99,-r["relevance"],-r["priority"],-r["score"],r["id"]))
    projection = {}
    if dataset == "current":
        from .inner_life import current_emotion, last_review
        from persona_memory.associations import read as related_to
        mind = service.store.role_mind(selection_ctx)
        _, projection["emotion_text"], projection["emotion_causes"] = current_emotion(service,selection_ctx,mind)
        projection["emotion_review"] = last_review(mind["mood"],selection_ctx)
        projection["related_memory"] = related_to(service,selection_ctx,{"text":query})
    return {**projection,"dataset":dataset,"at":at,"project":project,"session":session,"query":query,"max_items":limit,
            "projects":[{"id":k,"name":v} for k,v in projects.items()],"sessions":list(sessions.values()),
            "rows":rows,"token_count":result["token_count"]}
