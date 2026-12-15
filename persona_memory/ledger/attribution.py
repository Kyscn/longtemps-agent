"""Governed, read-only source projections. No assistant span is written into the log."""
from dataclasses import replace
from datetime import datetime
import json
import re

from .claims import ReadPurpose
from .lexicon import capture_allowed, forbidden_terms
from .relations import target
from .stage_manager import check_compliance
from .evidence_pack import pack_complete
from ..store.source_governance import restrictions

_ADVICE = re.compile(r"建议|提议|推荐|不妨|可以试|我(?:会|想|宁愿)选|我选|最好")
_ALTERNATIVES = re.compile(r"或者|还是|或是|也可以|另一|分别|[、]|(?:和|与|以及|还有).{1,12}(?:放|搁|收|在)")
_EXPLICIT = re.compile(r"(?:^|[，,。])([^，,。？\s]{2,14}?)(?:推荐|建议|提议)")


def drawer(frame,personal,rules):
    user=getattr(frame,"reader_user",None)
    if not user or frame.purpose!=ReadPurpose.ASSISTANT or frame.request_locked:
        return
    blocked,objects=restrictions(frame.db,frame.role)
    rows=frame.db.execute("""SELECT d.turn_key,d.turn_id,d.session_id,d.assistant_event_ref,
            d.assistant_text,d.completed_at,v.value FROM assistant_speech_drawer d
        JOIN heads h ON h.role=d.role AND h.collection='turns' AND h.key=d.turn_key AND h.retired=0
        JOIN versions v ON v.role=h.role AND v.collection=h.collection AND v.key=h.key AND v.revision=h.revision
        WHERE d.role=? AND d.user_id=?""",(frame.role,user))
    for key,tid,sid,ref,body,stamp,value in rows:
        turn=json.loads(value)
        parent=personal.get(tid)
        if (not parent or parent.session_id!=sid or parent.text!=turn.get("user_text")
                or ("turns",key) in objects or {tid,ref,turn.get("user_event_ref")}&blocked
                or turn.get("origin")!="main" or not turn.get("completed") or not turn.get("user_record_public")
                or any(turn.get(k) for k in ("private","sensitive","local_only","care_source","pasted_text_captured"))
                or any(turn.get(k)!=v for k,v in dict(user_id=user,turn_id=tid,session_id=sid,
                    assistant_event_ref=ref,assistant_text=body,completed_at=stamp).items())
                or int(datetime.fromisoformat(stamp).timestamp())>min(frame.v,frame.r)
                or not capture_allowed(body) or forbidden_terms(body) or frame._raw_masked(tid,body)
                or frame._raw_masked(ref,body) or not check_compliance(body,rules)):
            continue
        yield parent,body,tid+"/assistant/"+ref


def context(frame,personal,parent,object_name):
    """Only an uninterrupted discussion of a single named object can license ellipsis."""
    if not parent or not object_name or _ALTERNATIVES.search(parent.text):
        return None
    if re.search(r"[和与及]|还有|另外|[；;]",parent.text):
        return None
    if object_name in parent.text:
        return parent
    if not re.search(r"(?:说|表示|觉得)(?:[他她]|自己)(?:放|搁|收|藏|摆|挪|选)(?:在|到)|[它这那]个?",parent.text):
        return None
    rows=frame.db.execute("""SELECT turn_id FROM v2_raw_spans
        WHERE role=? AND session_id=? AND speaker='user' AND created_at<?
        ORDER BY created_at DESC,rowid DESC LIMIT 1""",(frame.role,parent.session_id,parent.at))
    prev=rows.fetchone()
    before=personal.get(prev[0]) if prev else None
    if (before and 0 < parent.at-before.at <= 3600 and object_name in before.text and not _ALTERNATIVES.search(before.text)
            and not re.search(r"[和与及]|还有|另外|[；;]",before.text)
            and not any(d["action_type"]=="TOMBSTONE_DELETE" and before.at<=d["created_at"]<=parent.at
                        for d in frame.governance)):
        return before
    return None


def projected_cue(frame,assistant,request,route,rules,budget,allow_external,empty):
    """None means continue normal ranking. An explicit but ambiguous source abstains."""
    q=request.core_clause
    t=target(q,route.speaker,request.requested_fields)
    name=_EXPLICIT.search(q)
    own=route.speaker=="ASSISTANT" and assistant
    named=name and not re.search(r"我|你|助手|谁",name[1])
    third=t.subject not in ("","self") and t.object
    if not (own or named or third) or request.adoption or request.source_intent=="compare":
        return None
    personal={s.turn_id:s for s in frame.authorized_spans() if not s.parent}
    if third and not own and not named:
        reports=[s for s in personal.values() if re.search(re.escape(t.subject)+r"(?:说|表示|觉得)(?:他|她|自己)",s.text)]
        if not reports or any(t.object in s.text for s in reports):
            return None
        linked=[s for s in reports if context(frame,personal,s,t.object)]
        if len(linked)!=1:
            return empty
        source=linked[0]
        from .span_recall import _render_span
        anchor=context(frame,personal,source,t.object)
        cue=pack_complete([_render_span(source)],source.sources(),rules,budget)
        return replace(cue,context_ids=(anchor.turn_id,)) if cue else empty
    if own:
        # A public user question can be a discussion anchor for a reply.
        # It must never be returned as a factual assertion or adoption.
        personal.update(frame._mixed)
        candidates=drawer(assistant,personal,rules)
    else:
        if not allow_external:
            return empty
        external=[s for s in frame.authorized_external_spans() if name[1] in s.text and check_compliance(s.text,rules)]
        if not external:
            return None if request.source_intent=="external" else empty
        candidates=((personal.get(s.turn_id.partition("/external/")[0]),s.text,s.turn_id) for s in external)
    found=[]
    for parent,body,proof in candidates:
        if (body.rstrip().endswith(("?","？")) or _ADVICE.search(q) and not _ADVICE.search(body)
                or re.search(r"记不清|没有建议|没建议|不确定|不推荐|无法确认",body)):
            continue
        if t.object and t.object in body:
            anchor=None
        elif t.object:
            anchor=context(frame,personal,parent,t.object)
            if not anchor:
                continue
        elif not own or not re.fullmatch(r"你(?:刚才|上次|当时|之前)?(?:说|讲)(?:过|了)?什么[？?]?",q):
            continue
        else:
            anchor=None
        if _ALTERNATIVES.search(body) or len(_ADVICE.findall(body))>1:
            return empty
        label="[助手原文｜非用户陈述，未确认采纳]" if own else "[外部来源｜非个人事实，未确认采纳]"
        context_ids=()
        if anchor:
            context_ids=tuple(dict.fromkeys((anchor.turn_id,parent.turn_id)))
            label+="[讨论对象："+t.object+"]"
        found.append((label+body,proof,context_ids))
    if not found:
        return empty if named and not own else None
    if len(found)!=1:
        return empty
    line,proof,context_ids=found[0]
    status="EVIDENCE_PRESENT" if own else "EXTERNAL_REFERENCE_ONLY"
    cue=pack_complete([line],[proof],rules,budget,status)
    return replace(cue,context_ids=context_ids) if cue else empty
