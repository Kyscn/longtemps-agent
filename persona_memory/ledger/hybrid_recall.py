"""Rank only projected, authorized evidence, then pack entire proof groups."""
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPException
import math
import re
import unicodedata

from .queries import _count
from .registry import REGISTRY
from .slot_projection import frequency_activity
from .stage_manager import EMPTY, StageCue, SCOPE_LABELS, check_compliance


_ASSISTANT = re.compile(r"你.{0,6}(?:提过|提议|建议|推荐|答应|说过|确认)|助手|答应|按.{0,6}说的|"
                        r"\b(?:assistant|you (?:once )?(?:said|agreed|promised)|suggest(?:ed|ion)?|recommend(?:ed|ation)?|propos(?:ed|al))\b", re.I)
_SELF_ADVICE = re.compile(r"我(?:当时|以前|曾经|之前)?(?:提过|提议|建议|推荐|答应)|"
                          r"\b(?:I|we) (?:once )?(?:suggest\w*|recommend\w*|propos\w*|agreed|promised)\b", re.I)


def assistant_requested(text):
    if re.search(r"(?:助手|你).{0,8}(?:提过|提议|建议|推荐|答应|确认)|\byou\s+(?:suggest|recommend|propos|agree|promis)", text, re.I):
        return True
    return not _SELF_ADVICE.search(text) and bool(_ASSISTANT.search(text) or re.search(
        r"(?:之前|当时|上次)提过|\b(?:agreed|promised)\b", text, re.I))


_NEGATIVE = re.compile(r"不|没|别|忌|怕|讨厌|反感|过敏|反应|受不了|\b(?:dislik\w*|avoid\w*|allerg\w*|hate|reaction|not|never|don['’]t)\b", re.I)
_LABELS = {
    "plan": ("[计划/未确认]", "[Plan/Unconfirmed]"),
    "commitment": ("[约定/承诺]", "[Commitment]"),
    "uncertain": ("[未确定/随口一提]", "[Uncertain/Tentative]"),
    "negative": ("[否定/忌口]", "[Negation/Avoidance]"),
    "assistant": ("[助手曾提议，用户未确认]", "[Assistant suggestion, unconfirmed by user]"),
}
_IDENTIFIER = re.compile(r"序列号|单号|编号|型号|\b(?:serial|tracking|registration|reference|account) (?:number|code|id)\b", re.I)
_COUNT_QUERY = re.compile(r"几[场次个]|多少(?:次|场|个)|第几次|how many", re.I)

def is_query(text):
    return bool(assistant_requested(text) and re.search(r'[?？]|提过|当时|原先|以前|上次|曾经|之前|\bdid you\b', text, re.I) or re.search(r"\b(?:what|where|when|who|which|how many|how often|did i|have i|my)\b|"
                          r"我.*(?:哪|什么|几|多少|怎么|何时|谁)|还记得|上次|上回|之前|提到过|回忆", text, re.I))


_STOP = set("""the and was were for with from have which where when who what how did you your
my mine our does are any that this had has many about last remember previously tell said
can could would please before after then now often current used like favorite favourite""".split())
_ZH_STOP = set("我的 我们 以前 记得 之前 上次 什么 哪些 哪个 多少 怎么 后来 现在 提到 以前 曾经 是在 的是 我在 当时 说过 喜欢 平时".split())
_INTENTS = {
    "residence": r"住哪|住址|住在|居住|现居|\b(?:reside|live|lived|living|address|residence)\b",
    "commute": r"通勤|上班.{0,3}(?:坐|搭|怎么)|\bcommut\w*",
    "diet": r"饮食|忌口|爱吃|吃什么|喝什么|\b(?:diet|meal|food|eat|drink|breakfast|lunch|dinner)\b",
    "health": r"医嘱|病情|医疗|过敏|用药|\b(?:allerg\w*|medication|medical|health)\b",
    "work": r"工作|任职|雇主|\b(?:employer|employed|job|occupation)\b",
    "travel_trip": r"去过|游览|旅行|\b(?:trip|visited|visit|traveled|travelled)\b",
    "routine_hobby": r"爱好|兴趣|作息|\b(?:hobby|hobbies|pastime|routine)\b",
    "education": r"学校|就读|考试|\b(?:exam|school|study|studied)\b",
    "identity_profile": r"籍贯|老家|生日|血型|\b(?:hometown|birthday)\b",
}


def _terms(s):
    s = unicodedata.normalize("NFKC", s).casefold()
    for word in re.findall(r"[a-z0-9]+", s):
        if len(word) < 3 or word in _STOP:
            continue
        yield re.sub(r"(?:ing|ed|s)$", "", word) if len(word) > 4 else word
    for block in re.findall(r"[\u3400-\u9fff]+", s):
        yield from (block[i:i+2] for i in range(len(block)-1) if block[i:i+2] not in _ZH_STOP)


def _tokens(s):
    return set(_terms(s))


def _overlap(query, document):
    direct = query & document
    # Related English forms sometimes share a stem beyond a simple suffix.
    partial = {q for q in query-direct if q.isascii() and len(q)>=4 and
               any(d.isascii() and len(d)>=4 and (d.startswith(q) or q.startswith(d)) for d in document)}
    return len(direct) + 0.75*len(partial)


@dataclass(frozen=True)
class Group:
    events: tuple
    mode: str
    parts: tuple = ()
    spans: tuple = ()
    unit: object = None

    def passage(self):
        passages = [s.passage() for s in self.spans]
        passages.extend(e.quote or e.value_text for e in self.events
                        if not any(s.proof == e.event_id and e.quote and e.quote in s.text for s in self.spans))
        return " ".join(dict.fromkeys(passages))

    def material(self):
        return " ".join(dict.fromkeys(t for e in self.events for t in
                        (e.predicate_class, e.slot_key or "", e.predicate, e.value_text) if t)) + " " + self.passage()

    def turns(self):
        return tuple(dict.fromkeys([e.turn_id for e in self.events] + [s.turn_id for s in self.spans] +
                                   [s.parent.turn_id for s in self.spans if s.parent]))

    def sources(self):
        return tuple(dict.fromkeys([e.event_id for e in self.events] +
                                   [i for s in self.spans for i in s.sources()]))


def _projected_groups(frame, historical):
    # Partition identifies a single conditional comparison. Its private keys never enter ranking.
    projected = set()
    for key in frame._parts:
        t = frame.timeline(key[1], partition=key)
        if t.conflict:
            events = t.conflict.members
            if len(events) >= 2:
                yield Group(events, "conflict")
            continue
        if t.unassertable:
            continue
        if not t.current:
            past = tuple(e for e in t.history if e.valid_from <= frame.v)
            if historical and past:
                yield Group(past, "history")
            continue
        e = t.current[-1]
        projected.update(x.event_id for x in t.current)
        exclusive = REGISTRY[2][key[1]].cardinality_mode == "mutex_single"
        events = tuple({x.event_id: x for x in t.history if x.valid_from <= frame.v}.values()) if exclusive else (e,)
        yield Group(events, "change" if len(events)>1 else "fact")
    for e in frame.current():
        if e.event_id not in projected:
            yield Group((e,), "fact")
    if historical:
        for predicate in sorted(frame.past_state_predicates()):
            for e in frame.state_evidence(predicate):
                if e.valid_to is not None and e.valid_to <= frame.v:
                    yield Group((e,), "history")


def _groups(frame, historical):
    by_entity = defaultdict(list)
    for group in _projected_groups(frame, historical):
        e = group.events[-1]
        spec = REGISTRY[2].get(e.slot_key)
        if (group.mode == "conflict" or e.modality not in ("state","preference") or not spec
                or spec.cardinality_mode not in ("mutex_single","multi_set")):
            yield group
            continue
        member = e.value_key if spec.cardinality_mode == "multi_set" else e.entity_key
        if e.slot_key == "routine.frequency":
            member = frequency_activity(e.quote) or e.entity_key
        by_entity[(e.subject, e.slot_owner, e.slot_key, member)].append(group)
    for parts in by_entity.values():
        if len(parts) == 1:
            yield parts[0]
        else:
            events = tuple({e.event_id:e for g in parts for e in g.events}.values())
            yield Group(events, "composite", tuple(parts))


def _named(query, event):
    # Match a whole explicit value/identifier; incidental overlap with the evidence
    # sentence is insufficient for a negative or a count about a particular object.
    for term in (event.value_text, event.value_key, event.entity_key):
        if not term or len(term.strip()) < 2 or term.casefold() in {"self","user","assistant"}:
            continue
        pattern = re.escape(term.strip())
        if term.isascii():
            pattern = r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])"
        if re.search(pattern, query, re.I):
            return True
    return False


def _negative_target(query, e):
    if _named(query, e):
        return True
    # A short name can be grounded inside a longer display value or directly
    # after an avoidance verb. A match elsewhere in the sentence is insufficient.
    targets = [e.value_text]
    targets += re.findall(r"(?:不(?:再)?(?:吃|喝|用|碰|喜欢)|没(?:有)?(?:采用|采纳|用)|未(?:曾)?(?:采用|采纳)|讨厌|受不了|忌口|避开|反感|害怕)([^的了，。！？；、\s]{2,10})", e.quote)
    targets += re.findall(r"\b(?:avoid|dislike|hate|allergic to|never eat)\s+(?:the\s+)?([\w'-]+(?:\s+[\w'-]+)?)", e.quote, re.I)
    shared = _tokens(query) & _tokens(" ".join(filter(None, targets)))
    return any((t.isascii() and t.isalpha() and len(t) >= 3) or
               (len(t) == 2 and set(t) <= _chars(t)) for t in shared)


def auxiliary_groups(frame, text, assistant):
    for mode in ("plan", "commitment"):
        for e in frame.planned_evidence(mode):
            if e.polarity == "affirm":
                yield Group((e,), mode)
    for e in frame.soft_uncertain():
        yield Group((e,), "uncertain")
    for e in frame.negative_evidence():
        if _NEGATIVE.search(text) or _negative_target(text, e):
            yield Group((e,), "negative")
    if assistant:
        for e in assistant.current():
            if e.polarity == "affirm":
                yield Group((e,), "assistant")


def _semantic_queries(embedder, texts, query_count):
    """Score one shared passage batch against each query in its prefix."""
    if not embedder or len(texts) <= query_count:
        return []
    try:
        vectors = list(embedder(texts))
        if len(vectors) != len(texts):
            return []
        def unit(v):
            if not v or len(v) != len(vectors[0]) or not all(type(n) in (float,int) and math.isfinite(n) for n in v):
                raise ValueError
            norm = math.hypot(*v)
            if not norm or not math.isfinite(norm):
                raise ValueError
            return [x / norm for x in v]
        passages = [unit(v) for v in vectors[query_count:]]
        return [{i: sum(a*b for a,b in zip(query,v)) for i,v in enumerate(passages)}
                for query in map(unit,vectors[:query_count])]
    except (ValueError, KeyError, TypeError, OverflowError, OSError, RuntimeError, IndexError, HTTPException):
        return []


def _semantic(embedder, texts):
    result = _semantic_queries(embedder, texts, 1)
    return result[0] if result else {}


_ZONE = timezone(timedelta(hours=8))
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _day(stamp):
    if stamp is None or stamp < 946684800:
        return ""
    try:
        return datetime.fromtimestamp(stamp, _ZONE).date().isoformat()
    except (ValueError, OSError, OverflowError):
        return ""


def _days(e):
    return _day(e.valid_from) if e.time_precision == "exact" else "", _day(e.recorded_from)


def _query_dates(query):
    fields = re.findall(r"(?<!\d)(?:(\d{4})[-/年])?(\d{1,2})[-/月](\d{1,2})(?:日|号)?(?!\d)", query)
    months = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
              r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
    for m,d,y in re.findall(r"\b("+months+r")\.?\s+(\d{1,2})\b(?:,?\s+(\d{4})\b)?",query,re.I):
        fields.append((y, _MONTHS.index(m[:3].lower())+1, d))
    dates = set()
    for year,month,day in fields:
        try:
            normalized = date(int(year or 2000), int(month), int(day)).isoformat()
        except ValueError:
            continue
        dates.add(normalized if year else normalized[5:])
    return dates


def _date_label(events, en):
    pairs = [_days(e) for e in events]
    def compact(days):
        days = sorted(set(filter(None,days)))
        if len(days) > 1:
            return days[0] + "…" + days[-1]
        return days[0] if days else ""
    recorded = compact(r for _,r in pairs)
    happened = compact(v for v,r in pairs if v and v != r)
    labels = []
    if happened:
        labels.append(("Event " if en else "事件 ") + happened)
    if recorded:
        labels.append(("Recorded " if en else "记录 ") + recorded)
    return " · ".join(labels) + " " if labels else ""


# Function characters recur in unrelated Chinese questions and are poor single-character evidence.
_ZH_COMMON = set("我你他她它的了吗呢啊呀吧什怎么哪里哪谁几是有在那这过说一还又都和与及个时前后上下里外去来想会给把让从对能可要也着到没不做吃喝用以们候么样多少同次当事记得之前天最被听看提")
def _chars(s):
    return {c for c in s if "\u3400" <= c <= "\u9fff" and c not in _ZH_COMMON}


# Remove the counting frame before comparing the subject of the question.
_COUNT_FRAME = re.compile(
    r"几[次场个天]|多少[次场个天]|前后|这件事|最后|时间|哪天|去过|参加过?|改过|"
    r"\b(?:attend(?:ed|ance)?|visit(?:ed|s)?|times?|days?|take|took|make|made|it|"
    r"happen(?:ed)?|total|number)\b", re.I)
_ATTEND = r"出席|参加|\b(?:attend(?:ed|ance)?|participat(?:e|ed))\b"
_COUNT_ACTIONS = {**_INTENTS, "travel_trip": _INTENTS["travel_trip"] + r"|去了|\b(?:visits|went to)\b|" + _ATTEND,
                  "media_event": _ATTEND}
_HIGH_TOPIC_COSINE = .78
_DURATION = re.compile(r"\bhow many (?:hours?|days?|weeks?|months?|years?)\b|多少(?:小时|天|周|个月|年)", re.I)
_REVISION_COUNT = re.compile(r"(?:改(?:过|了|期|约)?|调整|变更|推迟|提前).{0,5}(?:几|多少)[次回]|"
                             r"\bhow many.{0,25}(?:reschedul|postpon|chang)", re.I)
_CALENDAR = re.compile(r"周[一二三四五六日天]|星期[一二三四五六日天]|明天|后天|\d+[月日号点]|"
                       r"\b(?:mon|tues?|wed(?:nes)?|thurs?|fri|satur|sun)day\b|\btomorrow\b", re.I)


def _count_focus(query):
    # In a duration question, the subject of the infinitive identifies the object.
    subject = _DURATION.search(query) and re.search(r"\bfor (.+?) to \w+", query, re.I)
    focus = _COUNT_FRAME.sub(" ", subject[1] if subject else query)
    if _query_dates(focus):
        focus = re.sub(r"(?:(?:\d{4})[-/年])?\d{1,2}[-/月]\d{1,2}(?:日|号)?|"
                       r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?",
                       " ", focus, flags=re.I)
    return focus


def _count_match(query, focus, group, similarity, dated, rare):
    # Generic action verbs describe the question, but cannot identify its object.
    terms = _tokens(focus)
    chars = _chars(focus)
    actions = {domain: pattern for domain, pattern in _COUNT_ACTIONS.items() if re.search(pattern, query, re.I)}
    english = {t for t in terms if t.isascii()}
    for e in group.events:
        # Matching an object in another activity (e.g. a place in a review)
        # requires evidence of the requested action as well.
        explicit_action = any(re.search(pattern, e.predicate, re.I) or re.search(
            r"(?:我(?:曾经|曾|还|也)?|\bI (?:once |recently )?)(?:" + pattern + ")", e.quote, re.I)
            for pattern in actions.values())
        if actions and e.predicate_class not in actions and not explicit_action:
            continue
        if _named(focus, e) or dated and not (terms or chars):
            return True
        evidence = " ".join((e.quote, e.value_text, e.predicate))
        predicate = e.predicate.strip()
        if (predicate not in (e.predicate_class, e.slot_key) and len(predicate) >= 2
                and predicate.casefold() in focus.casefold() and _tokens(predicate) & terms):
            return True
        overlap = terms & _tokens(evidence)
        if english & overlap and (len(english & overlap) >= min(2, len(english)) or similarity >= .60):
            return True
        if any(not t.isascii() and len(_chars(t)) == 2 for t in overlap):
            return True
        if chars & rare and (len(chars & rare) >= 2 or len(chars) == 1 and chars <= _chars(e.value_text)):
            return True
        if not terms and not chars and explicit_action:
            return True
        if similarity >= _HIGH_TOPIC_COSINE:
            return True
    return False


@dataclass(frozen=True)
class OperatingPoint:
    rrf_k: int = 20
    cosine_floor: float = .55


OPERATING_POINT = OperatingPoint()

def _ranking(frame, query, groups, embedder, topic, slot, *, count_evidence=False, trace=None, multi=False):
    from persona_memory.store.ledger_index import span_id
    conn, role = frame.index_db, frame.role
    tokens = _tokens(query)
    dates = _query_dates(query)
    intents = {kind for kind,pattern in _INTENTS.items() if re.search(pattern,query,re.I)}
    by_span = defaultdict(list)
    structured, lexical, anchors, semantic = {}, {}, {}, {}
    adjustments = {}
    indexed = dict(conn.execute("SELECT span_id,text_hash FROM indexed_spans WHERE role=?", (role,)))
    for i, group in enumerate(groups):
        matched=False
        for span in group.spans:
            sid=span_id(span)
            if not span.parent and indexed.get(sid)==sha256(span.text.encode()).hexdigest():
                matched=True
                by_span[sid].append(i)
        if not matched:
            support=len(tokens & _tokens(group.passage()))
            if support:
                lexical[i]=support

    def event_matches():
        for i,group in enumerate(groups):
            named = any(_named(query,e) for e in group.events)
            dated = any(d and (d in dates or d[5:] in dates) for e in group.events for d in _days(e))
            kind = any(e.predicate_class in intents for e in group.events)
            routed = bool((topic or slot) and group.events)
            # Structured metadata is searchable even for historical projections and
            # governed owner-only proofs that cannot enter the shared derived store.
            metadata = _tokens(" ".join(e.value_text+" "+e.predicate for e in group.events))
            score = 4*named + 5*dated + 4*routed + len(tokens & metadata)
            if group.mode not in _LABELS:
                score += 2*kind
            if score:
                structured[i] = score
            adjustments[i]=.075*named + .075*dated
    tokens.update(re.findall(r"\b[a-z]*\d+[a-z0-9]*\b",query.casefold()))
    def lexical_matches():
        if tokens:
            expression = " OR ".join('"'+t+'"' for t in sorted(tokens))
            hits = conn.execute("""SELECT span_id,bm25(span_fts) FROM span_fts
                WHERE span_fts MATCH ? AND role=? ORDER BY bm25(span_fts),rowid""",(expression,role))
            found=set()
            for sid,score in hits:
                for i in by_span.get(sid,()):
                    found.add(i)
                    lexical[i]=max(-score,lexical.get(i,0))
                if len(found)>=24:
                    break

    def anchor_matches():
        keys=set(tokens)
        for g in groups:
            keys.update(e.entity_key for e in g.events if _named(query,e))
        if slot:
            keys.add(slot)
        for table,column in (("span_entities","entity_key"),("span_slots","slot_key")):
            for key in keys:
                for (sid,) in conn.execute(f"SELECT span_id FROM {table} WHERE role=? AND {column}=?",(role,key)):
                    for i in by_span.get(sid,()):
                        anchors[i]=2
        # An explicit reference to the preceding exchange also nominates a session window.
        if re.search(r"上一条|刚才那段|上一个回合|previous (?:turn|message)|last exchange",query,re.I):
            rows=conn.execute("""SELECT span_id FROM span_sessions WHERE role=? AND session_id=?
                    AND created_at<=? ORDER BY created_at DESC,turn_id DESC LIMIT 24""",
                    (role,frame.session,min(frame.v,frame.r)))
            for (sid,) in rows:
                for i in by_span.get(sid,()):
                    anchors.setdefault(i,1)
    plan=frame.vector_plan
    key=(plan.epoch,query,slot,topic,tuple(g.sources() for g in groups),tuple(by_span))
    if key not in plan.channels:
        event_matches()
        lexical_matches()
        anchor_matches()
        plan.channels[key]=(structured.copy(),lexical.copy(),anchors.copy(),adjustments.copy())
    else:
        structured,lexical,anchors,adjustments=(values.copy() for values in plan.channels[key])
    vectors,q=frame.index.vectors(frame,list(by_span),embedder,query,trace)
    if frame.online_query_only and groups and not by_span:
        trace["inventory_vector_incomplete"]=True
    if q is not None:
        for sid,v in vectors.items():
            cosine=sum(a*b for a,b in zip(q,v))
            if cosine >= OPERATING_POINT.cosine_floor:
                for i in by_span[sid]:
                    semantic[i]=max(cosine,semantic.get(i,-1))
    fused=defaultdict(float)
    for channel,scores,weight in (("structured",structured,1.2),("lexical",lexical,1.0),
                                   ("anchors",anchors,.8),("vector",semantic,1.0)):
        order=sorted(scores,key=lambda i:(-scores[i],i))[:24]
        trace["channels"][channel]=dict(count=len(order),ids=[list(groups[i].sources()) for i in order],
                                        span_ids=[[span_id(s) for s in groups[i].spans] for i in order])
        for rank,i in enumerate(order,1):
            fused[i]+=weight/(OPERATING_POINT.rrf_k+rank)
    # BM25 magnitude distinguishes rare identifiers from ubiquitous topic words
    # even when both occur somewhere in the same short channel list.
    from .span_recall import _field_hits, _FIELD_PROOFS
    from .recall_request import requested_fields
    fields=requested_fields(query)
    for i in fused:
        adjustments[i]+=.002*len(_field_hits(fields & _FIELD_PROOFS.keys(),groups[i].passage()))
    for i in lexical:
        adjustments[i]+=.065*(1-math.exp(-lexical[i]))
    order=sorted(fused,key=lambda i:(-fused[i]-adjustments[i],-lexical.get(i,0),i))
    trace["rrf_top"]=[dict(ids=list(groups[i].sources()),rrf=fused[i],score=fused[i]+adjustments[i]) for i in order[:24]]
    trace["ranking"]=[list(groups[i].sources()) for i in order]
    return order,trace["retrieval_status"]=="DEGRADED_LEXICAL"



def _span_pool(frame, groups, intent, include_external, lexical_query, *, adoption=False):
    from .span_recall import adoption_negative, sentence_spans, unreliable_personal
    events_by_turn = defaultdict(list)
    for group in groups:
        if group.mode not in ("conflict", "history", "change"):
            for e in group.events:
                events_by_turn[e.turn_id].append(e)
    attached = defaultdict(list)
    uncovered = []
    if getattr(frame,"focus_demands",()) and not hasattr(frame,"focus_sources"):
        frame.focus_sources=tuple(frame.authorized_spans())
    for span in frame.focus_sources if hasattr(frame,"focus_sources") else frame.authorized_spans():
        if span.parent:
            if not any(e.claim_kind == "accepted_proposal" for e in events_by_turn[span.turn_id]):
                uncovered.append(Group((), "raw", spans=(span,)))
            continue
        events = events_by_turn[span.turn_id]
        for sentence in (s for part in frame.literal_segments(span) for s in sentence_spans(part)):
            begin, end = sentence.start, sentence.start + len(sentence.text)
            overlapping = [e for e in events if e.char_start < end and begin < e.char_end]
            if overlapping:
                for e in overlapping:
                    attached[e.event_id].append(replace(sentence, proof=e.event_id))
            else:
                if intent == "personal" and unreliable_personal(sentence.text):
                    continue
                mode="negative" if adoption and adoption_negative(sentence.text) else "raw"
                uncovered.append(Group((), mode, spans=(sentence,)))
    if include_external:
        for span in frame.authorized_external_spans():
            if adoption or intent != "neutral" or lexical_query & _tokens(span.text):
                uncovered.extend(Group((), "external", spans=(s,)) for s in sentence_spans(span))
    merged = []
    for group in groups:
        if group.mode=="accepted" and group.spans:
            merged.append(group)
            continue
        support = tuple(s for e in group.events for s in attached[e.event_id])
        if not support and group.mode not in ("conflict","history","change","assistant"):
            support = tuple(frame.supported_spans(group.events))
        merged.append(replace(group, spans=support) if support else group)
    intervals={}
    unique=[]
    for g in merged:
        if g.mode=="fact" and len(g.spans)==1:
            s=g.spans[0]
            key=(s.turn_id,s.start,s.text,g.mode)
            if key in intervals:
                i=intervals[key]
                unique[i]=replace(unique[i],events=unique[i].events+g.events)
                continue
            intervals[key]=len(unique)
        unique.append(g)
    return [g for g in (*unique, *uncovered) if
            (g.mode == "external" if intent == "external" and not adoption else
             g.mode != "external" if intent == "personal" and not adoption else True)]


def _requested_evidence(frame, request, groups, ranked, rules, budget, en, count, revision_count, allow_external, calendar):
    from .span_recall import calendar_cue, count_cue, quote_cue
    text = request.text
    if request.kind == "quote":
        return True, quote_cue(frame,text,ranked,rules,budget,allow_external)
    if calendar:
        cue = calendar_cue(frame,text,groups,ranked,rules,budget)
        if cue is not None or not _DURATION.search(text):
            return True, cue
    if count and not revision_count:
        return True, count_cue(frame,text,groups,ranked,rules,budget,en)
    return False, None


def _render(group, en, count):
    events = group.events
    if not events:
        return "", ""
    if group.parts:
        rendered = [_render(part, en, count) for part in group.parts]
        return " / ".join(full for full,_ in rendered), " / ".join(short for _,short in rendered)
    values = list(dict.fromkeys(e.value_text for e in events))
    date_label = _date_label(events, en)
    if group.mode == "conflict":
        title = ("Conflicting records; please confirm: " if en else "记录有冲突，请确认：") + " / ".join(values)
    elif group.mode == "count":
        c = _count(events)
        n = str(c.min_count) if c.min_count == c.max_count else f"{c.min_count}–{c.max_count}"
        title = ("Documented count: " if en else "有去重依据的次数：") + n
        if not any(e.count_unit for e in events):
            title = "No verifiable count." if en else "记录缺少可核实的计数单位"
        if c.self_reported_claims:
            title += ("; self-reported: " if en else "；自报：") + c.self_reported_claims[-1].quote
    elif group.mode in ("history","change"):
        date_label = ""
        dated = [_date_label((e,),en) + e.value_text for e in events]
        title = ("Previously " if en else "先前" if group.mode == "change" else "曾经")
        if group.mode == "change":
            title += " → ".join(dated[:-1]) + ("; later " if en else "，后来") + dated[-1]
        else:
            title += " / ".join(dated)
    else:
        title = " / ".join(values)
    title = date_label + title
    scoped = events[-1].scope_key
    if scoped != "always":
        title = (scoped if en and scoped in SCOPE_LABELS else SCOPE_LABELS.get(scoped, "conditional" if en else "特定条件")) + " · " + title
    if group.mode in _LABELS:
        title = _LABELS[group.mode][int(en)] + " " + title
    snippets = list(dict.fromkeys(e.quote for e in events if e.quote and e.quote not in title))
    full = title + ((" — " + " / ".join(snippets)) if snippets else "")
    return full, title


def _exact_candidates(frame, ranked, target):
    from .extractor import clauses, _OWN_NAME, _REPORT, _HYPOTHESIS
    from .recall_request import _TITLE, _OBJECT_LINK, _THIRD_PARTY
    from .inventory_identity import _QUERY_GLUE
    from .relations import conflicts
    naming = re.compile(r"叫作?|名为|取名|命名|写作|名字|题为|[《「“]")
    semantic = getattr(frame, "semantic_votes", ())
    title = _TITLE.search(target)
    head = naming.split(target, 1)[0].rstrip("的")
    # A split relative predicate may be part of the naming relation.
    # Use the existing attribution grammar to identify it.
    if head and target[len(head):].startswith("的") and _OWN_NAME.match("我"+head[-1]+target[len(head)+1:]+"「"):
        head = head[:-1]
    parts = [_OBJECT_LINK.sub("", p) for p in _QUERY_GLUE.split(head)]
    obj = title[title.lastindex] if title else max(parts, key=len, default="")
    obj = obj.strip(" ，,。？?")
    anchors = _tokens(obj)
    qualified = []
    values = set()
    for position, group in enumerate(ranked):
        if not group.unit or group.unit.kind not in ("literal", "event", "qualified"):
            continue
        text = group.passage()
        if conflicts(target, text) or _REPORT.search(text) or _HYPOTHESIS.search(text) or _THIRD_PARTY.search(text):
            continue
        named = any(_named(target, e) for e in group.events)
        hits = anchors & group.unit.anchor_keys
        explicit = len(obj)>=2 and obj.casefold() in text.casefold() and (hits or title or named)
        if not explicit and not named:
            continue
        for _, _, clause in clauses(text):
            at = clause.casefold().find(obj.casefold()) if explicit else -1
            if explicit and at<0:
                continue
            tail = clause[at+len(obj):] if explicit else clause
            link = naming.search(tail)
            if link and link[0] in "《「“":
                continue
            if link:
                # Reject intervening material belonging to a second object.
                between = tail[:link.start()].strip(" 的")
                if between and between not in target:
                    continue
                value = tail[link.end():].strip(" ，,。！!")
                quoted = _TITLE.search(value)
                if quoted:
                    value = quoted[quoted.lastindex]
                if not value:
                    continue
                values.add(value)
            elif naming.search(target) or not (named or title or explicit and group.sources() in semantic):
                continue
            qualified.append((not link, position, -len(hits), group))
            break
    if len(values)>1:
        return []
    return [row[-1] for row in sorted(qualified, key=lambda row:row[:3])]


def assemble(frame, text, topic, slot, embedder, limit, budget, lang, allow_zoom, rules, assistant=None,
             *, allow_external=True, trace=None, request=None, strict_condition_filter=False, recall_plan=None):
    from .recall_request import _OBJECT_QUANTITY, inventory_state_quantity, parse_request, bound_request
    from .span_recall import _COMPARE, _COUNT, _DATE, _DELTA, _pack, _render_span, field_cue
    from .evidence_pack import pack
    if recall_plan is not None:
        if recall_plan.text != text:
            raise ValueError("recall plan input mismatch")
        if request is None or request.plan is not recall_plan:
            request = recall_plan.to_request()
    else:
        request = request or parse_request(text)
        recall_plan = request.plan
    query = request.focused_query
    en = lang == "en"
    empty = "No confirmed record available." if en else EMPTY
    empty_cue = StageCue("SURFACED_WITH_PROOF", empty if len(empty.encode())<=budget and check_compliance(empty,rules) else "")
    if budget <= 0 and not request.inventory:
        return StageCue("SURFACED_WITH_PROOF",evidence_status="INCOMPLETE_EVIDENCE")
    if limit <= 0:
        return empty_cue
    implicit_topics = {r["implicit_topic"] for r in rules if "implicit_topic" in r}
    historical = recall_plan.historical if recall_plan else bool(re.search(
        r"以前|曾经|先前|过去|之前|before|previous|used to|formerly|in the past", text, re.I))
    operations = recall_plan.operations if recall_plan else ()
    has_projected_operation = any(op.projection in ("DURATION","EXACT_TEXT","RECORD") for op in operations)
    count_form = (any(op.cardinality == "COUNT" for op in operations) if recall_plan
                  else bool(_COUNT.search(text)) and not _DURATION.search(text))
    revision_count = request.inventory == "revisions" or not recall_plan and count_form and bool(_REVISION_COUNT.search(text))
    intent = request.source_intent
    comparing = recall_plan.comparing if recall_plan else (
        intent == "compare" or bool(_COMPARE.search(text)) and request.inventory not in ("types","places"))
    calendar = recall_plan.calendar if recall_plan else bool(_DATE.search(text) or _DELTA.search(text))
    demands = getattr(frame,"focus_demands",())
    multi = bool(demands) or len(operations) > 1 or count_form or calendar or comparing or bool(re.search(r"分别|还有|以及|逐项|清单|和.{1,20}几点|\band\b",text,re.I))
    query_allowed = check_compliance(text, rules)
    if intent=="external" and not allow_external and not request.adoption:
        return empty_cue

    def allowed(group):
        return (check_compliance(group.material(), rules) and not any(e.predicate in implicit_topics for e in group.events)
                and (not slot or any(e.slot_key == slot for e in group.events))
                and (not topic or any(topic in (e.predicate,e.slot_key,e.entity_key,e.predicate_class)
                                      for e in group.events)))

    from .evidence_unit import RetrievalPolicy
    policy = getattr(frame, "retrieval_policy", RetrievalPolicy())
    route = getattr(frame, "retrieval_intent", None)
    single = route and route.answer == "SINGLE_QUANTITY"
    assistant_only = route and route.speaker == "ASSISTANT"
    scanned_inventory = not single and request.inventory and not calendar and not comparing and intent not in ("external","provenance")
    if scanned_inventory:
        from .inventory import inventory_snapshot
        if not inventory_state_quantity(request):
            return inventory_snapshot(frame,request,topic,slot,embedder,budget,en,rules,trace)
        # The count of source sentences cannot answer a quantity field.
        trace["inventory"] = dict(bounds=[0,0],inventory_state="Unresolved",scan_truncated=False)

    if route and not scanned_inventory and query_allowed and not (slot or topic):
        from .attribution import projected_cue
        attribution_cue = projected_cue(frame,assistant,request,route,rules,budget,allow_external,empty_cue)
        if attribution_cue is not None:
            return attribution_cue

    count = not single and count_form and not scanned_inventory and (request.inventory or "quantity" not in request.requested_fields)
    groups = [g for g in (*_groups(frame, historical), *auxiliary_groups(frame, query, assistant)) if allowed(g)]
    groups = [replace(g, mode="accepted", spans=(pair,)) if len(g.events) == 1 and
              (pair := frame.accepted_span(g.events[0])) else g for g in groups]
    if count and not revision_count:
        groups = [Group((e,),g.mode) for g in groups for e in g.events
                  if e.modality in ("occurred","plan","commitment") and g.mode not in ("conflict","assistant")]
    if assistant is None and query_allowed and ((not topic and not slot) or intent=="external" or request.adoption):
        groups = _span_pool(frame, groups, intent, allow_external and (intent != "personal" or request.adoption),
                            _tokens(query),adoption=request.adoption)
    elif query_allowed:
        groups=[replace(g,spans=tuple(frame.supported_spans(g.events))) if not g.spans and g.mode=="fact" else g
                for g in groups]
    if re.search(r"\bdid I (?:go|visit|attend|complete|finish)\b",query,re.I):
        groups=[g for g in groups if g.mode not in ("plan","commitment")]
    if intent=="external" and not request.adoption:
        groups=[g for g in groups if g.mode=="external"]
    may_embed = query_allowed and not frame.restricts_current_utterance(text, for_query=True)
    if assistant_only:
        groups = [g for g in groups if g.mode == "assistant"]
        if not re.search(r"提议|推荐|建议|答应|suggest|recommend|propos", query, re.I):
            groups = [replace(g,mode="assistant_statement") for g in groups
                      if all(e.modality not in ("plan","commitment") and e.quote for e in g.events)]
        if query_allowed and not (topic or slot):
            covered = {e.turn_id for g in groups for e in g.events}
            from .evidence_unit import literal_sentence
            groups.extend(Group((), "assistant_literal", spans=(s,))
                          for s in assistant.authorized_assistant_spans()
                          if s.turn_id not in covered and not s.text.endswith(("？","?"))
                          and literal_sentence(s.text) and check_compliance(s.text, rules))
    if (policy.adjacency and not demands and not scanned_inventory and query_allowed and not topic and not slot
            and not request.adoption and not assistant and intent not in ("external","compare")
            and not (calendar or count or request.kind == "quote")):
        from .adjacency import augment
        groups = augment(frame,groups,request,rules)
    if not scanned_inventory and (policy.complete_units or policy.coordinated_pack or policy.adjacency):
        from .evidence_unit import build_minimal_unit
        groups = [replace(g, unit=build_minimal_unit(frame,g,request,rules)) for g in groups]
    ranking = _ranking
    if policy.calibrated_fusion and not scanned_inventory:
        from .fusion import rank as ranking
    order, failed = ranking(frame, query, groups, embedder if may_embed and (not trace["query_embed_calls"] or frame.vector_plan.attempted) and not (scanned_inventory and not revision_count) else None, topic, slot,
                             count_evidence=count, trace=trace, multi=multi)
    # An explicit request for the last utterance has a structural time anchor,
    # even when the utterance itself shares no words with the question.
    if assistant_only and not order and groups and re.fullmatch(
            r"你(?:刚才|刚刚|当时|上次|之前)?(?:说|讲|做)(?:了|过|的)?(?:什么|啥)[？?。]*", query):
        order = [max(range(len(groups)),key=lambda i:max(
            [s.at for s in groups[i].spans]+[e.recorded_from for e in groups[i].events]))]
        trace["ranking"] = [list(groups[order[0]].sources())]
        trace["channels"]["recent_assistant"] = dict(count=1,ids=trace["ranking"])
    if policy.governed_cues and not policy.calibrated_fusion and not scanned_inventory:
        from .fusion import contextual_order
        order = contextual_order(frame,query,groups,order,trace)
    if revision_count:
        focus_terms = _tokens(_count_focus(text))
        def scheduled(i):
            return max(((bool(_CALENDAR.search(e.quote) or _query_dates(e.quote)
                             or _CALENDAR.search(e.value_text) or _query_dates(e.value_text)),
                         bool(focus_terms & _tokens(e.value_text)),
                         bool(_CALENDAR.search(e.value_text) or _query_dates(e.value_text)),
                         len(set(_CALENDAR.findall(e.quote)))) for e in groups[i].events), default=(0,0,0,0))
        order.sort(key=scheduled, reverse=True)
    if demands:
        from .relations import focus_coverage
        nominated=[i for i,g in enumerate(groups) if focus_coverage(frame,g,demands)]
        order=list(dict.fromkeys([*order,*nominated]))
        trace["channels"]["focus"]=dict(count=len(nominated),ids=[list(groups[i].sources()) for i in nominated[:24]])
        trace["ranking"]=[list(groups[i].sources()) for i in order]
    from .evidence_unit import materialize
    ranked = [materialize(groups[i]) for i in order]
    if policy.complete_units and not scanned_inventory:
        trace["minimal_units"] = [
            dict(ids=list(g.sources()), reasons=list(g.unit.reasons),
                 bytes=sum(len(p.text.encode()) for p in g.unit.required))
            for g in ranked if g.unit]

    def finalized(cue):
        if not failed:
            return cue
        if cue.proof_ids or cue.evidence_status=="INCOMPLETE_EVIDENCE":
            return replace(cue, retrieval_status="DEGRADED_LEXICAL")
        unavailable = ("No confirmed record available. Local embedding unavailable." if en else
                       EMPTY + "。本机向量检索暂不可用。")
        return StageCue("SURFACED_WITH_PROOF", unavailable if len(unavailable.encode())<=budget and
                        check_compliance(unavailable,rules) else cue.text, evidence_status="RETRIEVAL_UNAVAILABLE",
                        retrieval_status="DEGRADED_LEXICAL")

    if route and not scanned_inventory and not request.adoption:
        had_candidates = bool(ranked)
        from .grounding import assess_support, amount_matches
        def supported(g):
            speaker = ("assistant" if g.mode in ("assistant", "assistant_literal", "assistant_statement") else
                       "external" if g.mode == "external" else "user")
            signals = dict(text=g.passage(), target=route.speaker, speaker=speaker, nominated=True)
            return assess_support(request, g.unit, signals) in ("SUPPORTED", "PARTIAL")
        ranked = [g for g in ranked if supported(g) or
                  g.mode == "assistant" and not assistant_only and (recall_plan.assistant_evidence if recall_plan else assistant_requested(text))]
        if not multi and policy.calibrated_fusion and intent in ("personal","neutral"):
            from .grounding import discriminating_support
            from .relations import resolve
            ranked = resolve(ranked,request,groups)
            ranked = discriminating_support(ranked,request,getattr(frame,"semantic_votes",()))
        if len(operations) == 1 and operations[0].projection == "EXACT_TEXT" and not request.requested_fields:
            if request.kind != "quote":
                eligible = _exact_candidates(frame, ranked, operations[0].target)
                if not eligible:
                    return finalized(replace(empty_cue, evidence_status="INCOMPLETE_EVIDENCE"))
                return finalized(pack(frame, eligible, rules, budget, 1, en, False, False, trace, witness_only=True))
        if single:
            ranked = [g for g in ranked if amount_matches(request, g.passage())]
        if not ranked and (had_candidates or groups and not any(supported(g) for g in groups)):
            return empty_cue
        if assistant_only or single:
            if not ranked:
                return finalized(empty_cue)
            return finalized(pack(assistant if assistant_only else frame, ranked, rules, budget,
                                  limit, en, False, False, trace))

    with bound_request(request):
        specialized, cue = _requested_evidence(frame,request,groups,ranked,rules,budget,en,count,revision_count,allow_external,calendar)
    if specialized:
        from .inventory import InventoryJob
        if isinstance(cue,InventoryJob):
            return cue
        return finalized(cue or empty_cue)
    if scanned_inventory and not revision_count:
        if inventory_state_quantity(request):
            from .inventory import reliable_quantity
            states = [g for g in ranked if
                      (g.mode=="raw" and all(not s.parent and not frame.turns.get(s.turn_id) for s in g.spans)
                       or g.mode=="fact" and g.events and all(e.modality=="state" and e.polarity=="affirm"
                           and e.epistemic=="asserted" and e.stance=="literal" for e in g.events))
                      and reliable_quantity(g.passage())]
            _, cue = field_cue(frame,request,states,rules,budget,en)
        return finalized(cue or empty_cue)
    if request.adoption:
        def grounded(g):
            if g.events and any(_named(query,e) for e in g.events):
                return True
            terms=_tokens(query)-_tokens("我本人是否采用采纳用过那个方案做法推荐方法吗")
            return len(terms & _tokens(g.passage()))>=2
        relevant=[g for g in ranked if grounded(g)]
        personal=[g for g in relevant if g.mode in ("negative","accepted") or
                  any(re.search(r"(?:已|实际|确实)(?:采用|采纳|使用)",e.quote)
                      for e in g.events)]
        if personal:
            top=personal[0]
            line=(_render_span(top.spans[0]) if top.mode=="accepted" and top.spans else
                  "[本人明确未采纳] "+_render_span(top.spans[0]) if top.spans else _render(top,en,False)[0])
            return finalized(_pack([line],top.sources(),rules,budget) or empty_cue)
        external=next((g for g in relevant if g.mode=="external"),None)
        if external:
            line=_render_span(external.spans[0])
            notice="External recommendation only; no confirmed personal adoption." if en else "仅见外部推荐，无本人采纳的确认记录。"
            return finalized(_pack([notice,line],external.sources(),rules,budget,"EXTERNAL_REFERENCE_ONLY") or empty_cue)
        return finalized(empty_cue)
    if not ranked and en:
        return finalized(empty_cue)
    if policy.complete_units and not scanned_inventory and not multi:
        # A weak incidental match in a sibling sentence is optional context
        # when the same turn already has a direct typed witness.
        anchored = {s.turn_id for g in ranked if g.mode == "fact" and g.unit
                    and g.unit.anchor_keys for s in g.spans}
        ranked = [g for g in ranked if not (
            g.mode == "raw" and g.unit and g.unit.kind == "literal"
            and len(g.unit.anchor_keys) <= 1 and anchored.intersection(g.turns()))]
    if ranked and ranked[0].mode in ("qa_pair","anaphora_pair"):
        return finalized(pack(frame,ranked[:1],rules,budget,limit,en,False,False,trace))
    if not revision_count and not has_projected_operation and not _DURATION.search(query):
        covered, cue=field_cue(frame,request,ranked,rules,budget,en,limit=limit,trace=trace)
        if demands and covered:
            return finalized(cue or empty_cue)
        if covered and cue and (cue.proof_ids or cue.evidence_status=="INCOMPLETE_EVIDENCE"):
            return finalized(cue)
        if covered and (not ranked or inventory_state_quantity(request) or
                        {"price","quantity"}<=request.requested_fields and _OBJECT_QUANTITY.search(query)):
            return finalized(cue or empty_cue)
        if covered and cue and not cue.proof_ids:
            from .span_recall import _field_object_terms, _OTHER_FIELD_SUBJECT
            terms=_field_object_terms(request)
            related=[g for g in ranked if (terms & _tokens(g.passage()) or any(_named(query,e) for e in g.events))
                     and not _OTHER_FIELD_SUBJECT.search(g.passage())]
            if related:
                ranked=related
            elif request.requested_fields & {"passphrase","identifier"}:
                return finalized(cue)
        notice = cue.text if covered and cue else ""
        if notice and getattr(frame,"field_status",False):
            trace["missing_fields"]=True
    else:
        notice = ""
    if not ranked:
        return finalized(empty_cue)
    condition=re.search(r"\bduring\s+(?:a |the )?([\w-]+)",query,re.I)
    if condition and not any(_tokens(condition[1]) & _tokens(g.passage()) for g in ranked):
        if strict_condition_filter:
            return finalized(empty_cue)
        notice=("No confirmed record for the requested condition." if en else "所问条件尚无可确认记录。")

    personal = [g for g in ranked if g.mode != "external"]
    external = [g for g in ranked if g.mode == "external"]
    if intent == "compare" and personal and external:
        pair = [personal[0], external[0]]
        cue=pack(frame,pair,rules,budget,2,en,False,False,trace)
        if all(set(g.sources())<=set(cue.proof_ids) for g in pair):
            return finalized(cue)
        message="已找到两类来源，当前预算无法完整列出对照。"
        return finalized(StageCue("SURFACED_WITH_PROOF",message if len(message.encode())<=budget and
                         check_compliance(message,rules) else "",evidence_status="INCOMPLETE_EVIDENCE"))
    elif personal and intent in ("neutral","provenance"):
        ranked=personal
    elif external and intent=="provenance":
        group=external[0]
        notice="External attribution only; no confirmed personal statement." if en else "仅见外部说法，没有本人表述的确认记录。"
        return finalized(_pack([notice,_render_span(group.spans[0])],group.sources(),rules,budget,
                               "EXTERNAL_REFERENCE_ONLY") or empty_cue)
    elif external and intent in ("neutral","external"):
        ranked = external
    return finalized(pack(frame,ranked,rules,budget,limit,en,count,allow_zoom and query_allowed,trace,notice))
