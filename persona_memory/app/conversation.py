import json
import re
from functools import lru_cache
from pathlib import Path

from ..retrieval.inline_text import asks_for_original, paste, personal_evidence, shared_request
from .common import change, instant, require, stable_id


@lru_cache(maxsize=1)
def topics():
    table = Path(__file__).resolve().parents[1] / "retrieval" / "topics.json"
    return json.loads(table.read_text(encoding="utf-8"))


def evidence(c,e):
    return {"role_id":c["role_id"],"session_id":c["session_id"],"turn_id":c["turn_id"],
            **{k:e[k] for k in ("project_id","project_name") if k in e},
            "ref":e["ref"],"speaker":"user","origin":c["origin"],"user_id":c["user_id"],
            "text":e["text"],"at":e["at"],**({"reply_to":e["reply_to"]} if e.get("reply_to") else {})}


def profile_snapshot(s,c,snap,e=None):
    snap.update(ctx=c, topic_table=topics())
    rows = [r for r in s.rows(c) if not r.get("attachment") or r["attachment"].get("source_user")==c["user_id"]]
    snap["memories"] = {m["memory_id"]:m for m in rows}
    snap["evidence"] = dict(s.store.records(c,"evidence"))
    if c["origin"]=="worker":
        turns=s.store.records(c,"turns").values()
        snap["captured_refs"]={t["user_event_ref"] for t in turns if t.get("pasted_text_captured")}
        snap["evidence"]=personal_evidence(snap["evidence"],turns)
        # A legacy standing agreement can retain raw fields from a captured turn.
        # Rebuild its worker text solely from independently witnessed personal remarks.
        for key,row in list(snap["memories"].items()):
            refs=row.get("evidence_refs",())
            if row.get("agreement_mode")=="standing" and snap["captured_refs"].intersection(refs):
                from ..retrieval.material import supported_detail
                witnesses={ref:snap["evidence"][ref]["text"] for ref in refs if ref in snap["evidence"]}
                body=supported_detail(row,witnesses)
                if body and len(witnesses)==len(set(refs)):
                    snap["memories"][key]={**row,"body":body}
                else:
                    del snap["memories"][key]
    if e:
        snap["evidence"][e["ref"]] = evidence(c,e)
    return snap


def budget(e):
    return {"max_items":4,"max_tokens":600,"used_items":e["used_items"],"used_tokens":e["used_tokens"]}


def select_public(s,c,e,snap,slots,recent,phase):
    from persona_memory.retrieval.api import build_query, serialize_public_item
    from .attachments import find as find_attachments, public_attachment, continue_reading, remember_part
    require(isinstance(slots,dict) and isinstance(recent,list), "查询无效")
    if paste(e["text"]):
        return []
    spec = build_query(e["text"],{**slots,"at":c["at"],"user_evidence_ref":e["ref"]},recent)
    spec["user_evidence_ref"] = e["ref"]
    if spec.get("user_statement"):
        e["user_statement_lookup"] = True
    if spec.get("quoted_utterance"):
        e["quote_lookup"] = True
    from .reply_basis import hidden
    muted = e["mute_for_round"] = hidden(s,c)
    if phase=="tool":
        e.pop("field_receipt",None)
        e.pop("named_lookup",None)
    from .attachments import recent_shared
    shared=shared_request(e["text"]) and not spec.get("quoted_utterance")
    if shared:
        e["shared_reading"]=True
        attached=continue_reading(s,c,e,phase) or recent_shared(s,c,e)
    elif e.get("user_statement_lookup") or e.get("quote_lookup"):
        attached=[]
    else:
        attached=continue_reading(s,c,e,phase) or find_attachments(s,c,e)
    if muted:
        attached=[r for r in attached if r["memory_id"] not in muted and not muted.intersection(r.get("evidence_refs",()))]
    e["shared_reading_missing"]=False
    if attached:
        remaining = min(4 - e["used_items"], 3)
        available = 600 - e["used_tokens"]
        items = []
        for row in attached[:max(0,remaining)]:
            if row["memory_id"] in e.setdefault("seen_attachments",[]):
                continue
            cursor=e.get("attachment_cursor",{})
            read=cursor.get("read",()) if cursor.get("group")==row.get("parent_id") else ()
            more=row.get("part_total",0)>len(read)+1
            text = public_attachment(s,c,e,row,available,more)
            if not text:
                continue
            item = {"text":text}
            cost = len(serialize_public_item(item).encode("utf8"))
            items.append(item)
            e["seen_attachments"].append(row["memory_id"])
            remember_part(e,row)
            if row.get("attachment",{}).get("host_type")=="inline_text":
                e["read_inline_text"]=True
            available -= cost
            e["used_tokens"] += cost
            e["used_items"] += 1
            if row.get("parent_id"):
                break
        if items:
            return items
    if shared and attached:
        return []
    if not _legacy_history(e):
        e["shared_reading_missing"]=shared
        return []
    items=ordinary_public(s,c,e,snap,spec,muted,phase,shared)
    if shared:
        if items:
            e["shared_ordinary_delivered"]=True
        elif not e.get("shared_ordinary_delivered"):
            e["shared_reading_missing"]=asks_for_original(e["text"]) or s.store.hidden_shared_text(c)
    return items


def ordinary_public(s,c,e,snap,spec,muted,phase,shared):
    from persona_memory.retrieval.api import select
    from persona_memory.retrieval.named_fact import compatible_field_body, identifier_field, named_fact_query
    from persona_memory.retrieval.query import prefetchable
    from ..retrieval.media import topic_question
    from .attachments import remember_part
    if shared and not spec.get("user_statement"):
        spec.update(natural_recall=True,prefetch_eligible=True,intent="exact",requires_user_witness=True)
    if (not prefetchable(spec) and not spec.get("requires_user_witness")
            and not (spec.get("user_statement") or spec.get("quoted_utterance") or spec.get("time_window"))
            and not named_fact_query(spec).get("named_fact") and topic_question(e["text"])
            and s.store.active_attachments(c)):
        spec.update(attachment_only=True,natural_recall=True,prefetch_eligible=True,intent="exact")
    plans=[]
    if (spec.get("natural_recall") or spec.get("working_plan_query")) and not (spec.get("quoted_utterance") or spec.get("user_statement") or spec.get("named_fact")):
        plans=s.store.active_plans(c,c["at"])
        if plans and spec.get("working_plan_query") and spec.get("intent") in ("open","period"):
            spec={**spec,"natural_recall":True,"prefetch_eligible":True}
    if phase=="prefetch" and e.get("recent_public") and spec.get("conversational_recall"):
        from .exact_answer import _confirmed
        if _confirmed(spec,e):return []  # The pending exact answer owns its original budget.
    literal = named_fact_query(spec) if not spec.get("attachment_only") else spec
    owner_field = literal.get("named_fact")
    from ..retrieval.lexical import contextual_question, entity_hints, recall_target
    allow_body = owner_field and recall_target(e["text"]) and not any(literal.get(k) for k in (
        "source_requested", "strict_field_reply", "occasion", "name_question", "reference_unresolved", "time_unresolved"))
    if phase=="prefetch" and not prefetchable(spec) and not allow_body:
        s.last_trace = {"decision":"not_recognized_open_question","candidates":[]}
        return []
    if phase == "tool" or allow_body:
        spec = literal
    if spec.get("named_fact"):
        from .exact_answer import clarification, unavailable
        e["named_lookup"] = True
        rows, names = s.store.named_fact_candidates(c,spec,c["at"])
        if names or (not rows and (spec.get("occasion") or spec.get("source_requested") or spec.get("name_question"))):
            receipt = clarification(e,spec,names) if names else unavailable(spec)
            e["field_receipt"] = receipt
            s.last_trace = {"decision":"ambiguous_name" if names else "no_evidenced_field","candidates":[]}
            return []
        if phase == "prefetch" and rows:
            # Reserve structured fields for the exact answer and its original receipt.
            s.last_trace = {"decision":"pending_field_lookup","candidates":[]}
            return []
        if not rows and allow_body:
            spec = {k:v for k,v in spec.items() if k != "named_fact"}
            spec.update(natural_recall=True, prefetch_eligible=True, intent="exact")
            if identifier_field(owner_field[1]):
                rows = [r for r in s.store.active_candidates(c,spec,c["at"])
                        if all(term in r["memory"]["body"].casefold() for term in owner_field)]
            else:
                e.pop("named_lookup", None)
                spec["conversational_recall"] = not contextual_question(e["text"])
                spec["entity_hints"] = entity_hints(e["text"])
                plans = s.store.active_plans(c,c["at"])
                rows = [r for r in s.store.active_candidates(c,spec,c["at"])
                        if compatible_field_body(r["memory"], *owner_field)]
    else:
        rows = s.store.active_candidates(c,spec,c["at"])
    # Open hybrid recall needs both grounded lanes. Explicit quote/field lookups
    # still use their original speaker-scoped candidate set.
    if spec.get("assistant_recall") and (not spec.get("natural_recall") or spec.get("named_fact")
                                         or spec.get("quoted_utterance") or spec.get("user_statement")):
        from ..retrieval.material import source_speaker
        rows = [r for r in rows if source_speaker(r["memory"]) == "assistant"]
    if plans and spec.get("natural_recall") and not spec.get("named_fact"):
        plan_ids={m["memory_id"] for m in plans}
        for r in rows:
            if not spec.get("focused_schedule") and r["memory"]["memory_id"] in plan_ids:r["working_plan"]=True
    rows = [r for r in rows if not r["memory"].get("attachment") or
            spec.get("natural_recall") and r["memory"]["source"].get("ref")!=e["ref"]]
    if shared:
        from ..retrieval.inline_text import relevant_shared_memory
        rows=[r for r in rows if not r["memory"].get("attachment") and
              relevant_shared_memory(e["text"],r["memory"].get("body",""))]
    if muted:
        rows=[r for r in rows if r.get("memory",r)["memory_id"] not in muted and not muted.intersection(r.get("memory",r).get("evidence_refs",()))]
    standing = [r for r in rows if r.get("memory",r).get("agreement_mode") == "standing"]
    options = {**c,"mode":"main","phase":phase,"scope":"active","allowed_tiers":["P0","P1","P2"]}
    if spec.get("natural_recall") and not spec.get("named_fact"):
        if s.retrieval_arm == "hybrid":
            similarities, diagnostics = s.embedding.similarities(s.store,c["role_id"],spec["query_text"],rows)
        else:
            similarities, diagnostics = {}, {"provider":"disabled"}
        from persona_memory.retrieval.relevance import fuse, blend_neighbors
        provider = diagnostics["provider"]
        hits = fuse(spec, rows, similarities, provider)
        ranked = sorted(hits, key=lambda mid: (-hits[mid]["rrf"], mid))
        seeds = [mid for mid in ranked if hits[mid]["bm25"] > 0 or (hits[mid]["vector_similarity"] or 0) >= .5][:3]
        neighbors = s.store.visible_neighbors(c, seeds, limit=6, max_hops=2, support_only=True) if seeds else []
        blend_neighbors(spec, rows, similarities, provider, hits, neighbors, c["at"])
        from ..retrieval.adjacency import find_pairs
        options["adjacent_pairs"] = find_pairs(rows, hits, spec, c, s.store.dialogue_turn_order)
        options.update(hybrid_hits=hits, embedding=diagnostics,
                       document_vectors={r["memory"]["memory_id"]:r["_mmr_vector"] for r in rows if "_mmr_vector" in r})
    if spec.get("natural_recall") and s.store.current_epoch(c)!=snap["epoch"]:
        if e.get("rescanning_visibility"):return []
        from .reply_basis import hidden
        e["rescanning_visibility"]=True
        try:return ordinary_public(s,c,e,s.snapshot(c),spec,hidden(s,c),phase,shared)
        finally:e.pop("rescanning_visibility",None)
    if any(r["memory"].get("attachment") for r in rows) and s.store.current_epoch(c)!=snap["epoch"]:
        # Another host can withdraw a family while Ollama is encoding this query.
        live={r["memory_id"]:r["revision"] for r in s.store.active_attachments(c)}
        rows=[r for r in rows if not r["memory"].get("attachment") or
              live.get(r["memory"]["memory_id"])==r["memory"]["revision"]]
    if (spec.get("natural_recall") and re.search(r"原本|本来|原先|原定|最初|之前定的|改过什么",e["text"])
            and re.search(r"几[点时]|多少|多久|哪|啥|什么|是否|是不是|吗|来着|[?？]",e["text"])):
        for row in rows:
            mid=row["memory"]["memory_id"]
            if mid in options.get("hybrid_hits",{}) and row["memory"].get("entry_role")=="plan":
                history=s.store.previous_plan_times(c,mid)
                if history:
                    row["memory"]={**row["memory"],"previous_plan_minutes":[h["time"][:16].replace("T"," ") for h in history]}
                    e.setdefault("plan_history",{})[mid]=history
    if plans and re.search(r"还(?:要|有|剩|得|需)?(?:等)?多久|还[有剩].{0,3}(?:分钟|小时)|倒计时",e["text"]):
        spec={**spec,"countdown_at":c["at"]}
    if spec.get("natural_recall"):
        from ..retrieval.answer_value import query_anchors, warning_line
        from .hot_memory import read_snapshot
        if e.get("anchor_hot_enabled") and query_anchors(spec.get("query_text","")):
            options["anchor_hot_rows"] = read_snapshot(s,c,query_text=e["text"],recent_public=e.get("recent_public"))["top_memories"]
        prepared = e.get("prepared",{}) if phase=="tool" else {}
        options.update(previous_public_items=prepared.get("public_items",[]),
                       previous_warning=warning_line(e["text"],prepared.get("unmatched_anchors",[])))
    from ..retrieval.material import prepared_wire
    if phase=="tool" and "prepared" in e:
        prepared=e["prepared"]
        options["prepared_delivery"]=prepared
        options["delivery_context"]=prepared
        if not e["used_tokens"]:
            options["prepared_shell_bytes"]=len(prepared_wire(prepared,e["text"],c["session_id"]).encode())
    else:
        options["delivery_context"]={"hot_memory":{}} if e.get("anchor_hot_enabled") else {}
    selection = select(spec,rows,standing,e["seen"],budget(e),options)
    e["unmatched_anchors"] = selection.get("unmatched_anchors",[])
    if spec.get("name_question") and rows and rows[0]["fact_query"].get("witnessed_name"):
        from .exact_answer import field_answer
        # A later tool call may reuse the receipt only while that exact card revision
        # still verifies the same name in this fresh transaction.
        witnessed = rows[0]["fact_query"]
        seen = {(u.get("memory_id"), u.get("revision")) for u in (*e["seen"], *selection["seen_updates"])
                if witnessed["asked_key"] in u.get("fields", ()) or
                f"{witnessed['asked_subject']}/{witnessed['asked_key']}" in u.get("fields", ())}
        delivered_ids = [r["memory"]["memory_id"] for r in rows
                         if (r["memory"]["memory_id"], r["memory"]["revision"]) in seen]
        if delivered_ids:
            receipt = field_answer(spec, witnessed["asked_subject"], witnessed["witnessed_name"])
            receipt["verified_answer"]["memory_ids"] = delivered_ids
            e["field_receipt"] = receipt
    if spec.get("quoted_utterance"):
        refs = {r["memory"]["memory_id"]: r["quote_ref"] for r in rows}
        for chosen in selection["seen_updates"]:
            mid = chosen["memory_id"]
            e.setdefault("quote_material", {})[mid] = {"ref": refs[mid], "literal": spec["quoted_utterance"]}
    s.last_trace = selection["trace"]
    delivered={u["memory_id"] for u in selection["seen_updates"]}
    if (spec.get("user_statement") or {}).get("reading_title"):
        e.setdefault("book_title_material",{}).update({r["memory"]["memory_id"]:r["memory"]["body"]
                for r in rows if r["memory"]["memory_id"] in delivered})
    for r in rows:
        if r["memory"].get("attachment") and r["memory"]["memory_id"] in delivered:
            e.setdefault("seen_attachments",[]).append(r["memory"]["memory_id"])
            remember_part(e,r["memory"])
            if r["memory"]["attachment"].get("host_type")=="inline_text":
                e["read_inline_text"]=True
    e["seen"].extend(selection["seen_updates"])
    e["used_items"] += len(selection["public_items"])
    e["used_tokens"] += selection["token_count"]
    return selection["public_items"]


def shared_scope():
    content="我这会儿找不到可以核对的原文。你愿意把那段文字再发给我吗？"
    return {"verified_answer":{"kind":"field_scope","scope":"shared_reading","status":"unverified","content":content},
            "conversation_recall":content}


def _fast_profile(s,c):
    from persona_memory.persona.api import render_profile
    with s.store._transaction() as db:
        profile=s.store._visible_current(db,c["role_id"],"profiles","current") or {}
        entries=profile.get("entries",[])
        def heads(collection,keys):
            return {k:v for k in set(keys) if (v:=s.store._visible_current(db,c["role_id"],collection,k,live_only=True))}
        memories=heads("memories",(k for row in entries for k in row.get("memory_ids",[])))
        evidence=heads("evidence",(k for row in entries for k in row.get("source_refs",[])))
    return render_profile({**c,"profiles":{"current":profile},"memories":memories,"evidence":evidence,
                           "topic_table":topics()},c["at"],with_identity=True)


def _legacy_history(e):
    delivery=e.get("delivery")
    return not delivery or delivery["backend"]=="legacy" and delivery["intent"]!="QUIET"


def _state_snapshot(s,c,e):
    from . import hot_memory
    if not _legacy_history(e):
        return hot_memory.read_state(s,c)
    return hot_memory.read_snapshot(s,c,query_text=e["text"],recent_public=e.get("recent_public"))


def _fast_prepare(s,c,e,p,route):
    import time
    from . import hot_memory,inner_life
    started=time.perf_counter()
    hot=_state_snapshot(s,c,e)
    elapsed=(time.perf_counter()-started)*1000
    published=_fast_profile(s,c)
    tone=(inner_life.deferred_review(c,e,published["character_text"],hot["mood"]) if p.get("defer_emotion") is True else
          inner_life.prepare(s,c,e,published["character_text"] if published["roleplay_active"] else "",publish_files=False))
    result={"route":"fast","route_reason":route["reason"],"hot_memory":hot,"care_state":hot["care_state"],"hot_read_ms":elapsed,"public_items":[],
            "budget":budget(e),"profile_text":published["text"],"roleplay_active":published["roleplay_active"],
            "rule_topics":published["rule_topics"],"mood_cause_visible":False,**tone}
    e.update(prepared=result,inner_enabled=True,mood_question=None,speech_question=None)
    s.last_trace={"route":"fast","candidates":[],"hot_read_ms":elapsed}
    return result


def prepare(s,c,p,*,replay_event=None):
    from . import crisis_guard
    e = s.register(c,p) if replay_event is None else replay_event
    e["care_source"] = crisis_guard.register(s,c,e) if replay_event is None else bool(crisis_guard.detect(e["text"]))
    for flag in ("sensitive","local_only","private"):
        if p.get(flag):
            e[flag] = True
    e["delivery_options"] = {k:p.get(k) is True for k in ("with_inner_state","allow_direct_answer")}
    if c["origin"]=="main" and "attachment_refs" in p:
        from .attachments import bind
        bind(e,p["attachment_refs"],c["user_id"])
    from .router import classify_route
    route=classify_route(e["text"],with_inner_state=p.get("with_inner_state") is True and c["origin"]=="main",
                         has_attachments=bool(p.get("attachment_refs")),action_intent=p.get("action_intent",""))
    if (e["care_source"] and route["reason"]=="needs_context" and len(e["text"])<=16
            and not any(ch in e["text"] for ch in "，,！？!?；;\n")):
        route={"route":"fast","reason":"direct_care"}
    if route["route"]=="fast":
        with s.store._transaction() as db:
            pending=db.execute("SELECT 1 FROM heads h JOIN versions v USING(role,collection,key,revision) "
                "WHERE h.role=? AND h.collection='clarifications' AND h.retired=0 AND "
                "coalesce(json_extract(v.value,'$.status'),'pending') NOT IN ('resolved','closed','answered','cancelled','retired') LIMIT 1",(c["role_id"],)).fetchone()
            binding=s.store._visible_current(db,c["role_id"],"bindings",c["session_id"]) or {}
        if pending or binding.get("state","normal") not in ("normal","main","idle"):
            route={"route":"slow","reason":"pending_or_bound"}
    e["route"]=route["route"]
    if route["route"]=="fast":return _fast_prepare(s,c,e,p,route)
    from persona_memory.persona.api import render_profile
    from . import modes
    from .self_facts import mood_question, mood_answer
    from .speech_recall import speech_question, speak
    if c["origin"]=="main" and "recent_public" not in e:
        recent = [t for t in s.store.records(c,"turns").values() if t.get("session_id")==c["session_id"]
                  and t.get("user_id","local-user")==c["user_id"] and t.get("origin")=="main" and t.get("completed")]
        e["recent_public"] = sorted(recent,key=lambda t:t["turn"])[-2:]
    snap = s.snapshot(c)
    if c["origin"] == "egg":
        return modes.egg(s,c,p,e,snap)
    if not e.get("reply_to"):
        delivered = [q for q in snap["clarifications"].values() if q.get("status")=="asked"
                     and q.get("presentation",{}).get("session_id")==c["session_id"]
                     and q["presentation"]["turn_id"]!=c["turn_id"]]
        if delivered:
            last = max((t for t in s.store.records(c,"turns").values() if t["session_id"]==c["session_id"]),
                       key=lambda t:t["turn"],default={})
            if any(q["presentation"]["visible_event_ref"]==last.get("assistant_event_ref") for q in delivered):
                e["reply_to"] = last["assistant_event_ref"]
    if replay_event is None:
        modes.advance_event(s,c,e,snap)
    from .explicit_memory import _CHECK
    if _legacy_history(e) or snap["clarifications"] or _CHECK.fullmatch(e["text"]):
        snap = profile_snapshot(s,c,s.snapshot(c),e)
        published = render_profile(snap,c["at"],with_identity=True)
    else:
        snap.update(ctx=c,topic_table=topics())
        published=_fast_profile(s,c)
    direct_allowed = p.get("allow_direct_answer") is True
    from persona_memory.skills import skill_digest
    history=_legacy_history(e)
    if e.get("prepared_delivery")==e.get("delivery") and e.get("permission_identity")==tuple(c.get(k) for k in ("audience_context","local_judgment","paragraph_boundary")) and (not p.get("with_inner_state") or e.get("affect_version")==skill_digest("affect")) and (e.get("prepared_epoch") == snap["epoch"] and e.get("direct_allowed",False) == direct_allowed
            and bool(e.get("inner_enabled")) == bool(p.get("with_inner_state"))):
        # Older saved turn bindings predate the character projection metadata.
        if c["origin"]=="main":
            current=e["prepared"]
            if current.get("hot_memory") is not None:
                current["hot_memory"]=_state_snapshot(s,c,e)
                current["care_state"]=current["hot_memory"]["care_state"]
            else:
                current["care_state"]=crisis_guard.read(s,c)
                if current["care_state"]:
                    current["hot_memory"]={"care_state":current["care_state"]}
        return {**e["prepared"],"profile_text":published["text"],
                "roleplay_active":published["roleplay_active"],"budget":budget(e)}
    for field in published.get("covered",[]):
        if isinstance(field,dict):
            e["seen"].append({**field,**{k:c[k] for k in ("role_id","session_id","turn_id")}})
    mood = None
    if p.get("with_inner_state") is True and published["roleplay_active"]:
        prior_mood = snap.get("subconscious",{}).get("mood",{})
        labels = [i["label"] for i in prior_mood.get("items",())] if prior_mood.get("user_id")==c["user_id"] else ()
        mood = mood_question(e["text"],e["recent_public"],labels)
    e["mood_question"] = mood
    from persona_memory.retrieval.query import quoted_question
    sharing=bool(paste(e["text"]) or shared_request(e["text"]))
    if sharing:
        mood=None
        e["mood_question"]=None
    question = None if not history or mood or sharing or quoted_question(e["text"]) else speech_question(e,c)
    e["speech_question"] = question
    e["anchor_hot_enabled"] = history and p.get("with_inner_state") is True
    items = [] if question or mood or not (history or sharing) else select_public(s,c,e,snap,{},e["recent_public"],"prefetch")
    result = {"route":"slow","route_reason":route["reason"],"profile_text":published["text"],"roleplay_active":published["roleplay_active"],
              "rule_topics":published["rule_topics"],
              "public_items":items,"budget":budget(e)}
    if paste(e["text"]) or any(i["text"].startswith("〔长文本摘录：") for i in items):
        result["reading_material_turn"]=True
    if e.get("shared_reading_missing") and not items:
        result.update(shared_scope())
    elif question:
        result.update(speak(s,c,e,question))
    elif history and not sharing and direct_allowed and not mood and not e.get("quote_lookup"):
        from .exact_answer import identifier_answer
        answer = identifier_answer(s,c,e)
        if answer:
            result.update(answer)
    if history and not sharing and not question and not mood and not result.get("verified_answer") and not e.get("quote_lookup"):
        from persona_memory.associations import projection
        from persona_memory.retrieval.api import build_query
        from persona_memory.retrieval.named_fact import named_fact_query
        lookup = named_fact_query(build_query(e["text"], {"at":c["at"]}, []))
        if lookup.get("named_fact"):
            # The field query owns the remaining turn budget. A venue may still
            # have an independently verified answer, without a background digest.
            if direct_allowed:
                result.update(projection(s,c,e,snap,verified_only=True))
            if not result.get("verified_answer") and not items:
                result["pending_field_lookup"] = True
        elif not (lookup.get("occasion") or lookup.get("source_requested") or lookup.get("name_question")):
            result.update(projection(s,c,e,snap if direct_allowed else None))
    from .persona_bridge import pending_question
    question = pending_question(snap,c)
    if question:
        e["question_ref"], result["question"] = question
        result["question_ref"] = e["question_ref"]
    if p.get("with_inner_state") is True:
        from .inner_life import prepare as prepare_emotion
        from . import hot_memory,inner_life
        result["hot_memory"]=_state_snapshot(s,c,e)
        profile=published["character_text"] if published["roleplay_active"] else ""
        if p.get("defer_emotion") is True:
            result.update(inner_life.deferred_review(c,e,profile,result["hot_memory"]["mood"]))
            if mood:
                _,voice,causes=inner_life.current_emotion(s,c)
                result.update(emotion_text=voice,emotion_causes=causes)
        else:
            result.update(prepare_emotion(s,c,e,profile))
        if mood:
            known=mood_answer(mood,result["emotion_text"],result.get("emotion_causes",[]),c["session_id"])
            if direct_allowed:
                result["verified_answer"]=known
            else:
                result["conversation_recall"]=known["content"]
        elif not sharing and published["roleplay_active"] and "verified_answer" not in result and direct_allowed:
            from .self_facts import answer as self_answer
            known=self_answer(e["text"],published["text"],items,
                              recent=e.get("recent_public",()) if history else (), related=result.get("related_memory",""))
            if known:
                result["verified_answer"]=known
        if history and not sharing and published["roleplay_active"] and not (result.get("verified_answer") or result.get("question")):
            from .followups import suggest
            offered=suggest(s,c,e,snap)
            if offered:
                result["followup"]=offered
    if c["origin"]=="main":
        care=result["hot_memory"]["care_state"] if "hot_memory" in result else crisis_guard.read(s,c)
        result["care_state"]=care
        if care and "hot_memory" not in result:
            result["hot_memory"]={"care_state":care}
    if direct_allowed and not sharing and not e.get("care_source"):
        from .explicit_memory import receipt
        result.update(receipt(s,c,e,snap))
    if history and not sharing and not result.get("verified_answer") and not items and not result.get("related_memory"):
        from .speech_recall import recent_detail
        utterance=recent_detail(s,c,e)
        if utterance:
            result["related_memory"]="本对话中用户刚说过："+utterance
    result["mood_cause_visible"] = bool(mood and any(v.get("quote") for v in result.get("emotion_causes",())))
    if mood:
        result["mood_requested_label"] = mood["label"]
    if p.get("with_inner_state"):
        e["affect_version"] = e.get("emotion_task",{}).get("version")
    if items:
        result["unmatched_anchors"] = visible_anchors(e, result, items)
    final_items=result["public_items"]
    if final_items and not any(i["text"].startswith(("〔附件来源：","〔长文本摘录：")) for i in final_items):
        from ..retrieval.material import prepared_wire
        e["used_tokens"]=len(prepared_wire(result,e["text"],c["session_id"]).encode())
        result["budget"]=budget(e)
    e.update(prepared=result, prepared_delivery=e.get("delivery"), prepared_epoch=snap["epoch"], direct_allowed=direct_allowed)
    return result


def visible_anchors(event, prepared, items, tool=None):
    from ..retrieval.answer_value import hot_text, mentions
    available = hot_text(prepared.get("hot_memory",{}).get("top_memories",[]),items,prepared=prepared,tool=tool)
    names = dict.fromkeys([*prepared.get("unmatched_anchors",[]),*event.get("unmatched_anchors",[])])
    return [a for a in names if not mentions(a,available)] if items else []



def query(s,c,p,*,replay_event=None):
    require(c["origin"] == "main","仅限主线","denied")
    e = s.event(c,p["user_event_ref"]) if replay_event is None else replay_event
    if e.get("mood_question"):
        from .inner_life import current_emotion
        from .self_facts import mood_answer
        # Recheck sources against any later withdrawal before returning a tool result.
        _,voice,causes=current_emotion(s,c)
        answer=mood_answer(e["mood_question"],voice,causes,c["session_id"])
        return {"public_items":[],"budget":budget(e),"verified_answer":answer,"conversation_recall":answer["content"]}
    if e.get("speech_question"):
        from .speech_recall import speak
        receipt = speak(s,c,e,e["speech_question"])
        return {"public_items":[],"budget":budget(e),**receipt}
    snap = s.snapshot(c)
    if "recent_public" not in e:
        recent=[t for t in s.store.records(c,"turns").values() if t.get("session_id")==c["session_id"]
                and t.get("user_id","local-user")==c["user_id"] and t.get("origin")=="main" and t.get("completed")]
        e["recent_public"]=sorted(recent,key=lambda t:t["turn"])[-2:]
    result = select_public(s,c,e,snap,p["query"],e.get("recent_public",[]),"tool")
    if replay_event is None and (result or e.get("field_receipt")):
        e.setdefault("delivery_options", {}).setdefault("tool_queries", []).append(dict(p["query"]))
    if e.get("shared_reading"):
        return {"public_items":result,"budget":budget(e),**(shared_scope() if e.get("shared_reading_missing") else {})}
    if e.get("named_lookup"):
        reply={"public_items":result,**e.get("field_receipt",{})}
        prepared=e.get("prepared",{})
        if not result and prepared.get("public_items") and (reply.get("verified_answer") or {}).get("kind")=="identifier":
            from ..retrieval.material import identifier_tool_wire, shared_project
            previous=e.get("last_tool_project",shared_project(prepared["public_items"]))
            hot=prepared.get("hot_memory") is not None or bool((prepared.get("care_state") or {}).get("active"))
            supplement=identifier_tool_wire(reply,previous,600-e["used_tokens"],hot)
            if supplement:
                e["used_tokens"]+=1+len(supplement.encode())
                e["last_tool_project"]=""
        return {**reply,"budget":budget(e)}
    if e.get("quote_lookup"):
        return {"public_items":result,"budget":budget(e)}
    from persona_memory.associations import read
    related = read(s,c,e)
    prepared = e.get("prepared",{})
    anchors = visible_anchors(e,prepared,[*prepared.get("public_items",[]),*result],
                              {"public_items":result,"related_memory":related})
    return {"public_items":result,"budget":budget(e),"unmatched_anchors":anchors,**({"related_memory":related} if related else {})}


def append(s,c,p):
    from .modes import egg_binding, egg_summary
    instant(p["completed_at"])
    require(isinstance(p["assistant_text"],str) and isinstance(p["assistant_event_ref"],str)
            and p["assistant_event_ref"], "答复事件无效")
    e = s.register(c,p,completing=True)
    snap = s.snapshot(c)
    egg = c["origin"] == "egg"
    if egg:
        egg_binding(snap,c)
    collection = "egg_turns" if egg else "turns"
    key = stable_id("turn",c["session_id"],p["user_event_ref"])
    prior = s.store.records(c,collection)
    if key in prior:
        row = prior[key]
        require(all(row.get(k) == p.get(k) for k in
                ("user_event_ref","user_text","assistant_event_ref","assistant_text","completed_at")),
                "历史回合内容已存在", "conflict")
        return {"turn_ref":key,"epoch":snap["epoch"],"duplicate":True}
    number = s.store.next_turn_number(c, collection)
    turn = {k:p[k] for k in ("user_event_ref","user_text","assistant_event_ref","assistant_text","completed_at")}
    turn.update(evidence(c,e), ref=p["user_event_ref"], turn=number, completed=True,
                turn_seq=number, turn_ref=key, role_id=c["role_id"])
    turn["user_record_public"] = (p.get("public") is True and not any(
        p.get(flag) or e.get(flag) for flag in ("local_only", "sensitive", "care_source", "attachment_refs", "pasted_text_captured")))
    for flag in ("sensitive","local_only","private"):
        if p.get(flag) or e.get(flag):
            turn[flag] = True
    if any(turn.get(flag) for flag in ("private","sensitive")) or e.get("attachment_refs"):
        turn["local_only"] = True
    if c["origin"]=="main":
        from .crisis_guard import detect
        if e.get("care_source") or detect(e["text"]):
            turn["care_source"]=True
    if not egg and e.get("speech_question"):
        turn["speech_question"] = e["speech_question"]
    if not egg and e.get("attachment_cursor"):
        turn["attachment_cursor"]=e["attachment_cursor"]
    choice = e.get("field_choice")
    if (not egg and choice and any(word in p["assistant_text"] for word in ("？", "?", "请选"))
            and (all(name in p["assistant_text"] for name in choice["names"]) or
                 any(word in p["assistant_text"] for word in ("哪家", "哪一家", "哪一个", "哪个全名")))):
        turn["field_choice"] = choice
    if not egg and e.get("read_inline_text"):
        turn["read_inline_text"]=True
    if not egg and e.get("prepared",{}).get("emotion_causes"):
        from .self_facts import expressed_mood
        turn["expressed_mood"] = expressed_mood(turn["assistant_text"],
            [v["label"] for v in e["prepared"]["emotion_causes"]])
    if not egg and e.get("mood_question"):
        turn["mood_question"] = e["mood_question"]
    if egg:
        turn["egg_session_id"] = c["session_id"]
        if e.get("consulted_library"):
            turn.update(consulted_library=True,library_refs=e.get("library_refs",[])[:8])
    # 原始时间取宿主的完成时间；已预登记的用户消息保留其真实到达时间。
    if "used_items" not in e:
        turn["at"] = p["completed_at"]
    if not egg and _legacy_history(e) and any(w in e["text"] for w in ("？","?","哪","什么","回忆")):
        from .modes import target
        turn["discussed_event_ref"] = target(s,c,e,None)[0]
    old_evidence = s.store.records(c,"evidence") if not egg else {}
    changes = [dict(change(collection,key,turn), create_turn=True)]
    exports = [{"object_kind":"egg_turn" if egg else "turn","object_id":key}]
    if egg:
        summary_key,summary = egg_summary(c,prior,turn)
        changes.append(change("subconscious",summary_key,summary))
        exports.append({"object_kind":"subconscious","object_id":summary_key})
    if not egg and e["ref"] not in old_evidence:
        changes.append(change("evidence",e["ref"],{**evidence(c,e),"at":turn["at"],**({"local_only":True} if turn.get("local_only") else {})}))
    if not egg and e.get("inner_enabled") and not e.get("deferred_affect"):
        from .inner_life import commit_mood
        changes.extend(commit_mood(s,e,snap,p))
    correction_metric=None
    if not egg:
        from . import followups,reply_basis
        if c["origin"]=="main" and reply_basis.correction_signal(e["text"]):
            previous=max((t for t in prior.values() if t.get("session_id")==c["session_id"]
                          and t.get("user_id","local-user")==c["user_id"] and t.get("origin")=="main"
                          and t.get("completed")),key=lambda t:t.get("turn",0),default=None)
            if previous:
                fault,used=reply_basis.attribution(s,c,previous)
                turn["correction_attribution"]=fault
                if fault!="unknown":correction_metric="user_correction_"+fault
                if used:reply_basis.mark_cards(c,s.store.records(c,"feedback"),used,changes)
        plan_changes,shown=followups.finish(s,c,e,turn)
        if isinstance(p.get("assistant_message_id"),str) and 0<len(p["assistant_message_id"])<=256:
            turn["assistant_message_id"]=p["assistant_message_id"]
            turn["delivery_options"] = e.get("delivery_options", {})
            turn["memory_basis"]=reply_basis.capture(s,c,e,turn,shown,p.get("mood_cause_refs"),p.get("injected_hot_ids"),p.get("injected_care_ids"))
            offered = [*e.get("prepared",{}).get("hot_memory",{}).get("top_memories",()), *e.get("seen",())]
            cited = {b["target"] for b in turn["memory_basis"]}
            revisions = {i["memory_id"]:i["revision"] for i in offered if i.get("memory_id") in cited and i.get("revision")}
            if revisions:
                turn["basis_revisions"] = revisions
            if type(p.get("first_reply_ms")) is int and p["first_reply_ms"]>=0:
                turn["first_reply_ms"]=p["first_reply_ms"]
        changes.extend(plan_changes)
        turn["hot_tracking"]=True
        turn["hot_mentions"]=[i["target"] for i in turn.get("memory_basis",[]) if i["kind"]=="热记忆"]
        job_id=e.get("settle_job_id") or e.get("emotion_task",{}).get("id")
        if job_id:turn["affect_job_id"]=job_id
    parts=paste(turn["user_text"]) if c["origin"]=="main" else None
    if parts:
        from .attachments import stage_paste
        # Store the completed turn, evidence, family and extraction disposition atomically.
        stage_paste(c,turn,parts,snap,changes,exports)
    from .assistant_records import stage
    stage(turn,p,e,snap,changes,exports)
    from . import user_records
    user_records.stage(turn,p,e,snap,changes,exports)
    result = s.commit(c,p["op_id"],snap,changes,exports=exports,correction_metric=correction_metric,
                      result={"turn_ref":key,"epoch":0,"duplicate":False})
    e["finished"] = True
    vector_update = any(row.get("collection")=="memories" for row in changes)
    if not egg and not turn.get("care_source"):
        from .explicit_memory import names, settle
        atoms = names(turn.get("pasted_text_intro",turn["user_text"]))
        if atoms:
            settle(s,c,turn,atoms)
            vector_update = True
    if not egg and e.get("inner_enabled") and not e.get("deferred_affect"):
        from . import hot_memory
        from .inner_life import refresh
        refresh(s,c)
        hot_memory.refresh_snapshot(s,c)
    return {**result,"check_vectors":True} if vector_update else result


def action(s,c,p):
    from .persona_bridge import transact
    require(c["origin"] == "main","仅限主线","denied")
    e = s.event(c,p["user_event_ref"])
    snap = profile_snapshot(s,c,s.snapshot(c),e)
    if p["action"] == "revoke":
        snap["feedback"] = {k: row for k, row in s.store.records(c, "feedback").items()
                            if row.get("user_id", "local-user") == c["user_id"]}
    if p["action"] in ("restore","confirm","pin"):
        from .modes import restore_rows
        for row in restore_rows(s,c,e,snap,p.get("target_hint"),p["action"]):
            if not row.get("attachment") or row["attachment"].get("source_user")==c["user_id"]:
                snap["memories"][row["memory_id"]] = row
    allowed = {"action","op_id","target_hint","expected_revision","fields","value","question_ref","clarification_id"}
    act = {k:p[k] for k in allowed if k in p}
    if act["action"]=="correct" and not act.get("fields") and isinstance(act.get("value"),str):
        act["fields"]={"body":act["value"]}
    act["user_event_ref"] = e["ref"]
    if act["action"] in ("answer","clarification_answer"):
        require(e.get("reply_to"),"没有已展示的问句","denied")
        return {"state":"pending","epoch":snap["epoch"],"question":None}
    return transact(s,c,snap,e,act)


def presented(s,c,p):
    from .persona_bridge import transact
    require(c["origin"] == "main","仅限主线","denied")
    e = s.event(c,visible_receipt=True)
    require(p["question_ref"] == e.get("question_ref") and isinstance(p["visible_event_ref"],str)
            and p["visible_event_ref"],"无绑定问句","denied")
    snap = profile_snapshot(s,c,s.snapshot(c),e)
    stored = next((v for v in s.store.records(c,"turns").values()
                   if v["session_id"]==c["session_id"] and v["turn_id"]==c["turn_id"]
                   and v["assistant_event_ref"]==p["visible_event_ref"]),None)
    shown = stored["assistant_text"] if stored else p.get("visible_text")
    require(isinstance(shown,str) and snap["clarifications"][p["question_ref"]]["question"] in shown,
            "显示事件未包含绑定问句","denied")
    return transact(s,c,snap,e,{**p,"visible_text":shown,"action":"clarification_presented","user_event_ref":e["ref"]})
