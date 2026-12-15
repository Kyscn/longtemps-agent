"""Read-only relations between an utterance and authorized literal witnesses."""
from collections import Counter
from dataclasses import dataclass
import re

_MOVE = r"(?:放|搁|收|存|挪|移|搬|塞|摆|藏|挂|留|寄|送|带|锁)"
_RELATIVE = r"(?:叔父|伯父|父亲|母亲|父母|祖父|祖母|舅舅|姑姑|姨妈|堂兄|表姐|朋友|同事|同学|老师|同桌|室友|[爸妈爷奶叔婶姨哥姐弟妹舅侄孙]{1,2})"
_ACT = _MOVE+r"|选|挑|买|用|拿|借|还|换"
_CHANGE = re.compile(r"更正|纠正|改口|说错|改成|改为|改到|撤回|作废|转移|搬到|移到|挪到")
_SOURCE = re.compile(r"([\u3400-\u9fff]{1,8}?)(送|给|赠|寄|借|带|买|做|制|留|托)(?:来|给我|我|过)?的")
_NOUN = re.compile(r"(?:的|把|将)([\u3400-\u9fff]{2,12}?)(?=起先|起初|最初|最早|改过什么|怎么改|如何变|刚|如今|现在|后来|上[次回]|你记得|我|自己|被|[，,]|"+_MOVE+r")")
_SPEECH = re.compile(r"([^\s，,。？]{2,8})(?:说|讲|表示|告诉我)(?:他|她|自己)")
_ACTION = re.compile(r"(?:在|从|到)哪(?:里|儿|边)?(?:才|又|能|去)?([^\s，。？！的了]{1,2}?)(?=的|了|过|到|来)")
_VERB = re.compile(r"(借|换|买|卖|捡|领|取|交|见|签|拍|吃|写|修|画|遇|唱|办|开会|见面|取货|上课)(?:到|的|来|了|过|完|在哪)")


@dataclass(frozen=True)
class Target:
    speaker: str
    subject: str
    object: str
    predicate: str
    requested_fields: frozenset
    temporal_view: str
    owner: str
    source: str


def target(q, speaker="", fields=frozenset()):
    source=_SOURCE.search(q)
    obj=_NOUN.search(q) or re.match(r"^([\u3400-\u9fff]{2,10})[，,](?=你|我|助手)",q)
    if not obj:
        obj=re.match(r"^(?:最早|起初|现在|如今|撤回后)?([\u3400-\u9fff]{2,8}?)(?=如今|现在|后来|最早|起初|改过什么|怎么改)",q)
    owner=re.match(r"^(?:最早|起初|撤回后|现在|如今)?([\u3400-\u9fff]{2,5})的",q)
    actor=re.search(r"(?:^|[，,])(?:我的?)?("+_RELATIVE+r")(?=自己|本人|把|将|说|"+_ACT+r")",q)
    named=re.search(r"(?:^|[，,])([\u3400-\u9fff]{2,5})自己(?="+_ACT+r")",q)
    subject=(actor[1] if actor else named[1] if named else
             "self" if re.search(r"我(?:本人|自己|把|将|曾|上次|刚|又|还|"+_ACT+r")",q) else "")
    view=("initial" if re.search(r"最早|起初|最初|一开始",q) else
          "changes" if re.search(r"改过什么|怎么改|如何变|变动过程|前后变化",q) else
          "withdrawn" if re.search(r"撤回后|撤回之后",q) else "current")
    return Target(speaker,subject,obj[1] if obj else "","placement" if re.search(_MOVE,q) or view=="changes" else "",
                  fields,view,owner[1] if owner and not source else "",source[2] if source else "")


def conflicts(q,text):
    if not re.search(_ACT,q):
        return False
    t=target(q)
    reported=_SPEECH.search(text)
    if t.subject=="self" and re.search(r"(?:写道|原文|文中|摘录|引用|转引).{0,5}[“「『\"].{0,6}我",text):
        return True
    if t.subject=="self" and (reported or re.search(r"^(?:我的?)?"+_RELATIVE+r"(?:把|将|自己|说)",text)):
        return True
    if t.subject not in ("","self"):
        return not re.search(re.escape(t.subject)+r"(?:说[他她]|自己|本人|把|将|曾|"+_ACT+r")",text)
    if t.owner and t.object and t.owner not in text and not re.search(r"我|你|哪个|上次|之前|当时",t.owner):
        other=re.match(r"^(?:我把|我将)?([\u3400-\u9fff]{2,5})的"+re.escape(t.object),text)
        if other and not _SOURCE.search(text):
            return True
    return False


def place_witness(q,text):
    from .span_recall import _FIELD_PROOFS
    from .span_recall import _NON_TIME
    clauses=re.split(r"[,，。；;：:\n]",text)
    if re.search(r"从哪|出发地|起点",q):
        return any(re.search(r"从.{1,14}?(?:到|去|出发|前往|离开)",s) for s in clauses)
    if re.search(r"到哪|目的地|终点|前往哪",q):
        return any(re.search(r"(?:到|前往|抵达|去)(?!了?$).{1,14}",s) for s in clauses)
    action=_ACTION.search(q) or _VERB.search(q)
    if action:
        verb=re.escape(action[1])
        return any(re.search(r"(?<!现)在"+_NON_TIME+r".{1,14}?"+verb+
                             r"|"+verb+r"(?:了|过)?在"+_NON_TIME+r".{1,14}",s) for s in clauses)
    return bool(re.search(_FIELD_PROOFS["place"],text,re.I))


def _subject_surface(clause):
    """Normalize temporal adjuncts for actor checks only, never for proof."""
    from .span_recall import _FIELD_PROOFS, _NUMBER
    from .inventory_grammar import _PREFIX
    body=clause.replace("昨晚","昨天晚上").replace("今早","今天早上").lstrip()
    clock=r"(?:"+_FIELD_PROOFS["time"]+r")(?:\s*"+_NUMBER+r"\s*(?:分钟?|刻))?"
    body=re.sub(clock,"",body,flags=re.I)
    while True:
        tail=_PREFIX.sub("",body).lstrip()
        tail=re.sub(r"^(?:今天|昨天|明天|早上|上午|中午|下午|晚上|当时|然后|再|就|才|会|要|将)+","",tail).lstrip()
        if tail==body:
            return tail
        body=tail


def _field_clauses(text):
    from .span_recall import _OTHER_FIELD_SUBJECT, unreliable_personal
    for clause in re.split(r"[，,；;。！？!?\n]",text):
        if _OTHER_FIELD_SUBJECT.search(clause) or _OTHER_FIELD_SUBJECT.search(_subject_surface(clause)):
            continue
        if unreliable_personal(clause) or re.search(
                r"没有|并非|不是|不在|取消|未定|待定|不知道|不确定|没定|改口|假如|如果|据说|听说",clause):
            continue
        yield clause


def semantic_fields(text, demands, votes):
    """Only unowned, affirmative fields may acquire a focus from a subquery."""
    from .span_recall import _field_hits, unreliable_personal
    if unreliable_personal(text) or re.search(
            r"没|未|不(?:在|是|确定|会|去|做|能|再|想|知道|对|实)|并非|否认|取消|作废|待定|改口|据说|听说|转述|告诉我|"
            r"假如|如果|可能|好像|梦里|[？?]|[他她]|别人|同事|朋友|邻居|家人|"
            r"(?:^|[，,])[\w]{1,6}(?:说|表示|声称|告诉)|[“「『]",text):
        return set()
    keys={key for _,key in demands}
    from .hybrid_recall import OPERATING_POINT
    # One vector describes the entire interval. Explicit owners are handled
    # by bound_fields alone. Never reuse a sentence vote on a second clause.
    if any(name in text for name,_ in demands):
        return set()
    ordered=sorted(((score,name) for name,score in votes.items()), reverse=True)
    if not ordered or ordered[0][0]<OPERATING_POINT.cosine_floor:
        return set()
    if len(ordered)>1 and ordered[0][0]-ordered[1][0]<.03:
        return set()
    owner=ordered[0][1]
    hits=set()
    candidates=[(c,fields) for c in _field_clauses(text) if (fields:=_field_hits(keys,c))]
    if len(candidates)!=1:
        return hits
    for clause,fields in candidates:
        body=_subject_surface(clause)
        if re.match(r"^(?!我|本人|在|安排在|定在)[\w]{1,8}(?:在|把|将)",body):
            continue
        hits.update((owner,key) for key in fields if (owner,key) in demands)
    return hits


def focus_coverage(frame,group,demands,line=None):
    """Keep vector ownership attached to the exact indexed user interval."""
    bindings=getattr(frame,"focus_semantic_bindings",{})
    if not group.spans:
        return bound_fields(group.passage() if line is None else line,demands)
    hits=set()
    for span in group.spans:
        if line is not None and span.text not in line:
            continue
        hits.update(bound_fields(span.text,demands))
        hits.update(bindings.get((span.turn_id,span.start,span.text),()))
    return hits.intersection(demands)


def bound_fields(text,demands):
    """One local predicate per field proof, in either surface order."""
    from .span_recall import _FIELD_PROOFS
    names=sorted({name for name,_ in demands},key=lambda n:(-len(n),n))
    noun=re.compile("|".join(map(re.escape,names)))
    hits=set()
    for clause in _field_clauses(text):
        labels=list(noun.finditer(clause))
        if not labels:
            continue
        for key in {key for _,key in demands}:
            proofs=list(re.finditer(_FIELD_PROOFS[key],clause,re.I))
            if not proofs:
                continue
            if len(labels)==1:
                hits.add((labels[0][0],key))
                continue
            # A single clock cannot certify two coordinated activities.
            before=proofs[0].start()<labels[0].start()
            for i,label in enumerate(labels):
                left=labels[i-1].end() if i else 0
                right=labels[i+1].start() if i+1<len(labels) else len(clause)
                if before:
                    left=max(left,label.start()-24)
                    right=label.start()
                else:
                    left=label.end()
                    right=min(right,label.end()+24)
                if any(left<=p.start() and p.end()<=right for p in proofs):
                    hits.add((label[0],key))
    return hits.intersection(demands)


def relation_scores(q,groups,scores):
    """Reward a compatible relation on the same object. No recency prior."""
    t=target(q)
    if not t.object or not t.predicate:
        return
    docs={i:groups[i].passage() for i in scores if groups[i].mode in ("raw","fact")}
    def template(x):
        return re.sub(r"\d+|[一二三四五六七八九十]+","#",x)
    repeats=Counter(map(template,docs.values()))
    for i,x in docs.items():
        if t.object not in x:
            continue
        source=_SOURCE.search(x)
        bonus=1.0
        if source and t.source==source[2]:
            bonus+=1.0
            if source[1] in q:
                bonus+=.5
        if re.search(_MOVE,x) and place_witness(q,x):
            bonus+=.4
        if t.owner and t.owner in x:
            bonus+=.5
        yield i,bonus/(1+.1*min(5,repeats[template(x)]-1))


def resolve(ranked,request,authorized):
    """Select a time view before subset pruning. Only link literal authorized endpoints."""
    q=request.core_clause
    t=target(q,request.source_intent,request.requested_fields)
    if not (ranked and t.predicate and t.object) or any(g.mode not in ("fact","raw") for g in ranked):
        return ranked
    def at(g):
        return min((s.at for s in g.spans),default=0)
    matches=[g for g in ranked if t.object in g.passage()]
    day=re.search(r"(?:周|星期)[一二三四五六日天]",q)
    if day:
        dated=[g for g in matches if day[0] in g.passage()]
        if dated:
            matches=dated
    if t.source:
        related=[g for g in matches if (m:=_SOURCE.search(g.passage())) and m[2]==t.source]
        if related:
            exact=[g for g in related if _SOURCE.search(g.passage())[0] in q]
            return exact or related
    if not matches:
        return ranked
    changes=[g for g in matches if _CHANGE.search(g.passage()) and place_witness("",g.passage())]
    if not changes:
        return matches if t.owner or day else ranked
    initial=[g for g in matches if g not in changes and place_witness("",g.passage())]
    if not initial:
        return ranked
    if t.temporal_view=="initial":
        return [min(initial,key=at)]
    chain=sorted(initial+changes,key=at)
    if len(initial)!=1 or not at(chain[0]) or chain[0]!=initial[0] or len({at(g) for g in chain})!=len(chain):
        return []
    # A short correction cannot choose between two independently named owners.
    owners={m[1] for g in authorized if g.mode in ("raw","fact") and
            (m:=re.search(r"([\u3400-\u9fff]{2,5})的"+re.escape(t.object),g.passage()))}
    if len(owners)>1 and any(not any(owner in g.passage() for owner in owners) for g in changes):
        return []
    actors={target(g.passage()).subject for g in chain} - {""}
    if len(actors)>1 or any(_SPEECH.search(g.passage()) for g in chain):
        return []
    if t.temporal_view=="changes":
        return chain
    if t.temporal_view=="withdrawn" and not any("撤回" in g.passage() for g in changes):
        return []
    return chain[-1:]
