"""Assemble verbatim, lifecycle and calendar evidence from ranked authorized groups."""
from dataclasses import dataclass, replace
from datetime import date
import re

from .evidence_pack import pack_complete as _pack
from .extractor import clause_tone, clauses
from .recall_request import _OBJECT_UNITS, adoption_negative, parse_request
from .queries import local_date, source_date
from .raw_context import SpanCandidate
from .stage_manager import StageCue, check_compliance
from .hybrid_recall import _day, _tokens, _DURATION

EXTERNAL = "[外部来源｜非个人事实]"
_EXTERNAL = re.compile(r"论坛|评测|网友|文章|网帖|帖子|帖里|报道|攻略|网文|网页|社报|报刊|作者|博主|外部|网站|"
                       r"\b(?:article|website|post|blog|review|forum)\b", re.I)
_COMPARE = re.compile(r"对比|比较|区别|怎么分|不同|差别|也.{0,12}(?:吗|么)|我与|我和|versus|compare", re.I)
_QUOTE = re.compile(r"原话|原句|原文|逐字|复述|单引|verbatim|exact (?:quote|words)", re.I)
_DATE = re.compile(r"哪天|哪一天|日期|几月几|对应哪|what date", re.I)
_DELTA = re.compile(r"相差|相隔|隔了|隔[多少几]|距今|过了多久|how many days", re.I)
_COUNT = re.compile(r"几[次处场个回]|多少[次处场个回]|总共|一共|清点|how many", re.I)
_TASK = re.compile(r"(?:催|提醒|督促)我.{1,24}|提醒一下|来着|哪[样种件次]|了什么|是什么|用啥|是啥|靠什么|用什么|"
                   r"最后.{0,16}[哪啥什]|谁的|什么了|怎么分|再对一遍|"
                   r"几点|何时|什么时候|哪儿|合同号|清单|能查到|能核对|"
                   r"(?:收进|放进|放在|收在|选用).{0,12}(?:哪|啥|过)|(?:多沉|多重|多少钱|售价|什么价位)", re.I)
_QUESTION = re.compile(r"[?？]|[吗么呢]$|哪|什么|怎么|几|多少|谁|是否|有没有|"
                       r"\b(?:what|why|when|where|who|which|how|did|have|do)\b", re.I)
_HISTORY = re.compile(r"记得|回忆|回顾|以前|当时|上回|上次|先前|原先|之前|说过|提过|record|remember|last time", re.I)
_EMOTION = re.compile(r"想哭|难过|心里.{0,5}(?:堵|难受|难过|沉)|崩溃|好累|撑不住|委屈|慌得|害怕|"
                      r"\b(?:sad|upset|anxious|overwhelmed|exhausted|scared)\b", re.I)
_GREETING = re.compile(r"^\s*(?:早上好|晚上好|早安|晚安|你好|嗨|哈喽|谢谢(?:你)?|在吗|hello|hi|hey|thanks)"
                       r"[\s。！？.!?]*$", re.I)
_ANCHOR = re.compile(r"从[“「『\"]?(.{1,18}?)[”」』\"]?开始")
_SENTENCES = re.compile(r"(?:[^。！？.!?；;\n]|(?<=\d)\.(?=\d))+[。！？.!?；;]*")
_RELATIVE = re.compile(r"明[日天]|昨[日天]|后天|前天|[上下本这]周[一二三四五六日天]")


def implicit_recall(text):
    return bool(_QUOTE.search(text) or _DATE.search(text) or _DELTA.search(text) or _COUNT.search(text)
                or _TASK.search(text) or _EXTERNAL.search(text) and _QUESTION.search(text))


def needs_recall(request, frame, intent=None):
    if intent:
        if intent.trigger == "QUIET":
            return False
        if intent.trigger == "VERIFY":
            from .hybrid_recall import _tokens
            if not request.exact_lookup:
                # A predicated past-event question can be a pure paraphrase.
                # Require an eligible personal source before semantic probing.
                if re.search(r".{2,}(?:了|过)(?:什么|啥|哪|谁)",request.core_clause) and frame.authorized_spans():
                    return True
                if intent.speaker == "ASSISTANT":
                    return True
                terms = _tokens(request.focused_query)
                return any(terms & _tokens(s.text) for s in frame.mixed_statements()) or any(
                    terms & _tokens(part.text) for s in frame.authorized_spans()
                           for part in frame.literal_segments(s)) or any(
                    terms & _tokens(e.quote or e.value_text) for e in frame.current())
    if request.kind=="companion":
        return False
    if not request.exact_lookup:
        return True
    # An underspecified “X 是什么” only becomes a memory question when the
    # authorized records actually mention X. A nonempty ledger is insufficient.
    key=request.exact_lookup.replace("的","").casefold()
    spans = (part for span in frame.authorized_spans() for part in frame.literal_segments(span)) if intent else frame.authorized_spans()
    return any(key in span.text.replace("的","").casefold() for span in spans) or any(
        key in (e.quote+" "+e.value_text).replace("的","").casefold() for e in frame.current())


def extended_request(text):
    return bool(_QUOTE.search(text) or re.search(r"逐项|全[部都]列|完整清点|list (?:all|every)", text, re.I))


def unreliable_personal(text):
    units = tuple(clauses(text))
    return bool(units) and all(clause_tone(text,a,b) in ("hypothetical","reported") for a,b,_ in units)


def source_intent(query):
    return parse_request(query).source_intent


def sentence_spans(span):
    if span.parent:
        yield span
        return
    for matched in _SENTENCES.finditer(span.text):
        start = matched.start() + len(matched[0]) - len(matched[0].lstrip())
        text = matched[0].strip()
        if text:
            yield replace(span, text=text, start=span.start + start)


def _render_span(span):
    if span.domain == "external_web":
        return EXTERNAL + span.text
    if span.parent:
        return "[助手前文提议]" + span.parent.text + "\n[用户采纳]" + span.text
    day = _day(span.at)
    return ("[用户原文 " + day + "]" if day else "[用户原文]") + span.text


# Positive witnesses are deliberately narrower than the words used to ask a question.
_NUMBER = r"(?:\d+(?:[.．]\d+)?|[零一二两三四五六七八九十百千万半]+)"
_NON_TIME = (r"(?!(?:现在|当时|时间|期间|[上下午中早晚凌清傍]午|早上|晚上|凌晨|傍晚|[以之][前后]|"
             r"[今昨明前后那这][天日年]|[上下本这]周|(?:上|下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]|"
             r"准备|考虑|想|研究|犹豫|思考|"+_NUMBER+r"[点时年月日号]|\d{1,2}[:：]\d))")
_SPATIAL_END = (r"(?:旁|边|里|内|侧|附近|门口|楼下|面前|[东西南北前后侧]门|[桥树楼]下|街|站|场|馆|店|院|园|"
                r"[东西南北左右前后上下](?:边|面|侧|方|头)|[窗桌台柜架角廊厅室房层区亭堂棚]|"
                r"(?<![时期瞬之夜])间|座位|工位|位置|[这那某一][处位]|[高低远近深各]处)")
_PLACE_PROOF = (
    r"(?:放|搁|存|收|住|安排|移|挪|搬|塞|挂|藏|寄|送|摆|留)(?:在|进|到)"+_NON_TIME+r"[\w·-]{2,24}|"
    r"(?:位于|设在)"+_NON_TIME+r"[\w·-]{2,24}|"
    r"(?:放|搁|存|收|住|移|挪|搬|塞|挂|藏|寄|送|摆|留)(?!在|进|到)"+_NON_TIME+
    r"[\w·-]{1,14}?(?:旁|边|里|内|侧|(?<![以之])(?:前|后)|[上下](?!午))|"
    r"(?<!现)在"+_NON_TIME+r"[\w·-]{0,18}?"+_SPATIAL_END+r"|\b(?:located|placed|held) (?:in|at)\b")
_FIELD_PROOFS = {
    "size": rf"{_NUMBER}\s*(?:毫米|厘米|公分|米(?!粒)|mm\b|cm\b|m\b|英寸|inches\b)",
    "weight": rf"{_NUMBER}\s*(?:斤|公斤|克|千克|吨|kg\b|g\b|lb\b)",
    "passphrase": r"暗号|口令|密语|验证码|密码|\b(?:passphrase|password)\b",
    "price": rf"[¥￥$]\s*{_NUMBER}|{_NUMBER}\s*(?:块钱|元|人民币|美元|英镑|欧元|yuan\b|usd\b)",
    "quantity": rf"{_NUMBER}\s*(?:{_OBJECT_UNITS}|%|％|次|处|毫升|升|成|点位|项)|百分之{_NUMBER}",
    "cause": r"(?:因为|由于|缘于|源于|起因是|原因是|是因为|所以|导致|所致|\bbecause\b|\bdue to\b).{2,}",
    "time": rf"{_NUMBER}\s*(?:点(?:钟|半)?|时)|[0-2]?\d[:：][0-5]\d|\b\d{{1,2}}\s*(?:a\.?m\.?|p\.?m\.?)\b",
    "identifier": r"(?:编号|识别符|序列号|型号|标识符|代码|标签|记号)\s*(?:是|为|叫|写着|刻着|[:：])?\s*"
                  r"(?:[「“『][^」”』]+[」”』]|[A-Z0-9]+(?:[-_][A-Z0-9]+)+|[A-Z]*\d+[A-Z0-9]*|[\u3400-\u9fff]{2,12})",
    "place": _PLACE_PROOF,
}
_NUMERICAL_OR_CAUSAL = frozenset(("size","price","quantity","cause","identifier","weight","passphrase"))
_OTHER_FIELD_SUBJECT = re.compile(r"(?:^|[，,。；])\s*(?:[他她]|(?:我(?:的)?)?(?:邻居|同事|朋友|别人|家人|客户|作者))")
_FIELD_CONTINUATION = re.compile(r"^(?:因为|由于|缘于|所以|由此|原因|起因|耗时|尺寸|厚度|重量|价格|金额|数量|编号|其|它|这项|该项)")
_MULTI_CLOCK = re.compile(r"([^，。！？；：: ]{2,12})(?:和|与|及|、)([^，。！？；：: ]{2,12})(?:各|分别)")
_COUNTED_ANIMALS = re.compile(rf"{_NUMBER}\s*(?:只|条|头|匹)\s*(?:宠物|[猫狗兔犬]|仓鼠|豚鼠|鹦鹉|乌龟|金鱼)")


def _field_hits(fields, evidence):
    return {key for key in fields if re.search(_FIELD_PROOFS[key],evidence,re.I)}


def _required_fields(request):
    fields=set(request.requested_fields) & _FIELD_PROOFS.keys()
    if fields & {"price","size","weight"}:
        # A bare “多少” in a price or measurement question is the unit of its
        # attribute, not a separate request for the number of objects.
        if not re.search(rf"数量|数目|(?:几|多少)(?:{_OBJECT_UNITS})",request.core_clause):
            fields.discard("quantity")
    clock_nodes=_MULTI_CLOCK.search(request.core_clause) if "time" in fields else None
    if not (fields & _NUMERICAL_OR_CAUSAL or len(fields)>1 or clock_nodes):
        return set(),None
    # Compound questions require the fields together.
    return fields, clock_nodes


_FIELD_LABELS={"weight":"重量","passphrase":"口令","size":"尺寸","price":"价格","quantity":"数量","cause":"原因",
            "time":"所问时点","identifier":"标识","place":"地点"}


def _field_notice(fields, en):
    names=", ".join(sorted(fields)) if en else "、".join(_FIELD_LABELS[key] for key in sorted(fields))
    return ("No confirmed record available. Missing: " if en else "目前没有可以确认的记录。未确认字段为") + names


def _field_object_terms(request):
    from .hybrid_recall import _tokens
    from .recall_request import FIELD_REQUESTS
    text = re.sub("|".join(FIELD_REQUESTS.values())," ",request.core_clause,flags=re.I)
    text = re.sub(r"我的|我|这(?:个|项|件)|那个|究竟|到底|有无|有没有|是不是|说清楚|查一下|"
                  r"给我|请问|是多少|用了|加了|修了|换了|记录|规格|数值|一共|总共|合计", " ", text)
    return _tokens(text)-_tokens("什么情况几件了多少为何怎么尺寸厚度时间时间点 毫米 厘米 公分 英寸 港元 人民币 毫升 百分比")


def field_cue(frame, request, ranked, rules, budget, en, *, limit=8, trace=None):
    """Union only explicitly bound subquestions. Single-focus proofs stay indivisible."""
    demands=getattr(frame,"focus_demands",())
    if demands and request.source_intent in ("neutral","personal"):
        from .evidence_pack import pack
        from .relations import focus_coverage
        eligible=[g for g in ranked if g.mode in ("raw","fact","plan","commitment")
                  and not any(s.parent or s.speaker!="user" or s.domain!="personal" for s in g.spans)
                  and focus_coverage(frame,g,demands)]
        if not eligible:
            return True,None
        return True,pack(frame,eligible,rules,budget,limit,en,False,False,
                         trace if trace is not None else {},demands=demands)
    from .inventory import reliable_quantity
    fields,clock_nodes=_required_fields(request)
    if not fields:
        return False,None
    from .hybrid_recall import _named, _render, _tokens
    anchors=_field_object_terms(request)
    counted=re.search(rf"(?:几|多少)(?:{_OBJECT_UNITS})([\u3400-\u9fff]+)",request.core_clause)
    noun=re.split(r"分别|一共|以及|因为|[呢吗呀啊吧]|来着",counted[1])[0] if counted else ""
    number_with_unit=rf"{_NUMBER}\s*(?:{_OBJECT_UNITS})"
    object_proof=(re.compile(rf"(?:{number_with_unit})\s*(?:的)?{re.escape(noun)}|"
                             rf"{re.escape(noun)}(?:一共|总共|共有|共|有|还剩|剩下|为|是|数量为|：|:|\s)*"
                             rf"{number_with_unit}(?![\u3400-\u9fff])") if noun else None)
    pets = "quantity" in fields and bool(re.search(r"(?:养|家|几只|多少只).{0,12}宠物",request.core_clause))
    pool={s.turn_id:s for s in frame.authorized_spans()}
    best_missing=fields
    partial=None
    over_budget=False
    for group in ranked:
        if group.mode=="external" and request.source_intent!="external":
            continue
        if (object_proof or pets) and request.source_intent!="external":
            if (not reliable_quantity(group.passage()) or
                any(e.modality not in ("state","occurred") or e.polarity!="affirm" or
                    e.epistemic!="asserted" or e.stance!="literal" for e in group.events)):
                continue
        if not (anchors & _tokens(group.material()) or pets and _COUNTED_ANIMALS.search(group.material())
                or any(_named(request.core_clause,e) for e in group.events)):
            continue
        if group.mode=="accepted" and group.spans:
            choices=(_render_span(group.spans[0]),)
        elif group.events:
            line=_render(group,en,False)[0]
            extra=dict.fromkeys(s.text for s in group.spans if s.text not in line)
            choices=(" ".join((line,*extra)),)
        else:
            choices=(_render_span(group.spans[0]),) if group.spans else ()
        if not choices:
            continue
        if len(group.turns())==1 and group.mode in ("fact","raw","plan","commitment","negative"):
            span=pool.get(group.turns()[0])
            if span and getattr(frame, "retrieval_policy", None) and frame.retrieval_policy.complete_units:
                span = next((part for part in frame.literal_segments(span) if all(
                    s.start >= part.start and part.text.startswith(s.text,s.start-part.start)
                    for s in group.spans) and group.spans), None)
            if span and not span.parent and not _OTHER_FIELD_SUBJECT.search(span.text):
                parts=tuple(sentence_spans(span))
                text_anchors=tuple(s.text for s in group.spans if s.turn_id==span.turn_id) + tuple(
                    e.quote for e in group.events if e.turn_id==span.turn_id and e.quote)
                clock_labels=clock_nodes.groups() if clock_nodes else ()
                anchored={i for i,part in enumerate(parts) if any(a in part.text for a in text_anchors)}
                related=[part for i,part in enumerate(parts) if _field_hits(fields,part.text)
                         and not unreliable_personal(part.text)
                         and (i in anchored or ((i-1 in anchored or i+1 in anchored) and
                              (_FIELD_CONTINUATION.match(part.text) or any(label in part.text for label in clock_labels))))]
                if related:
                    window=[part for i,part in enumerate(parts) if i in anchored or part in related]
                    choices+=("\n".join(_render_span(part) for part in window),)
        for candidate in choices:
            if not candidate:
                continue
            material=candidate
            hits=_field_hits(fields,material)
            if "place" in fields:
                from .relations import place_witness
                if place_witness(request.core_clause,material):
                    hits.add("place")
                else:
                    hits.discard("place")
            if object_proof and noun not in material:
                continue
            if "quantity" in hits and (object_proof or pets):
                if not any(reliable_quantity(part) and
                           ((object_proof and object_proof.search(part)) or (pets and _COUNTED_ANIMALS.search(part)))
                           for part in re.split(r"[；;。\n]",material)):
                    hits.discard("quantity")
            if pets and not _COUNTED_ANIMALS.search(material):
                hits.discard("quantity")
            if clock_nodes and "time" in hits:
                labels=clock_nodes.groups()
                from .relations import bound_fields
                demands=tuple((label,"time") for label in labels)
                if not set(demands)<=bound_fields(material,demands):
                    hits.remove("time")
            missing=fields-hits
            if not missing:
                status="EXTERNAL_REFERENCE_ONLY" if group.mode=="external" else "EVIDENCE_PRESENT"
                sources=group.sources() if candidate==choices[0] else (*group.sources(),*span.sources())
                if cue:=_pack([candidate],sources,rules,budget,status):
                    return True,cue
                over_budget |= len(candidate.encode())>budget
            elif partial is None or len(missing)<len(best_missing):
                sources=group.sources() if candidate==choices[0] else (*group.sources(),*span.sources())
                partial=_pack([candidate,_field_notice(missing,en)],sources,rules,budget,"INCOMPLETE_EVIDENCE")
                if partial:
                    best_missing=missing
    # The original Python API keeps its combined amount/price proof contract.
    if partial and getattr(frame,"field_status",False):
        return True,partial
    if over_budget:
        return True,StageCue("SURFACED_WITH_PROOF",evidence_status="INCOMPLETE_EVIDENCE")
    return True,_pack([_field_notice(best_missing,en)],(),rules,budget,"NO_CONFIRMED_RECORD")



def _observations(frame, groups):
    seen = set()
    for group in groups:
        for event in group.events:
            row = frame.rows.get(event.event_id)
            if row is None or event.subject != "self" or event.claim_kind != "user_assertion":
                continue
            text = next((s.text for s in group.spans if s.proof == event.event_id), event.quote)
            if not text:
                continue
            span = SpanCandidate(event.turn_id, event.session_id, text, row["created_at"], "user", "personal",
                                 start=event.char_start, proof=event.event_id)
            key = (span.turn_id, event.char_start, event.char_end)
            if key not in seen:
                seen.add(key)
                yield span, event
        if not group.events:
            for span in group.spans:
                key = (span.turn_id, span.start, span.start + len(span.text))
                if span.domain == "personal" and not span.parent and not span.proof and key not in seen:
                    seen.add(key)
                    yield span, None


def occurrences(frame, groups, ranked, query):
    from .inventory import snapshot
    if not ranked:
        return []
    job = snapshot(frame,parse_request(query),groups,0,False,())
    return job.evaluate({},view=True)


def count_cue(frame, query, groups, ranked, rules, budget, en):
    from .inventory import snapshot
    job = snapshot(frame,parse_request(query),groups,budget,en,rules)
    return job if getattr(frame,"defer_inventory",False) else job.evaluate({})


@dataclass(frozen=True)
class CalendarBasis:
    spoken_day: date
    target_day: date | None
    effective_day: date | None
    query_day: date

    def day(self, recorded=False):
        return self.spoken_day if recorded else self.target_day or self.effective_day


def _calendar_basis(frame, span, event):
    target = source_date(span.text, span.at)
    zone_unknown = target is None and re.search(r"当地时间|时区不明|时区不详|local time abroad",span.text,re.I)
    effective = (local_date(event.valid_from) if event and event.time_precision=="exact"
                 and event.valid_from>=946684800 and not zone_unknown else None)
    return CalendarBasis(local_date(span.at),target,effective,local_date(frame.v))


def completed_interval(completed,rules,budget):
    if len(completed) != 2:
        return None
    dates = [item.target_day for item in completed]
    record_dates = not all(dates)
    if record_dates:
        dates = [local_date(item.span.at) for item in completed]
    a, b = sorted(dates)
    qualifier = "完成记录日期，实际发生日期待确认。" if record_dates else ""
    return _pack([f"[日期核算：{a} 至 {b}，相差 {(b-a).days} 天]"+qualifier],
                 [i for e in completed for i in e.span.sources()], rules, budget)


def calendar_cue(frame, query, groups, ranked, rules, budget):
    recorded = bool(re.search(r"记录日|记下|哪天说|哪天提到|recorded", query, re.I))
    rows = []
    for span, event in _observations(frame, ranked):
        units = list(clauses(span.text))
        if len(units) > 1:
            for start,end,text in units:
                if clause_tone(span.text,start,end) not in ("hypothetical","reported"):
                    observed = event if event and span.start+start <= event.char_start < span.start+end else None
                    rows.append((replace(span,text=text,start=span.start+start),observed))
        else:
            rows.append((span,event))
    marker = _RELATIVE.search(query)
    if marker and _DATE.search(query):
        rows = [(s,e) for s,e in rows if marker[0] in s.text]
    if _DELTA.search(query):
        endpoints = re.search(r"(?:从)?([^，。？?]{2,28}?)(?:到|至|和|与)([^，。？?]{2,28}?)(?:相差|相隔|隔了|差几)", query)
        if endpoints:
            resolved = []
            for side in endpoints.groups():
                hits = [(len(_tokens(side) & _tokens(s.text)), s, e) for s,e in rows]
                hits.sort(key=lambda row: row[0], reverse=True)
                if not hits or hits[0][0] < 1 or len(hits)>1 and hits[1][0] == hits[0][0]:
                    return None
                resolved.append(hits[0][1:])
            rows = resolved
        elif re.search(r"距今|到今天|到现在|和今天|since", query, re.I):
            if not rows:
                return None
            s, event = rows[0]
            basis = _calendar_basis(frame,s,event)
            start, end = basis.day(recorded), basis.query_day
            if start:
                return _pack([f"[日期核算：{start} 至 {end}，相差 {(end-start).days} 天]", s.text],
                             s.sources(), rules, budget)
            return None
        else:
            if _DURATION.search(query) and len(ranked)<2:
                return None
            if getattr(frame,"defer_inventory",False) and ranked:
                from .inventory import snapshot
                job = snapshot(frame,parse_request(query),groups,budget,False,rules)
                return replace(job,calendar=True)
            return completed_interval(occurrences(frame,groups,ranked,query),rules,budget)
        if len(rows) == 2 and (rows[0][0].turn_id, rows[0][0].start) != (rows[1][0].turn_id, rows[1][0].start):
            a,b = [_calendar_basis(frame,s,e).day(recorded) for s,e in rows]
            if a and b:
                return _pack([f"[日期核算：{a} 至 {b}，相差 {abs((b-a).days)} 天]"],
                             [i for s,_ in rows for i in s.sources()], rules, budget)
        return None
    if _DATE.search(query):
        for span, event in rows:
            basis = _calendar_basis(frame,span,event)
            target = basis.day(recorded)
            if target:
                label = f"[日期核算：记录于 {basis.spoken_day}，目标日期 {target}"
                if basis.effective_day and target != basis.effective_day:
                    label += f"，有效日期 {basis.effective_day}"
                return _pack([label + "]", span.text], span.sources(), rules, budget)
    return None


def quote_cue(frame, query, ranked, rules, budget, allow_external):
    anchor = _ANCHOR.search(query)
    personal = {span.turn_id: span for span in frame.authorized_spans()}
    external = allow_external and source_intent(query) in ("external","neutral","compare","provenance")
    pool = {**personal, **({span.turn_id: span for span in frame.authorized_external_spans()} if external else {})}
    candidates = [pool[turn] for group in ranked for turn in group.turns() if turn in pool]
    supports = [s for group in ranked if group.mode not in ("conflict","change","history")
                for s in frame.supported_spans(group.events)]
    candidates.extend(supports)
    if anchor:
        candidates = [s for s in candidates if anchor[1] in s.text]
    if not candidates:
        return None
    span = candidates[0]
    if anchor and not span.parent:
        start = span.text.index(anchor[1])
        selected = next((line for line in sentence_spans(span) if line.start <= span.start + start <
                         line.start + len(line.text)), span)
        span = replace(selected, text=selected.text[span.start + start - selected.start:])
    return _pack([_render_span(span)], span.sources(), rules, budget) or _pack(
        ["记录存在，当前预算无法完整引用。"], (), rules, budget, "INCOMPLETE_EVIDENCE") or StageCue(
            "SURFACED_WITH_PROOF",evidence_status="INCOMPLETE_EVIDENCE")
