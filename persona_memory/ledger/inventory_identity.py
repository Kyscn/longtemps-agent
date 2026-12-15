"""Snapshot-local identity, scope and coverage. Nothing here broadens a disclosure grant."""
from collections import defaultdict
from dataclasses import dataclass, replace
import json
import re

from . import inventory_grammar as grammar
from .inventory_core import event_date
from .governance import rule
from ..store.api import Store


@dataclass(frozen=True)
class ConsolidationCoverageProof:
    epoch: int
    closed: bool
    states: dict
    required: bool

    @classmethod
    def snapshot(cls,frame,required):
        from ..app.extract_retry import fingerprint
        from ..store.source_governance import version
        db,role=frame.db,frame.role
        permission=version(db,role)
        states={}
        revisions={}
        for value,source_hash,epoch in db.execute("""
            SELECT v.value,s.content_hash,v.epoch FROM heads h JOIN versions v USING(role,collection,key,revision)
            JOIN v2_raw_spans s ON s.role=h.role AND s.turn_id=json_extract(v.value,'$.turn_id')
            WHERE h.role=? AND h.collection='batches' AND h.retired=0
              AND json_extract(v.value,'$.kind')='annotation_coverage'""",(role,)):
            row=json.loads(value)
            turn=row["turn_id"]
            events={e["event_id"]:[e["char_start"],e["char_end"]] for e in frame.turns.get(turn,())}
            ids=row.get("event_ids",[])
            valid=(row.get("permission_version")==permission and row.get("source_hash")==source_hash
                   and row.get("extract_fingerprint")==fingerprint() and not row.get("conflict")
                   and not set(ids)-events.keys() and (row.get("state")!="COMPLETE" or
                       ids and not row.get("unresolved_intervals") and
                       [events[e] for e in ids]==row.get("covered_intervals")))
            states[turn]=row.get("state") if valid else "STALE"
            revisions[turn]=epoch
        # A retry marker can predate the coverage writer or arrive on its own.
        # Only a later validator run for that particular source can supersede it.
        for turn,epoch,status in db.execute("""
            SELECT json_extract(ev.value,'$.turn_id'),v.epoch,json_extract(v.value,'$.status')
            FROM heads h JOIN versions v USING(role,collection,key,revision)
            JOIN json_each(v.value,'$.source_refs') ref
            JOIN heads e ON e.role=h.role AND e.collection='evidence' AND e.key=ref.value
            JOIN versions ev ON ev.role=e.role AND ev.collection=e.collection AND ev.key=e.key AND ev.revision=e.revision
            WHERE h.role=? AND h.collection='batches' AND h.retired=0
              AND json_extract(v.value,'$.kind')='extract_failure' ORDER BY v.epoch""",(role,)):
            if epoch>revisions.get(turn,-1):
                states[turn]="QUARANTINED" if status=="quarantined" else "REJECTED"
        closed=not (frame.source_restricted_turns or frame.hidden or frame.contested or
                    any(d["action_type"] in ("DISABLE","TOMBSTONE_DELETE") or
                        d["action_type"]=="SILENT_SCOPE" and rule(d["scope_rule"]).get("op") not in
                        ("paragraph_boundary","audience_unseal") for d in frame.governance))
        return cls(Store._epoch(db,role),closed,states,required)

    def complete(self, relevant):
        allowed={"COMPLETE","NO_EVENT"}
        if not self.required:
            allowed.update(("PENDING","UNPROCESSED"))
        return all(self.states.get(t,"UNPROCESSED") in allowed for t in relevant)


@dataclass(frozen=True)
class Literal:
    span: object
    events: tuple

    @property
    def line(self):
        return self.span.text


def authorized(frame,rules):
    from .stage_manager import check_compliance
    from .span_recall import sentence_spans
    active={e.event_id for e in frame.current() if e.modality=="occurred"
            and e.claim_kind=="user_assertion" and e.polarity=="affirm" and e.subject=="self"}
    for source in frame.authorized_spans():
        if source.parent or source.domain!="personal":
            continue
        for segment in frame.literal_segments(source):
            for span in sentence_spans(segment):
                if grammar.inside_quote(segment.text,span.start-segment.start):
                    continue
                if not check_compliance(span.text,rules):
                    continue
                events=tuple(e for e in frame.turns.get(span.turn_id,()) if e["event_id"] in active and
                             span.start<=e["char_start"]<e["char_end"]<=span.start+len(span.text))
                yield Literal(span,events)


class Places:
    def __init__(self,spec):
        self.spec=spec
        self.relevant=set()
        self.uncertain=set()
        self.unknown_time=False
        self.ambiguous=False
        self.conflict=False
        self.sources=defaultdict(list)
        self.names={}
        self.aliases=[]

    def root(self,name):
        while name in self.names:
            name=self.names[name]
        return name

    def join(self,a,b):
        a,b=self.root(a),self.root(b)
        if a!=b:
            self.names[b]=a

    def classify(self,rows):
        spec=self.spec
        scopes=set()
        first_scope={}
        seen=[]
        namespaces=defaultdict(set)
        edges=[]
        references=defaultdict(list)
        denied=[]
        for i,row in enumerate(rows):
            text=row.line
            turn=row.span.turn_id
            for name in grammar.activity_references(text,spec.action):
                references[name].append(i)
            if re.search("不是|并非|不叫|不同于",text):
                denied.append(text)
            if edge:=grammar.identity(text):
                edges.append((i,*edge))
                continue
            if spec.action in text:
                self.relevant.add(turn)
                for area in grammar.scope_hints(text,spec.action):
                    scopes.add(area)
                    first_scope.setdefault(area,i)
                if grammar.damaged(text):
                    self.uncertain.add(turn)
                if re.search(r"另有|还有一处|另一次|有一回|另一个地方",text):
                    self.uncertain.add(turn)
            if grammar.unsafe(grammar.independent_prefix(text)):
                if re.search("取消|作废|更正",text) and spec.action in text and "我" in text:
                    self.conflict=True
                continue
            observed=list(grammar.occurrences(text,spec.action))
            if not observed and spec.action in text and re.search(r"我.+(?:做完|做了|做过|去过|完成了)",text):
                self.uncertain.add(turn)
            for f in observed:
                # Ellipsis requires a matching earlier assertion in this snapshot.
                if not seen and not re.search("我|本人",text[:f.end]):
                    self.uncertain.add(turn)
                    continue
                # An event is authoritative only for its own clause. A partial
                # intersection cannot remove a separately licensed observation.
                a,b=f.start+row.span.start,f.end+row.span.start
                events=[e for e in row.events if e["char_start"]<=a and e["char_end"]>=b]
                action,place=f.action,f.place
                if events:
                    matching=[e for e in events if e["predicate"]==action and e["entity_key"]==place]
                    if matching:
                        action,place=matching[0]["predicate"],matching[0]["entity_key"]
                    elif any(e["event_id"].startswith(turn+".ann.") for e in events):
                        self.conflict=True
                        continue
                if action!=spec.action:
                    continue
                self.relevant.add(turn)
                if f.scope:
                    scopes.add(f.scope)
                    first_scope.setdefault(f.scope,i)
                    namespaces[place].add(f.scope)
                seen.append((i,f.scope,place))
        for i,scope,place in seen:
            turn=rows[i].span.turn_id
            if spec.scope:
                if scope and scope!=spec.scope:
                    continue
                if not scope and (scopes!={spec.scope} or first_scope[spec.scope]>i):
                    self.ambiguous=True
                    self.uncertain.add(turn)
                    continue
            if spec.window:
                day=event_date(rows[i].line,rows[i].span.at)
                if not day:
                    self.unknown_time=True
                    continue
                if not spec.window[0]<=day<=spec.window[1]:
                    continue
            if not any(term and (place in term or term in place) for term in spec.exclude):
                self.sources[place].append(i)
        stations=list(self.sources)
        for i,kind,a,b in edges:
            if kind=="ordinal":
                if not 1<=a<=len(stations):
                    self.ambiguous=True
                    continue
                a=stations[a-1]
                if b in stations and self.root(a)!=self.root(b):
                    self.conflict=True
                    continue
            if any(a in line and b in line for line in denied):
                self.conflict=True
                continue
            if len(namespaces[self.root(a)]|namespaces[self.root(b)])>1:
                self.ambiguous=True
                continue
            namespaces[self.root(a)].update(namespaces[self.root(b)])
            self.join(a,b)
            self.aliases.append((a,b,i))
        groups=defaultdict(list)
        for place in stations:
            groups[self.root(place)].append(place)
        members=defaultdict(list)
        for root,places in groups.items():
            # Prefer a directly witnessed name. Keep equivalence witnesses
            # for the proof, separate from the public member quotation.
            canonical=places[0]
            for j in references[canonical]:
                self.relevant.add(rows[j].span.turn_id)
            for i in self.sources[canonical]:
                members[i].append(canonical)
            for a,b,j in self.aliases:
                if self.root(a)==root:
                    self.relevant.add(rows[j].span.turn_id)
        return dict(members)


def authorized_inventory(frame,rules,rows=None):
    """One raw pass. Negative events may be hidden from the positive raw view."""
    from .raw_context import SpanCandidate
    from .stage_manager import check_compliance
    implicit={r["implicit_topic"] for r in rules if "implicit_topic" in r}
    seen=set()
    for row in authorized(frame,rules) if rows is None else rows:
        if any(e["predicate"] in implicit for e in frame.turns.get(row.span.turn_id,())):
            continue
        seen.add((row.span.turn_id,row.line.strip(" 。！!")))
        yield row
    for event in (*frame.inventory_cancellations(),*frame.negative_evidence(),
                  *frame.planned_evidence("plan"),*frame.planned_evidence("commitment")):
        if (frame.rows[event.event_id]["speaker"]!="user" or event.subject!="self" or event.claim_kind!="user_assertion" or event.epistemic!="asserted"
                or event.stance!="literal" or event.predicate in implicit
                or not check_compliance(event.quote,rules)
                or (event.turn_id,event.quote.strip(" 。！!")) in seen):
            continue
        if event.polarity!="affirm" and not (grammar._MISSED.search(event.quote) or grammar._CANCEL.search(event.quote)):
            continue
        if event.modality in ("plan","commitment") and not grammar._PLAN.search(event.quote):
            continue
        seen.add((event.turn_id,event.quote.strip(" 。！!")))
        span=SpanCandidate(event.turn_id,event.session_id,event.quote,frame.rows[event.event_id]["created_at"],
                           "user","personal",start=event.char_start,proof=event.event_id)
        yield Literal(span,())


class SharedEvidence:
    """All projections observe the same immutable source cut, outside SQLite."""
    def __init__(self,rows,tasks):
        from .queries import local_date
        self.rows=rows
        self.facts=[]
        self.aliases=Places(None)
        self.assignments=defaultdict(list)
        self.uncertain=set()
        self.turns={}
        actions=sorted({t.action for t in tasks if t.action},key=lambda s:(-len(s),s))
        subjects=sorted({t.subject for t in tasks if t.subject},key=lambda s:(-len(s),s))
        stages=[t for t in tasks if t.projection=="STAGE_MAP"]
        self.alias_proofs=defaultdict(list)
        for row in rows:
            span=row.span
            self.turns.update(dict.fromkeys(span.sources(),span.turn_id))
            edge=grammar.identity(row.line)
            if edge and edge[0]=="alias" and grammar.factual(row.line):
                self.aliases.join(edge[1],edge[2])
                self.aliases.aliases.append((*edge[1:],span.sources()))
                continue
            if grammar.damaged(row.line):
                self.uncertain.add(span.turn_id)
            for fact in grammar.event_facts(row,actions,subjects):
                # A validated annotation in this same interval cannot be used
                # to attest a contradictory literal action/place pair.
                annotations=[e for e in row.events if e["event_id"].startswith(span.turn_id+".ann.")]
                # A generic visit annotation may cover the unsplit destination
                # and verb. Refine only an exact concatenation in the same quote.
                if fact.place and annotations and not any(
                        e["entity_key"]==fact.place and (not fact.action or e["predicate"]==fact.action)
                        or e["predicate"]=="去" and fact.action and
                        e["entity_key"]==fact.place+fact.action and e["entity_key"] in e["quote"]
                        for e in annotations):
                    self.uncertain.add(span.turn_id)
                    continue
                self.facts.append(replace(fact,interval=(span.turn_id,span.start),spoken_day=local_date(span.at)))
            for task in stages:
                day=local_date(span.at) if task.spoken else event_date(row.line,span.at) or local_date(span.at)
                if task.window and not task.window[0]<=day<=task.window[1]:
                    continue
                for key,value in grammar.stage_pairs(row,task):
                    self.assignments[task].append((key,value,span.sources()))
        for name,_,proof in self.aliases.aliases:
            self.alias_proofs[self.aliases.root(name)].extend(proof)


# A result complement is stronger than tense alone. Neither a place name
# nor an activity vocabulary is assumed here.
_SPATIAL = re.compile(
    r"去了|去过|(?:^|[，,我才又就真也])到[了过]|抵达|到访|走访|[赶跑走转绕逛回进出爬驶飞搬跨]到|"
    r"(?:去|往|从|沿着|顺着|途经|经过|路过|进了|出了)[\w·-]{1,24}(?:了|过|完|好|妥|一趟|一圈|一回|回来|出来|进去)|"
    r"(?:进|出|逛|跑|走|赶|绕|回|转)(?:过|了|完|遍|进|出|到)|一趟|一圈")
_RESULT = re.compile(r"完成|发生|办成|参加了|出席了|结束|成功|办妥|搞定|收工|完毕|"
                     r"[\w]完(?!全|整|美|善|成)[\w]{1,8}(?=[，。！,!]|$)|"
                     r"[\w](?:完|好|妥|成|掉|齐|定|清|出|上|下|到|住)(?:了|啦|过|的|时|以后|之后|[，。！,!\s]|$)")
_FUTURE = re.compile(r"下(?:一|个|一个)?(?:周|月|星期|礼拜)|明[天日年晚早]|后天|未来|将要|将会|即将|准备|打算|准备好|"
                     r"安排|计划|预约|预定|想去|要去|会去|约好|改期|改到|推迟|延期")
_UNCERTAIN = re.compile(r"万一|虚拟|编造|假想|想象|故事里|小说中|设想|是不是|有没有|哪里|哪些|什么|为何|怎么|"
                        r"[吗么呢吧][。！! ]*$|(?:他|她|他们|她们|别人|有人)|[\w]{1,8}(?:说|告诉我|转述)[，,:：]")
_QUERY_GLUE = re.compile(
    r"按(?:先后|时间|顺序|日期)(?:顺序)?|从早到晚|依次|先后|分别|逐一|逐项|具体|总共|一共|截至|截止|"
    r"为止|以来|截止|实地|亲自|实际|确实|到底|本人|自己|之前|以前|曾经|最近|目前|现在|到访|走访|前往|"
    r"做完|做成|办成|办完|发生|完成|取消|作废|成行|参加|进行|不同|盘点|清点|一下|"
    r"哪一些|哪些|哪几|哪一(?=[趟次场回件项])|哪次|多少|几个|站点|地方|地点|场所|位置|事件|事情|活动|事项|记录|清单|"
    r"帮忙|麻烦|请|帮|列出|列举|记得|来着|(?:说|讲|提|聊|写)过|临时|最后|最终|"
    r"[我都还又共是的了过在去到有按算几处场次项趟回站种个件列呢吗呀啊]")
_NOT_REAL = re.compile(r"若是|倘|假使|假装|梦|虚构|小说|故事里|要是|据称|传说|转告|假定|万一|如果|"
                       r"要不|本想|但愿|要等|(?:^|我|[，,])(?:想|要|会|得|将要|希望)(?!到)|"
                       r"尚未|未曾|还差|一半|没完|并未|未能|没能|差点|快要|待办|即将|将要|将会|"
                       r"想要|打算|准备|预备|预计|有望|希望|拟于|计划要|(?:我|才|还|就)(?:要|会|得)(?!到)")
_FAILED = re.compile(r"(?:没(?:有|能)?|未能?)(?:做成|办成|完成|做完|办完|成(?=了|[，。！,!]|$))")
_FELL_THROUGH = re.compile(r"(?:黄掉?|落空|泡汤)了(?=[，。！,!]|$)")


@dataclass(frozen=True)
class WitnessScope:
    projection: str
    window: tuple | None
    spoken: bool
    negative: bool
    missed: bool
    positive: bool
    entities: tuple
    roles: tuple
    stages: tuple
    primary: bool
    completed_items: bool
    unit: str
    visit: bool
    completion: bool
    open_enum: bool


def _witness_scopes(request,today):
    from .inventory_core import _window, _EXCLUDE
    from .recall_request import _TIME, _TITLE
    opposed=any(set(op.lifecycle) & {"CANCELLED","EXPLICIT_NON_OCCURRENCE"}
                for op in request.plan.operations)
    for op in request.plan.operations:
        negative = bool(set(op.lifecycle) & {"CANCELLED","EXPLICIT_NON_OCCURRENCE"})
        if not op.dimension and not negative:
            continue
        surface = " ".join(request.text[a:b] for a,b in op.source_spans)
        window = _window(surface,today) or _window(" ".join(op.time_window),today)
        entities = [m[m.lastindex] for m in _TITLE.finditer(surface)]
        body = _TIME.sub(" ",_TITLE.sub(" ",_EXCLUDE.sub(" ",surface))).strip(" ？?。！!")
        # Purpose after a requested object is not a historical predicate.
        completion=bool(re.search(r"做完|完成|做好|做成|办成|办完|办妥",body))
        completed_items=op.projection=="ITEM" and completion
        # A frequency question about visits projects EVENT, not PLACE.
        visit=op.projection=="PLACE" or bool(re.search(r"去[过了]|(?:^|我|曾|又|共)到[过了]|到访|走访|前往|抵达",body))
        if completed_items:
            body=re.sub(r"(东西|物品|物件|项目|成品)(?:可以|能够|准备|打算|用来|要)[\w]{2,10}$",r"\1",body)
        unit=re.search(r"(?:哪一|哪几|几|多少)([场趟])",body)
        entities.extend(re.findall(r"[A-Za-z]+[-_]?\d+[A-Za-z0-9_-]*",body))
        # A transitive action and its requested patient are distinct roles.
        # A mention of the patient in a different activity cannot satisfy both.
        if patient := re.search(r"([\w]{1,12})[过了]哪(?:些|几[件个组本份张套]?)([\w·-]{2,20})$",body):
            noun = patient[2].rstrip("呢呀啊吗")
            if (op.projection=="ITEM" and noun not in ("东西","物品","项目","事情","任务","活动","事项")
                    and not re.search(r"做完|完成|办成",patient[1])):
                entities.append(noun)
        if region := re.search(r"(?:我|本人)?(?<!现)在([\w·-]{2,16}?)(?:范围内|境内)?(?:都|实际|曾经)?(?=做|参加|完成|进行|[去到][过了])",body):
            entities.append(region[1])
        for key in entities:
            body = body.replace(key," ")
        if completed_items:
            body=re.sub(r"(?:已经|已)?(?:做好|做完|完成|做成)"," ",body)
        stages = grammar.stage_keys(body) if op.projection=="STAGE_MAP" else ()
        if op.projection=="STAGE_MAP":
            body = re.split(r"各|每|分别|按阶段",body)[0] if not stages else ""
        if negative:
            body=re.sub(r"(?:黄掉?|落空|泡汤|告吹)(?=了?(?:几|多少))|(?:没|未)(?:有|能)?(?:办成|做成|成行?)|要(?=去|办|做)"," ",body)
        body = re.sub(r"未(?:能)?成行|没(?:有|能)?去成|没(?:有|能)?完成|未完成|原计划|原定|原本|本来|办妥|[做干]了?什么"," ",body)
        body = re.sub(r"按(?:时间|先后)(?:顺序)?|有哪(?:些|几)|(?:几|多少)(?:[个件处次项趟回场种组批本张份套类站座])|"
                      r"问问|一遍|顺序|先后|按时|都有哪些|列出来|列一下|[哪几]些"," ",body)
        roles = tuple(a for a in re.findall(r"[\w·-]+",_QUERY_GLUE.sub(" ",body).casefold())
                      if a not in ("哪","把","将","事","东西","任务","物品","物件","成品","项目","手里","手头","做","干","完","没","未","办","成"))
        # A bare frequency slot supplies no activity. Opposed tallies,
        # result predicates and explicit trip/event units do supply one.
        open_enum=(not roles and not entities and op.projection in ("PLACE","EVENT","ITEM","STAGE_MAP")
                   and (op.operation!="COUNT" or visit or completion or opposed or bool(unit)))
        yield WitnessScope(op.projection,window,grammar.spoken_axis(surface),negative,
                           "EXPLICIT_NON_OCCURRENCE" in op.lifecycle,
                           not negative or op.dimension=="outcomes",tuple(entities),roles,stages,
                           op is request.plan.collection,completed_items,unit[1] if unit else "",
                           visit,completion,open_enum)


@dataclass(frozen=True)
class WitnessCandidate:
    row: Literal
    strong: bool
    lexical: bool
    structured: bool
    cancelled: bool
    partial: bool
    semantic: bool

    @property
    def span(self):
        return self.row.span

    @property
    def line(self):
        return self.row.line


def _own_assertion(line):
    """Reject an unbound actor before a finite predicate, including unseen names."""
    if re.search(r"未(?:曾|能|及|去|完成|[\w]{1,4}[过了])|不曾|没(?:有)?[\w]{0,5}[过了]",line):
        return False
    # Keep 把/将: these introduce a patient, not an unbound actor.
    body=grammar._PREFIX.sub("",line)
    if re.search(r"(?:^|[，,])(?:我的?)?(?:朋友|邻居|同事|家人|队友|别人|有人|父亲|母亲|爸|妈|哥|姐|弟|妹|[他她])|"
                 r"听说|据说|转述|转告|告诉我|^小[\w]的?[这那][场趟次批回]|"
                 r"[\w]{1,12}(?:说|称|告诉我|表示|转述)[，,：:]?(?:我|自己|他|她)",body):
        return False
    if re.match(grammar._STAGE_DEFAULT+r"(?:我|本人)",body):
        return True
    if re.match(r"^(?:我(?!的)|本人)",body) or re.search(
            r"(?:^|[，,]|[天日夜早晚午时]|(?:最后|第)[一二三四五六七八九十\d]+件)我(?!的)",line):
        return True
    # A diary fragment may omit its subject, but a bare pre-verbal
    # noun is not evidence that the speaker performed the action.
    body=re.sub(r"^(?:临时|顺便|特意|亲自|实地|总算|刚刚|终于|才|也|又|就|还|先|再|跑去|赶去)+","",body)
    if re.match(r"^(?:把|将|在|从|到|往|去|沿|顺|途经|路过|经过|为|给|替|向|于)",body):
        return True
    # A classifier closes the topical noun. Only a short result predicate
    # may follow the time adjunct, not another unbound subject.
    if topic:=re.match(r"^(?:(?:原定|原本|本来)(?:要)?(?:去|办|做))?([\w·-]{0,16}?)[这那][场趟次批回]",body):
        tail=grammar._PREFIX.sub("",body[topic.end():])
        if not re.search(r"他|她|别人|邻居|同事|朋友|把|已经|昨天|今天",topic[1]) and re.match(
                r"^(?:临时|最终|还是|才|都|已|被|又)*(?:[\w]{1,2}(?:完|好|妥|成|齐|清)(?:了|啦|时|后|[。！]|$)|"
                r"取消了|作废了|没去成|未成行|黄了|落空了|泡汤了)",tail):
            return True
    if re.match(r"^[\w]{1,10}(?:把|将|在|已经|终于|刚刚|刚才)",body) and not body.startswith(("我","本人")):
        return False
    if re.match(r"^[\w]{3,}(?:完|好|妥|成|齐|清)(?:了|啦|时|后|[。！])",body):
        # Unmarked preverbal material could be an actor. Only short bare
        # predicates or an explicit subject/locative license diary ellipsis.
        return False
    if re.match(r"^[\w]{3,}过[\w]",body) and not _SPATIAL.match(body):
        return False
    predicate=re.search(r"(?:[赶跑走转绕逛回进出爬驶飞搬跨]到|[逛跑走赶绕回转进出][过了]|"
                        r"去[过了]|到[过了]|到访|抵达|参加|出席|完成|取消了|作废了)",body)
    if predicate and predicate.start() and not re.search(r"[，,]|那边|这里|那里|一趟|那次|这次|的行程|的安排",body[:predicate.start()]):
        return False
    return True


def _described_stage(stages,line):
    """Match a realized action from a descriptive label, never a phase assignment."""
    for label in stages:
        if len(label)<4 or not label.endswith("的") or grammar.phase_label(label):
            continue
        action=re.sub(r"^[\w]{1,8}那天","",label[:-1])
        action=re.sub(r"^(?:最初|起初|最早|后来|随后|接着|然后|最后|最终|当时|我|才|又|先)+",
                      "",action).rstrip("了")
        if not re.fullmatch(r"[\w]{2,6}",action):
            continue
        predicate=re.escape(action)
        if len(action)>2 and action.endswith(("出来","起来","下去","出去","回来")):
            # Aspect may precede or follow a directional complement.
            predicate=re.escape(action[:-2])+r"了?"+re.escape(action[-2:])
        elif action.endswith(("好","完","妥")):
            predicate=re.escape(action[:-1])+r"[完好妥]"
        if hit:=re.search(predicate+r"(?:了|啦|过|时|后|给[\w]{0,12}了|的是|的[。！!]|[，,。！!]|$)",line):
            before=grammar._PREFIX.sub("",line[:hit.start()])
            if (not before or re.search(r"我(?!的)|本人|(?:^|[，,])(?:把|将|在)",before)
                    or re.fullmatch(r"[\w]{1,12}(?:那天|当天|时|后)",before)):
                return True
    return False


def witness_candidates(rows,request,query,today,rules):
    yield from _qualified_rows(rows,request,query,today,rules,retrieval=False)


def retrieval_candidates(rows,request,query,today,rules):
    yield from _qualified_rows(rows,request,query,today,rules,retrieval=True)


def _qualified_rows(rows,request,query,today,rules,*,retrieval):
    from . import inventory_core as core
    from .queries import local_date
    from .stage_manager import check_compliance

    plan=request.plan
    if (not plan or plan.intent.trigger!="INVENTORY" or plan.subject!="self"
            or plan.source_intent in ("compare","external","provenance") or plan.calendar):
        return
    scopes = tuple(_witness_scopes(request,today))
    if not scopes:
        return
    exclusions=list(query.exclude)
    exclusions.extend(re.findall(r"(?:先别|不要|不)(?:填|列|计入|包括|算入)([\w·-]{2,24})",request.text))
    for term in re.findall(r"(?:^|[，,；;。])([^，,；;。？?]{1,24}?)(?:先)?(?:别|不要|不)(?:填|列|计入|算|包括)",request.text):
        if not _FUTURE.search(term):
            exclusions.append(term.strip("把将的"))
    # An immediately linked retraction remains in scope even when the
    # authorized sentence tokenizer split at a semicolon or full stop.
    retracted=set()
    previous=None
    for row in rows:
        if previous and previous.span.turn_id==row.span.turn_id and re.match(
                r"^(?:不过|但|可是|其实|结果|后来|最终|最后|我|又|还是|说错了|更正|刚才说的|那次|这次|都|[，,：: ])*"
                r"(?:没(?:有|能)?(?:去|做|办|完成|成行)|取消了?[。！!]|作废|说错了|并没有|是假的|只是梦)",row.line):
            retracted.add((previous.span.turn_id,previous.span.start))
        previous=row
    for row in rows:
        span,quote=row.span,row.line
        if (span.turn_id,span.start) in retracted:
            continue
        if (span.speaker!="user" or span.domain!="personal" or span.parent or not quote.strip()
                or not check_compliance(quote,rules) or not grammar.factual(quote.rstrip("。！!"))
                or _UNCERTAIN.search(quote) or core._FICTION.search(quote) or core._PARTY.search(quote)
                or any(term and term in quote for term in exclusions)):
            continue
        line=grammar.local_assertion(quote)
        missed=bool(grammar._MISSED.search(line) or _FAILED.search(line))
        cancel=bool(core._CANCELED.search(line) or missed or _FELL_THROUGH.search(line))
        assertion=_FAILED.sub("取消了",grammar._MISSED.sub("取消了",line)) if missed else line
        if not _own_assertion(assertion) or _NOT_REAL.search(assertion):
            continue
        if cancel:
            if _FUTURE.search(assertion) and not re.search(r"已经取消|已取消|取消了|作废了",assertion):
                continue
            if core._UNCONFIRMED_CANCEL.search(line) or re.search(
                    r"(?:将|明天|下周|要|会|准备|打算|想|未|不|没有)(?:临时)?(?:取消|作废|撤销)",assertion):
                continue
        elif (_FUTURE.search(line) or core._NONFACT.search(line) or core._NEGATED.search(line)
              or grammar.unsafe(line) or re.search(r"未[\w]{0,6}(?:完|好|成|妥)|不(?:会|曾|去|成)",line)):
            continue
        day=event_date(line,span.at)
        if day and day>min(today,local_date(span.at)) and not cancel:
            continue
        if not day and re.search(grammar._DAY,line):
            continue
        result=bool(_RESULT.search(line))
        spatial=bool(_SPATIAL.search(line) or re.search(r"(?<!现)在[\w·-]{2,24}",line) and result)
        choices=[]
        for scope in scopes:
            if not (scope.negative if cancel else scope.positive):
                continue
            if missed and not scope.missed:
                continue
            if scope.window:
                if not scope.spoken and not day and re.search(r"上周|上个月|去年|那天|当时|时区不明",line):
                    continue
                when=local_date(span.at) if scope.spoken else day or local_date(span.at)
                if not scope.window[0]<=when<=scope.window[1]:
                    continue
            if any(key.casefold() not in line.casefold() for key in scope.entities):
                continue
            if retrieval:
                # Admission is independent of the language of a phase, unit
                # or result. Record supporting facts separately for delivery.
                if (cancel or core.possession_only(line) or core.media_topic(line)
                        or core.media_topic(line,scope.entities+scope.roles)):
                    continue
                from .hybrid_recall import _tokens
                body=line.casefold()
                # Require evidence for each argument, allowing inflection
                # and reordered constituents within the assertion.
                def supported(role):
                    if role in body:
                        return True
                    shared=set(role).intersection(body)
                    return (len(shared)>=2 and 3*len(shared)>=2*len(set(role))
                            and bool(_tokens(role) & _tokens(body)))
                binding=all(supported(role) for role in scope.roles) and bool(
                    scope.roles or scope.entities or scope.open_enum)
                fact=bool(row.events or result)
                if scope.visit:
                    fact=spatial and (fact or not scope.roles)
                if scope.projection=="STAGE_MAP":
                    fact=fact and _described_stage(scope.stages,line)
                choices.append(WitnessCandidate(row,False,binding,fact,False,False,False))
                continue
            if not cancel and scope.completion and scope.projection=="EVENT":
                if core.possession_only(line) or not (result or spatial):
                    continue
            if not cancel and scope.visit:
                destinations=scope.entities if scope.projection=="PLACE" else scope.entities+scope.roles
                if core.media_topic(line,destinations):
                    continue
                if scope.projection!="PLACE" and not spatial:
                    continue
            if scope.completed_items and (re.search(r"[这那一][场趟]",line) or not re.search(
                    r"完成|完工|搞定|[\w](?:完|好|妥|齐)(?:了|啦|过|的|时|[，。！,!]|$)",line)):
                continue
            if scope.unit=="场" and not re.search(r"场|举办|举行|参加|出席|开办|办(?:完|好|成|了)|收工",line):
                continue
            if scope.unit=="趟" and re.search(r"[这那一]场",line):
                continue
            places=scope.projection=="PLACE"
            stage=scope.projection=="STAGE_MAP"
            described=stage and _described_stage(scope.stages,line)
            if stage and not described and not (any(key in line for key in scope.stages) if scope.stages else
                              re.search(grammar._STAGE_DEFAULT,line)):
                continue
            roles=scope.roles
            # A shared verb is insufficient when the patient differs (and
            # vice versa). An annotation must bind the same roles together.
            lexical=bool(roles) and all(role in line.casefold() for role in roles)
            annotated=bool(roles) and any(e["event_id"].startswith(span.turn_id+".ann.") and
                          all(a in (e["predicate"],e["entity_key"]) for a in roles) for e in row.events)
            # An unambiguous perfective predicate is local support when
            # it actually fills the requested object or action slot.
            perfective=lexical and bool(re.search(r"[\w](?:过|了)(?:一[次回趟场]|[\w]{1,20})",line))
            # A locative adjacent to the requested perfective predicate
            # witnesses a visit without requiring a result complement.
            located=places and any(re.search(
                r"(?<!现)在[\w·-]{1,20}?"+re.escape(role)+r"(?:了|过)(?!吗|么|没|一半)",
                line,re.I) for role in roles)
            counted=scope.unit and re.search(r"[\w](?:了|过)[一二三四五六七八九十两\d]*"+scope.unit,line)
            structured=cancel or (spatial or located if places else result or spatial or perfective or bool(counted))
            if stage:
                structured=described or bool(re.search(r"(?:选|用|换|加|定|留|改|做)(?:了|过|成|为|下)|对应",line))
            if not (structured or annotated or roles and re.search(r"[\w](?:过|了|啦)",line)):
                continue
            matched=lexical or bool(scope.entities) and not roles
            strong=annotated or structured and (matched or scope.open_enum or cancel and not roles)
            # Only an in-scope primary witness can leave a gap. The
            # projection checks its exact source interval against members.
            partial=scope.primary and not cancel and strong
            semantic=not cancel and not stage and (
                lexical and (structured or places and perfective)
                or places and spatial and result and len(roles)==1 and not scope.entities
                and bool(re.search(r"[，,]|(?:在|到了?|去了?)[\w·-]+[\w](?:完|好|妥)",line)))
            choices.append(WitnessCandidate(row,strong,lexical,structured,cancel,partial,semantic))
        if choices:
            best=max(choices,key=lambda c:(c.strong,c.lexical,c.structured))
            yield replace(best,partial=any(c.partial for c in choices))
