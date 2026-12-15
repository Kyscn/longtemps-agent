"""Backend preparation only. Cue cards carry authorized Chinese prose and a bounded proof group."""
from dataclasses import dataclass, replace
from hashlib import sha256
from time import perf_counter_ns
import os
import re
import unicodedata

from . import index_status
from .audience_privacy import normalize_audience
from .barrier import ReadFrame, active_silent_scopes
from .governance import rule, audience_rule
from .queries import _count
from .lexicon import forbidden_terms, scope
from .registry import REGISTRY
from .recall_request import RecallPlan, parse_request, scope_match, self_query

EMPTY="目前没有可以确认的记录"
POSITIVE="陪用户聊一件眼前轻松、具体的小事。"
SCOPE_LABELS={"always":"平时","weekday":"周一至周五","workday":"工作日","weekend":"周末","holiday":"节假日",
             "morning":"早上","night":"晚上","rainy":"雨天","menstrual":"生理期","unwell":"身体不适时",
             "traveling":"旅行时","overtime":"加班时","scoped_unparsed":"另一个条件下"}


@dataclass(frozen=True)
class StageCue:
    mode: str
    text: str = ""
    proof_ids: tuple = ()
    zoom_used: int = 0
    extra_bytes: int = 0
    zoom_ms: float = 0.0
    evidence_status: str = ""
    hot_tail: tuple = ()
    retrieval_status: str = ""
    provider_status: str = ""
    index_freshness: str = ""
    vector_coverage: index_status.VectorCoverage | None = None
    context_ids: tuple = ()  # antecedents are not literal witnesses for the answer
    inventory: dict | None = None

    def __post_init__(self):
        if self.mode in ("COMPLY_SILENT","RECALL_SILENT"):
            object.__setattr__(self,"provider_status","POLICY_DISABLED")
            object.__setattr__(self,"index_freshness","INVALID")
            object.__setattr__(self,"vector_coverage",index_status.EMPTY)
            if self.mode=="COMPLY_SILENT":
                object.__setattr__(self,"retrieval_status","POLICY_BLOCKED")
        if not self.evidence_status:
            status=self.mode if self.mode in ("RECALL_SILENT","COMPLY_SILENT") else (
                "EVIDENCE_PRESENT" if self.proof_ids else "NO_CONFIRMED_RECORD")
            object.__setattr__(self,"evidence_status",status)


def _norm(s):
    return re.sub(r"[\W_]+","",unicodedata.normalize("NFKC",s).casefold())


def check_compliance(reply_text,active_directives):
    output=_norm(reply_text)
    for directive in active_directives:
        cfg=rule(directive["scope_rule"]) if "scope_rule" in directive else directive
        if any(_norm(w) and _norm(w) in output for w in cfg.get("forbidden_terms",())):return False
    return True


def _size(text):return len(text.encode("utf8"))


def _matches(text,topic):
    if not topic:return False
    if topic.casefold() in text.casefold():return True
    return any(topic[i:i+2] in text for i in range(len(topic)-1))


def _route(text,frame,scopes):
    """Match the question to already governed material. Raw text stays inside the transaction."""
    material={}
    for event in frame.current():
        material.setdefault(event.predicate,[]).append(event.quote or event.value_text)
    for pieces in frame._parts.values():
        for part in pieces:
            if part.mode=="conflict" and part.start<=frame.v<part.end:
                for eid in part.ids:
                    safe=frame.public(frame.rows[eid])
                    if safe:material.setdefault(safe.predicate,[]).append(safe.value_text)
    for d in scopes:
        cfg=rule(d["scope_rule"])
        name=cfg.get("target_topic")
        if name:material.setdefault(name,[]).append(name)
    if re.search(r"怎么没|为何没|为什么没",text):
        names={rule(d["scope_rule"]).get("target_topic") for d in scopes}-{None}
        if len(names)==1:return names.pop()
    def features(s):
        words=set(re.findall(r"[a-z0-9]{2,}",s.casefold()))
        return words|{s[i:i+2] for i in range(len(s)-1) if all(ch.isalnum() for ch in s[i:i+2])}
    ranks=[]
    query=features(text)
    for name,quotes in material.items():
        score=10*int(name in text)+3*len(query&features(name))+len(query&features(" ".join(quotes)))
        if score:ranks.append((score,name))
    ranks.sort(reverse=True)
    if ranks and (len(ranks)==1 or ranks[0][0]>ranks[1][0]):return ranks[0][1]
    if len(material)==1 and re.search(r"上回|上次|那次|last time",text,re.I):
        name=next(iter(material))
        shared=(set(name)&set(text))-set("我你的过把和是在那一用做")
        if shared and any(e.ambiguity_note=="context_needed" and e.predicate==name for e in frame.current()):
            return name
    return None


def _bundle(title,events,budget):
    snippets=[]
    for e in events:
        quote=e.quote or e.value_text
        if quote and quote not in snippets:snippets.append(quote)
    snippets=[s for s in snippets if s.rstrip("。；") not in title]
    full=title.rstrip("。")+"。依据是"+"；".join(s.rstrip("。；") for s in snippets)+"。" if snippets else title
    if _size(full)<=budget:return full
    # Preserve both partners' safe values or drop the whole group.
    short="、".join(dict.fromkeys(e.value_text for e in events if e.value_text))
    if short and all(e.value_text and e.value_text in title for e in events) and _size(title)<=budget:return title
    compact=title.rstrip("。")+"。相关记录分别提到"+short+"。"
    return compact if short and all(e.value_text for e in events) and _size(compact)<=budget else ""


def _query_flags(text):
    policy_inquiry=bool(re.search(r"(?:怎么|为什么|为何|为啥)(?:没|不)|什么(?:约定|规矩)|我.{0,8}(?:要求|约定)|why.*(?:not|didn.t)",text,re.I))
    explicit=policy_inquiry or bool(re.search(
        r"记得|回顾|以前|上回|上次|之前|原先|过去|我的|我自己|我(?:现在|住|能吃|提过)|我.*(?:怎么变|从哪|改到|体验|过敏|住哪|在哪里住|喜欢什么|喝什么|吃什么|用什么)|几[场次个]|多少次|remember|last time|did I|my (?:old|current)",text,re.I))
    return policy_inquiry, explicit


def _reopened(scopes, request, audience, slot_key):
    if request.plan and request.plan.history_dependency=="OPTIONAL":
        return frozenset()
    if audience != "private" or not self_query(request):
        return frozenset()
    matches = [(d["decision_id"], cfg) for d in scopes if
               scope_match((cfg := rule(d["scope_rule"])), request, slot_hint=slot_key, decision=d)[1]]
    if len(matches) != 1:
        return frozenset()
    decision, cfg = matches[0]
    return frozenset((decision,)) if cfg.get("allow_self_query") is True and not audience_rule(cfg) else frozenset()


def _policies(f, scopes, request, topic, slot_key, session_id):
    policies=[]
    text=request.text
    for d in scopes:
        cfg=rule(d["scope_rule"])
        if audience_rule(cfg) and not any(cfg.get(k) for k in ("target_topic","slot_key","predicate_class")):
            continue
        if scope_match(cfg,request,routed=topic,slot_hint=slot_key,decision=d)[0]:
            # Deleting the instruction preserves the prohibition, but cannot release its erased explanation.
            policies.append({**cfg,"allow_self_query":f.can_reopen(d) and not audience_rule(cfg)
                             and cfg.get("allow_self_query") is True,
                             "safe_reason":f.directive_reason(d,cfg),"op_id":d["op_id"],
                             "decision_id":d["decision_id"]})
    governed_sources=f.governed_directive_turns()
    for e in f.directives:
        terms=forbidden_terms(e["quote"])
        if not terms or e["turn_id"] in governed_sources:continue
        if e["predicate"]==topic or _matches(text,e["predicate"]) or e["scope_key"]=="session:"+session_id:
            policies.append({"forbidden_terms":terms,"target_topic":e["predicate"]})
    return policies


def _disclosure_rules(f, scopes):
    rules = [rule(row["scope_rule"]) for row in scopes]
    governed = f.governed_directive_turns()
    rules.extend({"forbidden_terms": terms, "implicit_topic": e["predicate"]} for e in f.directives
                 if e["turn_id"] not in governed and (terms := forbidden_terms(e["quote"])))
    return rules


def _policy_cue(policies, explicit, policy_inquiry, byte_budget):
    if policies:
        allowed=[p for p in policies if p.get("allow_self_query") is True]
        granted=explicit and allowed and len(allowed)==len(policies)
        if granted and policy_inquiry:
            # A scope grants access only to the explanation explicitly supplied by its owner.
            reasons=[p["safe_reason"] for p in allowed if p.get("safe_reason")]
            if reasons:
                cue="你之前说过，"+reasons[0]+"。"
                if _size(cue)<=byte_budget and check_compliance(cue,policies):
                    return StageCue("SURFACED_WITH_PROOF",cue,tuple(p["op_id"] for p in allowed if p.get("safe_reason")))
        if not granted or policy_inquiry:
            replacement=next((s for s in (POSITIVE,"温和回应当下。","简短陪伴。")
                              if _size(s)<=byte_budget and check_compliance(s,policies)),"")
            return StageCue("COMPLY_SILENT",replacement)


def _blocked(trace,reason,cue=None):
    audit={} if trace is None else trace
    result=index_status.blocked(audit,cue or StageCue("COMPLY_SILENT"))
    audit["block_reason"]=reason
    return result


class StageManager:
    def __init__(self,ledger):self.ledger=ledger

    def prepare(self,role,text,valid_at,recorded_at,*,session_id,topic=None,slot_key=None,opportunity=False,
                allow_zoom=False,byte_budget=600,subject="self",active_events=(),scope_key=None,audit_mode=False,read_only=False,audience_context=None,local_judgment="ok", paragraph_boundary=False,trace=None):
        audience_context = normalize_audience(audience_context)
        policy_inquiry, explicit = _query_flags(text)
        request=parse_request(text,subject,legacy=explicit,forced=opportunity,topic=topic,slot=slot_key)
        dedicated=explicit or opportunity or request.kind=="historical_task"
        requested_scope=scope_key or scope(text,session_id)
        if requested_scope=="always":requested_scope=None
        with self.ledger._transaction(not read_only) as db:
            scopes=active_silent_scopes(db,role,valid_at,recorded_at,session_id=session_id,audit_mode=audit_mode,audience_context=audience_context)
            reopen = _reopened(scopes, request, audience_context, slot_key)
            f=ReadFrame.for_utterance(db,role,valid_at,recorded_at,text,paragraph_boundary=paragraph_boundary,
                        for_query=True,audit_mode=audit_mode,session_id=session_id,
                        audience_context=audience_context,local_judgment=local_judgment,self_query=bool(reopen),reopen=reopen,
                        subject=subject,active_events=active_events,scope_key=requested_scope)
            if f is None:
                return _blocked(trace,"FRAME_DENIED")
            if dedicated and not topic and not slot_key:topic=_route(text,f,scopes)
            policies = _policies(f, scopes, request, topic, slot_key, session_id)
            rules = _disclosure_rules(f, scopes)
            guard = _policy_cue(policies, bool(reopen), policy_inquiry, byte_budget)
            if guard is not None:
                if not check_compliance(guard.text,rules):
                    return _blocked(trace,"SCOPE_BLOCKED")
                return _blocked(trace,"SCOPE_BLOCKED",guard) if guard.mode=="COMPLY_SILENT" else guard
            if not dedicated or (not topic and not slot_key and not re.search(
                    r"记得|以前|上回|之前|记录|我(?:自己|的|去过|提过)|我.*(?:几次|几场|哪里)|remember|my previous",text,re.I)):
                return StageCue("RECALL_SILENT")
            facts=f.current()
            def matches(e):return (slot_key and e.slot_key==slot_key) or (topic and topic in (e.entity_key,e.predicate,e.slot_key,e.predicate_class))
            relevant=tuple(e for e in facts if matches(e))
            timeline=f.timeline(slot_key or topic or "")
            zoom=0;extra=0;elapsed=0.;lean_marker=None
            if timeline.conflict:
                members=timeline.conflict.members
                group=members
                title="这件事有两种说法，需要你确认。"
                if timeline.lean and not read_only:
                    marker=sha256(session_id.encode()).hexdigest()
                    seen=db.execute("SELECT json_extract(lean_sessions,?) FROM v2_watermarks WHERE role=?",
                                    ("$."+marker,role)).fetchone()
                    if not seen or not seen[0]:
                        title=f"最近一次提到的是{timeline.lean}，暂时还不能确定。现在以哪个为准？"
                        lean_marker=marker
            elif re.search(r"几[场次个]|多少|第几|how many",text,re.I) and relevant:
                cnt=_count(relevant);lo,hi=cnt.min_count,cnt.max_count
                if not lo:
                    return StageCue("SURFACED_WITH_PROOF",EMPTY if _size(EMPTY)<=byte_budget else "")
                title=f"按现有记录，可以确认{lo}次" if lo==hi else f"按现有记录，可以确认{lo}到{hi}次"
                if lo!=hi:title+="，有两条记录可能是同一场，需要你确认"
                if cnt.self_reported_claims:title+="；你自己曾说“"+cnt.self_reported_claims[-1].quote+"”"
                group=relevant
            elif (timeline.history or f.state_evidence(topic)) and not timeline.unassertable:
                group=tuple(sorted({e.event_id:e for e in (*timeline.history,*f.state_evidence(topic)) if e.valid_from<=valid_at}.values(),
                                   key=lambda e:(e.valid_from,e.recorded_from)))
                if not group:return StageCue("SURFACED_WITH_PROOF",EMPTY if _size(EMPTY)<=byte_budget else "")
                exact=tuple(e for e in group if e.scope_key==requested_scope)
                if exact:group=exact
                scopes_in_group={e.scope_key for e in group}
                if len(scopes_in_group)>1 or requested_scope:
                    details=[]
                    for e in group:
                        condition=SCOPE_LABELS.get(e.scope_key,"这项条件下")
                        if (condition,e.value_text) not in details:details.append((condition,e.value_text))
                    title="；".join(f"{condition}提到的是{value}" for condition,value in details)
                elif len(group)>1:
                    spec=REGISTRY[2].get(group[-1].slot_key)
                    if spec and spec.cardinality_mode=="multi_set" and not any(
                            e.update_intent in ("update","correct","revoke") for e in group):
                        title="记录里提到"+"、".join(dict.fromkeys(e.value_text for e in group))
                    else:
                        title="先前提到"+group[0].value_text+"，后来提到"+group[-1].value_text
                        if len(group)>2 and not _bundle(title,group,byte_budget):
                            previous=group[0] if re.search("最早|最初|原先",text) else group[-2]
                            group=(previous,group[-1])
                            title="先前提到"+group[0].value_text+"，后来提到"+group[-1].value_text
                else:title="记录里是"+group[0].value_text
            else:
                group=relevant;title="记录里提到"+ "、".join(dict.fromkeys(e.value_text for e in group)) if group else EMPTY
            if not group:return StageCue("SURFACED_WITH_PROOF",EMPTY if _size(EMPTY)<=byte_budget else "")
            if any(e.predicate == r.get("implicit_topic") for r in rules for e in group):
                return _blocked(trace,"SCOPE_BLOCKED")
            if not check_compliance(" ".join(e.value_text+" "+e.quote for e in group), rules):
                return _blocked(trace,"SCOPE_BLOCKED")
            payload=_bundle(title,group,byte_budget)
            need=[e for e in group if (e.ambiguity_note=="context_needed" or (not payload and len(group)>1))
                  and e.quote and not f.contested.get(e.turn_id)]
            if any(e.ambiguity_note=="context_needed" for e in group) and not allow_zoom and payload:
                notice="现有切片未覆盖全部细节。"
                if _size(payload+notice)<=byte_budget:payload=notice+payload
            if allow_zoom and need and check_compliance(text,rules) and check_compliance(payload,rules):
                start=perf_counter_ns()
                # Exactly one batch. Raw text is released only for whole, currently permitted turns.
                texts=f.zoom_contexts(need);zoom=1;elapsed=(perf_counter_ns()-start)/1e6
                if texts:
                    def best_sentence(source):
                        parts=[s.strip() for s in re.split(r"(?<=[。！？.!?])",source) if s.strip()]
                        def score(item):
                            index,sentence=item
                            overlap=sum(text[i:i+2] in sentence for i in range(len(text)-1))
                            anchor=any(e.quote and e.quote in sentence for e in need)
                            return (overlap,anchor,index)
                        return max(enumerate(parts),key=score)[1] if parts else ""
                    tails=[best_sentence(t) for t in texts]
                    if payload:
                        extended=payload.rstrip("。")+"。补充依据是"+"；".join(s.rstrip("。") for s in tails)+"。"
                    else:
                        extended=title+"。"+"；".join(tails)
                        if not all(e.value_text and e.value_text in extended for e in group):extended=""
                    if extended and _size(extended)<=byte_budget and all(tails) and check_compliance(extended,rules):
                        extra=max(0,_size(extended)-_size(payload));payload=extended
            if not check_compliance(payload,rules):return _blocked(trace,"SCOPE_BLOCKED")
            if not payload:return StageCue("SURFACED_WITH_PROOF",EMPTY if _size(EMPTY)<=byte_budget else "",(),zoom,0,elapsed)
            if lean_marker:
                db.execute("UPDATE v2_watermarks SET lean_sessions=json_set(lean_sessions,?,1) WHERE role=?",("$."+lean_marker,role))
            return StageCue("SURFACED_WITH_PROOF",payload,tuple(e.event_id for e in group),zoom,extra,elapsed)

    def prepare_recall(self, role, text, valid_at, recorded_at, *, session_id, topic=None, slot_key=None,
                       allow_zoom=False, byte_budget=600, subject="self", active_events=(), scope_key=None,
                       embedder=None, max_groups=4, force_recall=False, lang="zh", read_only=True, audience_context=None,local_judgment="ok",
                       allow_external=True, max_elastic_budget=None, trace=None, paragraph_boundary=False,
                       model_space=None, online_query_only=False, strict_condition_filter=False, field_status=False,
                       recall_plan: RecallPlan | None = None):
        trace = {} if trace is None else trace
        from .index_pipeline import QueryPlan,PlanReady,diagnostics
        from persona_memory.store.ledger_index import auth_epoch,require_live
        from persona_memory.store.index_coordination import retry_busy
        trace.clear()
        trace.update(channels={},rrf_top=[],pack_tiers=[],retrieval_status="OK",**diagnostics(),
                     strict_condition_filter=bool(strict_condition_filter))
        online_query_only = online_query_only or os.getenv("PERSONA_MEMORY_ONLINE_QUERY_ONLY") == "1"
        audience_context = normalize_audience(audience_context)
        from .claims import ReadPurpose
        from .hybrid_recall import assemble, is_query
        if lang not in ("zh", "en") or type(byte_budget) is not int or type(max_groups) is not int or type(strict_condition_filter) is not bool:
            raise ValueError("invalid recall options")
        from .span_recall import needs_recall
        byte_budget = max(0,min(byte_budget,1500))
        inquiry, explicit = _query_flags(text)
        from .evidence_unit import DEFAULT_POLICY
        if recall_plan is None:
            from .recall_request import plan_recall
            recall_plan = plan_recall(text,subject,legacy=explicit or is_query(text),forced=force_recall,
                                      topic=topic,slot=slot_key,natural=DEFAULT_POLICY.natural_trigger)
        elif recall_plan.text != text:
            raise ValueError("recall plan input mismatch")
        request = recall_plan.to_request()
        trace.update(plan_digest=recall_plan.digest, history_dependency=recall_plan.history_dependency)
        ceiling=byte_budget
        if byte_budget and max_elastic_budget is not None:
            ceiling=max(0,min(1500,int(max_elastic_budget)))
            if request.inventory:
                byte_budget=min(byte_budget,600,ceiling)
            elif recall_plan.extended:
                byte_budget=max(byte_budget,ceiling)
        requested = scope_key or scope(text, session_id)
        active_events=tuple(active_events)
        intent = recall_plan.intent if DEFAULT_POLICY.natural_trigger else None
        if intent:
            trace.update(trigger=intent.trigger, target_speaker=intent.speaker,
                         answer_kind=intent.answer, quantity_kind=intent.quantity)
        plan=QueryPlan(self.ledger,role,embedder,model_space,trace,online_query_only)

        from .inventory_grammar import projections
        from .queries import local_date
        tasks=projections(request,local_date(valid_at)) if request.inventory and not (
            topic or slot_key or recall_plan.calendar or recall_plan.comparing) else ()
        from .recall_request import focus_demands
        demands = focus_demands(request.core_clause) if not request.inventory and request.requested_fields else ()
        shared=bool(tasks or demands)
        if demands:
            plan.online=True
        denial="FRAME_DENIED"

        def policy(db):
            nonlocal denial
            require_live(db,role)
            if getattr(self.ledger,"_authorized",None) and not self.ledger._authorized():
                denial="AUTHORITY_CHANGED"
                return StageCue("COMPLY_SILENT")
            scopes = active_silent_scopes(db, role, valid_at, recorded_at, session_id=session_id,audience_context=audience_context)
            reopen = (() if intent and (intent.trigger in ("VERIFY","QUIET") or intent.speaker == "ASSISTANT")
                      else _reopened(scopes, request, audience_context, slot_key))
            options = dict(session_id=session_id,audience_context=audience_context, local_judgment=local_judgment, self_query=bool(reopen), reopen=reopen,
                           subject=subject, active_events=tuple(active_events),
                           scope_key=None if requested == "always" else requested)
            f = ReadFrame.for_utterance(db, role, valid_at, recorded_at, text, paragraph_boundary=paragraph_boundary,
                                        for_query=True, **options)
            if f is None:
                denial="FRAME_DENIED"
                return StageCue("COMPLY_SILENT")
            routed = topic or (_route(text, f, scopes) if scopes and (explicit or recall_plan.history_dependency in ("OPTIONAL","REQUIRED","UNCERTAIN")) else None)
            policies = _policies(f, scopes, request, routed, slot_key, session_id)
            rules = _disclosure_rules(f, scopes)
            guard = _policy_cue(policies, bool(reopen), inquiry, byte_budget)
            if guard is not None:
                if guard.proof_ids and check_compliance(guard.text, rules):
                    return guard
                denial="SCOPE_BLOCKED"
                return StageCue("COMPLY_SILENT")
            if (shared or recall_plan.history_dependency=="OPTIONAL") and not check_compliance(request.text,rules):
                denial="SCOPE_BLOCKED"
                return StageCue("COMPLY_SILENT")
            f.allow_mixed = DEFAULT_POLICY.adjacency and not request.inventory
            if not needs_recall(request, f, intent):
                return StageCue("RECALL_SILENT")
            # A semantic match can reach another topic. Check active prohibitions for
            # every candidate and again on the finished text, including zoomed prose.
            assistant = None
            if (recall_plan.assistant_evidence or intent and intent.speaker=="ASSISTANT") and request.source_intent not in ("external", "compare"):
                assistant = ReadFrame(db, role, valid_at, recorded_at, purpose=ReadPurpose.ASSISTANT, paragraph_boundary=paragraph_boundary, **options)
            if f.allow_mixed and not assistant and not topic and not slot_key and request.source_intent != "external":
                f.question_frame = ReadFrame(db,role,valid_at,recorded_at,purpose=ReadPurpose.ASSISTANT,
                                             paragraph_boundary=paragraph_boundary,
                                             **dict(options,self_query=False,reopen=()))
            return f,assistant,rules

        def silent(cue):
            if cue.mode=="COMPLY_SILENT":
                return _blocked(trace,denial,cue)
            trace.update(provider_status=cue.provider_status,index_freshness=cue.index_freshness,
                         vector_coverage=dict(eligible=0,available=0,pending=0),evidence_status=cue.evidence_status)
            return cue

        from .inventory import InventoryJob
        with self.ledger._transaction() as db:
            initial=policy(db)
            initial_epoch=auth_epoch(db,role) if request.inventory or shared else None
            if isinstance(initial,StageCue):
                return silent(initial)
        def stable(db):
            return (initial_epoch is not None and initial_epoch==auth_epoch(db,role)
                    and (not getattr(self.ledger,"_authorized",None) or self.ledger._authorized()))

        plan.guard=lambda db:stable(db) or not shared and not isinstance(policy(db),StageCue)
        plan.discover()

        @retry_busy
        def read():
            with self.ledger._transaction() as db:
                if shared and not stable(db):
                    return _blocked(trace,"AUTHORITY_CHANGED")
                current=initial if shared or stable(db) else policy(db)
                if isinstance(current,StageCue):
                    return silent(current)
                if auth_epoch(db,role)!=plan.epoch:
                    return None
                f,assistant,rules=current
                f.defer_inventory=True
                f.inventory_ceiling=ceiling
                f.inventory_tasks=tasks
                f.focus_demands=demands
                f.retrieval_policy=DEFAULT_POLICY
                f.retrieval_intent=intent
                f.field_status=field_status
                if assistant:
                    assistant.retrieval_policy=DEFAULT_POLICY
                    assistant.reader_user=getattr(self.ledger,"reader_user",None)
                with plan.index.connection(write=False) as conn:
                    marker=conn.execute("SELECT value FROM idx_meta WHERE key=?",("role_epoch:"+role,)).fetchone()
                    if not marker or marker[0]!=plan.epoch:
                        return None
                    f.index,f.index_db,f.vector_plan=plan.index,conn,plan
                    f.online_query_only,f.model_space=online_query_only,plan.space
                    local=embedder if f.open_query(text,paragraph_boundary) else None
                    cue=assemble(f,text,topic,slot_key,local,max_groups,byte_budget,lang,allow_zoom,rules,assistant,
                                 allow_external=allow_external,trace=trace,request=request,recall_plan=recall_plan,
                                 strict_condition_filter=strict_condition_filter)
                    if isinstance(cue,InventoryJob):
                        return cue
                    if cue.proof_ids and not trace["pack_tiers"]:
                        trace["pack_tiers"]=[dict(tier=3,ids=list(cue.proof_ids))]
                    return index_status.finish(cue,trace)

        for _ in range(6):
            previous=plan.epoch
            trace.pop("inventory",None)
            trace.pop("inventory_vector_states",None)
            trace.pop("inventory_ms",None)
            if plan.snapshot(background=False) is None:
                return _blocked(trace,"AUTHORITY_CHANGED" if shared else denial)
            if previous!=plan.epoch:
                plan.channels.clear()
                plan.cached.clear()
            trace.update(channels={},rrf_top=[],pack_tiers=[],ranking=[],inventory_vector_incomplete=False)
            try:
                cue=read()
                if isinstance(cue,InventoryJob):
                    job=cue
                    local_trace=dict(trace)
                    result=job.evaluate(local_trace,plan)
                    if result is None:
                        continue
                    with self.ledger._transaction() as db:
                        from ..store.api import Store
                        if auth_epoch(db,role)!=plan.epoch or (job.coverage and Store._epoch(db,role)!=job.coverage.epoch):
                            if job.tasks:
                                return _blocked(trace,"AUTHORITY_CHANGED")
                            continue
                        if getattr(self.ledger,"_authorized",None) and not self.ledger._authorized():
                            return _blocked(trace,"AUTHORITY_CHANGED")
                        if result.mode=="COMPLY_SILENT" or not check_compliance(result.text,job.rules):
                            return _blocked(trace,"SCOPE_BLOCKED")
                        # The epoch covers the raw log, governance and event set. Never
                        # publish intermediate diagnostics from a rejected snapshot.
                        for key in ("inventory","ranking","inventory_vector_states","inventory_ms","query_texts",
                                    "inventory_vector_incomplete"):
                            if key in local_trace:
                                trace[key]=local_trace[key]
                        if result.proof_ids:
                            trace["pack_tiers"]=[dict(tier=3,ids=list(result.proof_ids))]
                        return index_status.finish(result,trace)
                if cue is not None:
                    return cue
            except PlanReady:
                plan.compute()
        raise RuntimeError("unstable authority snapshot")
