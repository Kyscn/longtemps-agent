"""Pack complete authorized witnesses first, then spend spare bytes on context."""
from dataclasses import replace
import re
from time import perf_counter_ns
from .stage_manager import StageCue, check_compliance


def pack_complete(lines,sources,rules,budget,status="EVIDENCE_PRESENT"):
    """An indivisible typed witness, including computed counts and two-sided changes."""
    text="\n".join(lines)
    if text and len(text.encode())<=budget and check_compliance(text,rules):
        return StageCue("SURFACED_WITH_PROOF",text,tuple(dict.fromkeys(sources)),evidence_status=status)
    return None


def _contains(large, small):
    return all(any(a[:2]==b[:2] and a[4:]==b[4:] and a[2]<=b[2] and b[3]<=a[3]
                   for a in large) for b in small)


def deduplicate(groups):
    """Merge proofs only when their actual typed source intervals are retained."""
    result = []
    for g in groups:
        if not g.unit or g.mode not in ("raw","fact") or g.unit.kind == "accepted":
            result.append(g)
            continue
        merged = g
        position = len(result)
        for j in range(len(result)-1,-1,-1):
            other = result[j]
            if (not other.unit or other.mode not in ("raw","fact") or other.unit.kind=="accepted"
                    or other.unit.attribution != g.unit.attribution):
                continue
            a,b = merged.unit.source_intervals,other.unit.source_intervals
            if not (_contains(a,b) or _contains(b,a)):
                continue
            if any(e.scope_key!="always" for e in (*merged.events,*other.events)):
                continue
            outer = other if _contains(b,a) else merged
            events = tuple({e.event_id:e for e in (*other.events,*merged.events)}.values())
            merged = replace(outer, events=events, mode="fact" if events else outer.mode)
            merged = replace(merged, unit=replace(outer.unit, mode=merged.mode,proof_ids=merged.sources(),
                anchor_keys=other.unit.anchor_keys | merged.unit.anchor_keys,
                supported_fields=other.unit.supported_fields | merged.unit.supported_fields))
            position = j
            result.pop(j)
        result.insert(position,merged)
    return result


def coordinate(groups, render, fits, limit, trace, *, coverage=None, deliverable=None):
    """Bounded subset search. Context expansion cannot consume reserved minima."""
    candidates = []
    if coverage:
        # Reserve a representative for each relation before cutting off
        # repetitive top ranks. Shorter alternatives matter at small budgets.
        best={}
        first={}
        for i,g in enumerate(groups):
            line=render(g)
            if not line or not fits([line]):
                continue
            for pair in coverage(g,line):
                first.setdefault(pair,i)
                best[pair]=min(best.get(pair,(float("inf"),i)),(len(line.encode()),i))
        order=dict.fromkeys([*sorted(first.values()),*sorted(i for _,i in best.values()),*range(len(groups))])
        groups=[groups[i] for i in order]
    for group in deduplicate(groups[:48]):
        line = render(group)
        if line and fits([line]):
            candidates.append((group,line,len(line.encode())))
        if len(candidates) == 24:
            break
    # (chosen indices, anchors, fields, relevance, actual cost including separators)
    states = [((),frozenset(),frozenset(),0.,0)]

    def merit(state):
        chosen, keys, fields, relevance, size = state
        if coverage:
            return len(fields), -len(chosen), relevance, -size
        return len(keys)+len(fields), len(chosen), relevance, -size

    for i,(g,line,cost) in enumerate(candidates):
        options = []
        keys = g.unit.anchor_keys if g.unit else frozenset()
        fields = g.unit.supported_fields if g.unit else frozenset()
        if coverage:
            fields=coverage(g,line)
        for chosen, covered, present, score, size in states:
            if coverage and fields<=present:
                continue
            if len(chosen) >= limit or not fits([candidates[j][1] for j in chosen]+[line]):
                continue
            options.append((chosen+(i,), covered|keys, present|fields,
                            score+1/(i+1),size+cost+bool(chosen)))
        states += options
        if len(states)>128:
            # Preserve space-efficient alternatives at each cardinality.
            states = sorted(states,key=merit,reverse=True)[:112] + sorted(states,key=lambda x:x[-1])[:16]
    if deliverable:
        states=[s for s in states if deliverable([candidates[i][1] for i in s[0]],s[2])] or [states[0]]
    chosen,_,_,_,size = max(states,key=merit)
    trace["reserved_bytes"] = size
    return [candidates[i][0] for i in chosen]


def pack(frame, ranked, rules, budget, limit, en, count, zoom, trace, notice="", *, witness_only=False, demands=()):
    from .hybrid_recall import _render, _date_label
    from .span_recall import sentence_spans, _render_span
    def segment(span):
        return next((whole for whole in frame.literal_segments(span) if whole.start<=span.start and
                     whole.text[span.start-whole.start:span.start-whole.start+len(span.text)]==span.text),None)


    def allowed(span):
        if getattr(frame, "allow_mixed", False) and span in frame.mixed_statements():
            return check_compliance(span.text,rules)
        if span.speaker == "assistant" and not span.proof and hasattr(frame,"question_frame"):
            return span in frame.question_frame.authorized_assistant_spans() and check_compliance(span.text,rules)
        whole=segment(span)
        if whole:
            return check_compliance(span.passage(),rules) and (not span.parent or allowed(span.parent))
        event=frame.rows.get(span.proof)
        return bool(event and frame._status(event)=="open" and check_compliance(span.passage(),rules)
                    and not frame._raw_masked(span.turn_id,span.text,event=event)
                    and (not span.parent or allowed(span.parent)))

    def render(group):
        if any(frame._status(frame.rows[e.event_id])!="open" for e in group.events):
            return ""
        if any(not allowed(s) for s in group.spans):
            return ""
        if group.mode in ("qa_pair","anaphora_pair"):
            from .adjacency import render_pair
            return render_pair(group)
        if group.mode == "assistant_statement":
            return "[助手原文｜非用户陈述]" + " / ".join(e.quote for e in group.events)
        if group.mode == "assistant_literal":
            return "[助手原文｜非用户陈述]" + group.spans[0].text
        if not group.events or group.mode=="accepted":
            return _render_span(group.spans[0])
        full,heading=_render(group,en,count)
        if not group.spans or any(not e.quote for e in group.events):
            return full
        body=" / ".join(dict.fromkeys(s.text for s in group.spans))
        if group.mode=="fact" and all(e.scope_key=="always" for e in group.events):
            tag=_date_label(group.events,en)
            if tag:
                return tag+"[用户原文]"+body
            return _render_span(group.spans[0]) if len(group.spans)==1 else body
        return heading+" — "+body

    def window(group):
        if demands or witness_only or group.mode == 'assistant_literal' or len(group.spans)!=1 or group.spans[0].parent:
            return None,(),None
        anchor=group.spans[0]
        whole=segment(anchor)
        if whole is None or not allowed(anchor):
            return None,(),None
        parts=tuple(sentence_spans(whole))
        pos=next((i for i,s in enumerate(parts) if s.start<=anchor.start
                  and anchor.start+len(anchor.text)<=s.start+len(s.text)),None)
        return whole,parts,pos

    def extend(group,whole,parts):
        if not parts or not all(allowed(s) for s in parts):
            return ""
        begin=parts[0].start
        end=parts[-1].start+len(parts[-1].text)
        original=whole.text[begin-whole.start:end-whole.start]
        expanded=replace(group.spans[0],start=begin,text=original)
        return render(replace(group,spans=(expanded,)))

    def fits(lines):
        body="\n".join(lines+([notice] if notice else []))
        return len(body.encode())<=budget and check_compliance(body,rules)

    policy = getattr(frame, "retrieval_policy", None)
    coordinated = not witness_only and policy and policy.coordinated_pack
    if demands:
        from .relations import focus_coverage
        from .span_recall import _FIELD_LABELS
        def coverage(group,line):
            return focus_coverage(frame,group,demands,line)
        def missing_note(present):
            absent=set(demands)-present
            if not absent:
                return ""
            return ("Missing: " if en else "未确认：")+"、".join(
                name+(" "+field if en else "的"+_FIELD_LABELS[field])
                for name,field in sorted(absent))
        def deliverable(lines,present):
            extra=missing_note(present)
            return fits(lines+([extra] if extra else []))
        ranked = coordinate(ranked,render,fits,limit,trace,coverage=coverage,deliverable=deliverable)
    elif coordinated:
        ranked = coordinate(ranked, render, fits, limit, trace)
    selected,lines,tiers=[],[],[]
    seen=set()
    windows=[]
    for group in ranked:
        if len(selected)>=limit:
            break
        line=render(group)
        whole,parts,pos=window(group)
        if pos is not None and line and not (group.unit and policy.complete_units):
            # Keep a condition across a sentence boundary with its consequent.
            before=pos
            after=pos+1
            if pos and re.match(r"^(?:仅当|只有|如果|倘若|除非|前提是|if\b|only if\b|unless\b)",parts[pos-1].text,re.I):
                before-=1
            if after<len(parts) and re.match(r"^(?:仅限|前提是|除非|条件是|provided that\b|unless\b)",parts[after].text,re.I):
                after+=1
            if after<len(parts) and re.match(r"^(?:否则|那么|则|但不得|otherwise\b|then\b)",parts[after].text,re.I):
                after+=1
            if before!=pos or after!=pos+1:
                line=extend(group,whole,parts[before:after])
        intervals={(s.turn_id,s.start,s.start+len(s.text)) for s in group.spans}
        if not line or intervals and intervals<=seen or not fits(lines+[line]):
            continue
        seen.update(intervals)
        selected.append(group)
        windows.append((whole,parts,pos))
        lines.append(line)
        tiers.append(3)
    if not lines:
        return StageCue("SURFACED_WITH_PROOF",evidence_status="INCOMPLETE_EVIDENCE")
    if demands:
        present=set().union(*(coverage(g,line) for g,line in zip(selected,lines)))
        notice=missing_note(present)
        trace["missing_fields"]=bool(notice)
        if not deliverable(lines,present):
            return StageCue("SURFACED_WITH_PROOF",evidence_status="INCOMPLETE_EVIDENCE")
    base=len("\n".join(lines+([notice] if notice else [])).encode())
    if coordinated:
        trace["reserved_bytes"] = base
    start=perf_counter_ns()
    events=[e for g in selected for e in g.events if g.mode not in ("conflict","change","history")]
    need=frame.zoom_candidates(events) if zoom and base+len(" — ".encode())<budget else ()
    contexts=frame.zoom_contexts(need,keyed=True) if need else {}
    for i,g in enumerate(selected):
        whole,parts,pos=windows[i]
        if pos is None:
            continue
        anchor=g.spans[0]
        for tier,members in ((1,parts),(2,parts[max(0,pos-1):pos+2])):
            # A selected sibling already owns its interval.
            if any(not allowed(s) or (s.start!=parts[pos].start and
                   (s.turn_id,s.start,s.start+len(s.text)) in seen) for s in members):
                continue
            if policy and policy.complete_units and not witness_only:
                from .evidence_unit import literal_sentence
                if any(s.start != parts[pos].start and not literal_sentence(s.text) for s in members):
                    continue
                if any(t==s.turn_id and a<s.start+len(s.text) and s.start<b
                       and (a,b)!=(anchor.start,anchor.start+len(anchor.text))
                       for s in members for t,a,b in seen):
                    continue
            extras=[s.text for s in members if s.text not in lines[i]]
            if not extras or notice or (g.events and not zoom):
                continue
            candidate=lines.copy()
            candidate[i]=extend(g,whole,members)
            if not candidate[i]:
                continue
            if fits(candidate):
                lines=candidate
                tiers[i]=tier
                seen.update((s.turn_id,s.start,s.start+len(s.text)) for s in members)
                break
    for i,g in enumerate(selected):
        for e in g.events:
            context=contexts.get(e.turn_id,"").splitlines()
            position=next((n for n,s in enumerate(context) if e.quote and
                           (e.quote.strip() in s or s in e.quote)),None)
            if position is None:
                continue
            for sentence in context[max(0,position-1):position+2]:
                if not sentence or sentence in "\n".join(lines) or not check_compliance(sentence,rules):
                    continue
                candidate=lines.copy()
                candidate[i]+=" — "+sentence
                if fits(candidate):
                    lines=candidate
                    tiers[i]=min(tiers[i],2)
                    break
    trace["pack_tiers"]=[dict(tier=t,ids=list(g.sources())) for t,g in zip(tiers,selected)]
    if notice:
        lines.append(notice)
    body="\n".join(lines)
    status="EXTERNAL_REFERENCE_ONLY" if all(g.mode=="external" for g in selected) else "EVIDENCE_PRESENT"
    if notice:
        # A separate unmet condition has no confirmed record for that situation.
        status="INCOMPLETE_EVIDENCE" if trace.get("missing_fields") else "NO_CONFIRMED_RECORD"
    return StageCue("SURFACED_WITH_PROOF",body,tuple(dict.fromkeys(p for g in selected for p in g.sources())),
                    int(bool(need)),len(body.encode())-base if need else 0,
                    (perf_counter_ns()-start)/1e6 if need else 0,evidence_status=status)

