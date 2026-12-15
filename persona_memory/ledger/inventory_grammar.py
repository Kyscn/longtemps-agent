"""Literal activity frames. Open content is copied from grammatical positions only."""
from dataclasses import dataclass
import re

from .lexicon import offsets
from .recall_request import phase_label, phase_labels

_DAMAGE = re.compile(r"残缺|缺失|不详|不全|模糊|辨不|看不清|记不|忘(?:了|光|记)|没(?:有)?(?:记|抄|写|看|听)清|不记得|遗失|丢失|待核")
_UNREAL = re.compile(r"假如|如果|要是|若是|倘若|假设|可能|也许|好像|似乎|打算|计划|准备|希望|想要?|梦|虚构|开玩笑|据说|听说|转述|建议|应该|本来|原定|我不|从未|未能|未曾|差点|并非|不是|不曾|尚未|没|未曾|未去|未做|别去|取消|作废|[?？]|[吗吧][。！!]?$")
_REPORT = re.compile(r"(?:说|写道|表示|提到|问|告诉我|声称|转告|写着)(?:过|道|了)?[：:，,\s]*我|[“”「」『』‘’\"']")
_TIME = r"(?:\d{2,4}年)?\d{1,2}月\d{1,2}[日号]|前天|昨天|今天|昨日|今日|昨晚|今早|那天|隔天|次日|早上|上午|下午|晚上|傍晚|清晨|后来|最后|末了|随后|然后|接着|当时|起初|之前|刚才"
_WEEKDAY = r"(?:上|下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]"
_PREFIX = re.compile(r"^(?:(?:"+_TIME+"|"+_WEEKDAY+r")|刚|已经|曾经|曾|也|还|又|再|先|并|就|实际|确实|终于|分别|一起|都|[，, ])*")
_SENTENCE = re.compile(r"[^。！？!?\n]+[。！？!?]*")
_PART = re.compile(r"[^，,；;]+")
_NOUN = r"[\w·\-]+?"
_LOC = re.compile(r"^(?:在|到了?|去了?|回到?)("+_NOUN+r")(?:(?:也|还|又|再|先|已经|刚|都|接着|分别)*)(?:做完了?|做[了过]|完成了?|进行[了过]|参加[了过]|做)(?:一?[回场次]|[早午晚晨]场)?(.+)$")
_TRIP = re.compile(r"^(?:在("+_NOUN+r"))?(?:先|再|又|还|然后)?(?:去|到|回)(?:了|过)?("+_NOUN+r")(?=(?:做|完成|参加|进行))")
_SIMPLE = re.compile(r"^(?:去了|去过|到了|到过)("+_NOUN+r")$")
_FEST = re.compile(r"(?:赶上|正逢|恰逢|参加了?)?("+_NOUN+r")的("+_NOUN+r")(?:节|活动|行程|之旅)$")
_SCOPE = re.compile(r"我(?:打算|计划|准备|原定)?在("+_NOUN+r")的")
_CONTEXT = re.compile(r"^(?:说起|提起|回想|记得)("+_NOUN+r")那(?:趟|次|回|场)("+_NOUN+r")$")
_ORDINAL = re.compile(r"(?:那天|那次|行程中)?第([一二三四五六七八九\d]+)站(?:就)?是("+_NOUN+r")$")
_ALIAS = re.compile(r"(?:当地人|大家|人们)?管("+_NOUN+r")叫("+_NOUN+r")$|("+_NOUN+r")(?:又称|也叫|又叫|别名是)("+_NOUN+r")$|("+_NOUN+r")就是(?:前面|之前|刚才)说的("+_NOUN+r")$")


@dataclass(frozen=True)
class InventorySpec:
    subject: str
    dimension: str
    scope: str
    action: str
    patient: str
    window: tuple | None
    exclude: tuple
    list_requested: bool

    @classmethod
    def parse(cls, request, query):
        text = request.text
        scope = action = patient = ""
        head = re.split(r"(?:一共|总共|共|实际|到底)*(?:去|到|有)?[过了]?(?:几|多少)(?:个)?(?:不同的?)?(?:处|地方|地点|站|次|场|种)", text, maxsplit=1)[0]
        match = re.search(r"(?:我|本人)?(?:在("+_NOUN+r"))?(?:做完了?|做过|做了|做|完成了?|参加了?|进行过)([\w·\-]+?)$", head)
        if match:
            scope, action = match[1] or "", match[2]
            if not scope and (tail := re.search(r"在("+_NOUN+r")(?:范围内|境内)?(?:[，,？?。 ]|$)",text)):
                scope = tail[1]
        elif match := re.search(r"(?:我|本人)在("+_NOUN+r"[区县市省镇乡])([\w·\-]+?)[过了]?$",head):
            scope,action = match.groups()
        if not action:
            action,patient = query.action,query.target.canonical_id
        return cls(request.subject,query.dimension,scope,action,patient,query.window,query.exclude,
                   bool(re.search(r"哪些|地名|清单|列|报|分别",text)))

    @property
    def open_places(self):
        return self.dimension=="places" and bool(self.action) and not self.patient and self.action not in ("去","到","visit")


@dataclass(frozen=True)
class Occurrence:
    start: int
    end: int
    scope: str
    place: str
    action: str
    time: str = ""
    patient: str = ""


def unsafe(line):
    return bool(_UNREAL.search(line) or _REPORT.search(line))


def damaged(line):
    return bool(_DAMAGE.search(line))


def activity_references(line,action):
    for part in _PART.findall(line.rstrip("。！!")):
        if (m:=_CONTEXT.fullmatch(part)) and m[2]==action:
            yield m[1]


def scope_hints(line, action):
    if action not in line or _REPORT.search(line) or re.search("如果|假如|假设|要是|没|并非|不是",line):
        return set()
    found = {m[1] for m in _SCOPE.finditer(line)}
    for part in _PART.findall(line.rstrip("。！!")):
        if (m := _FEST.fullmatch(part)) and m[2]==action:
            found.add(m[1])
    return found


def identity(line):
    body=line.strip(" 。！!")
    if unsafe(body):
        return
    if m := _ALIAS.fullmatch(body):
        return "alias",*(v for v in m.groups() if v)
    if m := _ORDINAL.fullmatch(body):
        n=m[1]
        return "ordinal",int(n) if n.isdecimal() else "一二三四五六七八九".find(n)+1,m[2]


def inside_quote(text,start):
    prefix=text[:start]
    return prefix.count('"')%2 or any(prefix.count(a)>prefix.count(b) for a,b in ("“”","「」","『』","‘’"))


def independent_prefix(line):
    """Keep a completed assertion before a separate damaged witness.
    The delivered quotation still contains the full sentence and its qualifiers.
    """
    if damaged(line) and not _REPORT.search(line) and not re.search(r"[?？]|取消|作废|更正",line):
        separate=re.search(r"[，,；;](?:另有|还有一处|另一次|有一回|另一个地方)",line)
        if separate and damaged(line[separate.end():]):
            return line[:separate.start()]
    return line


def occurrences(text, target=""):
    """A sentence bounds modality. A continuation never introduces a new actor."""
    for sentence in _SENTENCE.finditer(text):
        line=independent_prefix(sentence[0])
        if unsafe(line) or damaged(line) or inside_quote(text,sentence.start()):
            continue
        scope=festival=previous=""
        owner=False
        foreign=False
        for part in _PART.finditer(line.rstrip("。！!")):
            raw=part[0].strip()
            if m := _FEST.fullmatch(raw):
                scope,festival=m.groups()
                continue
            body=_PREFIX.sub("",raw)
            if re.match(r"^(?:我(?:的|朋友|家人|同事|爸|妈)|(?!(?:我|本人|在|去|到|回)).{1,10}?(?:在|去了|到过))",body):
                owner=False
                foreign=True
                continue
            if body.startswith(("我","本人")):
                owner=True
                foreign=False
                body=_PREFIX.sub("",body.removeprefix("本人").removeprefix("我"))
            elif foreign or not owner and not re.match(r"^(?:再|又|接着|然后|随后|隔天|傍晚|次日|末了)",raw):
                continue
            place=action=patient=""
            if m := _TRIP.match(body):
                scope=m[1] or scope
                body="去"+body[m.start(2):]
            if m := _LOC.match(body):
                place,action=m.groups()
                if not re.search(r"做完|做[了过]|完成|进行[了过]|参加[了过]|去了|到了",raw):
                    continue
                action=re.split(r"才|之后|以后|然后|并且|顺便",action,1)[0].rstrip("啦哦")
                if "的" in place:
                    scope,place=place.split("的",1)
            elif m := _SIMPLE.fullmatch(body):
                place,action=m[1],festival or previous or "去"
            elif target and (m := re.fullmatch(r"(?:在|去|到)("+_NOUN+r")(?:也|又|还)?"+re.escape(target)+r"(?:了|过|完了?)",body)):
                place,action=m[1],target
                if "的" in place:
                    scope,place=place.split("的",1)
            elif previous and (m := re.fullmatch(r"(?:去|到|回)("+_NOUN+r")(?:也一样|也是|也做了|又做了)?",body)):
                place,action=m[1],previous
            elif owner and not target and not body.startswith(("在","去","到","回","是","有","说","感觉","觉得")) and (
                    m := re.fullmatch(r"([\w·\-]+?)(?:了|过)([\w·\-]+)",body)):
                action,patient=m.groups()
            if not (place or patient) or not action or place in ("一处","某处","某地","别处","那里","那儿"):
                continue
            start=sentence.start()+part.start()
            stamp=re.search(_TIME,raw)
            if action not in raw or scope and scope not in raw or owner and "我" not in raw:
                start=sentence.start()
            yield Occurrence(start,sentence.start()+part.end(),scope,place,action,stamp[0] if stamp else "",patient)
            previous=action


def validate(text, item, frames):
    allowed={"source_ref","quote","left_anchor","place","action","object","time_surface","scope"}
    if not isinstance(item,dict) or item.keys()-allowed or not all(isinstance(v,str) for v in item.values()):
        raise ValueError("invalid annotation fields")
    pos=offsets(text,item["quote"],item.get("left_anchor",""))
    if not pos:
        raise ValueError("ambiguous quote")
    matches=[f for f in frames if pos[0]<=f.start and pos[1]>=f.end and
             all(item[k]==v and v in item["quote"] for k,v in (
                 ("action",f.action),("place",f.place),("object",f.patient or f.place),
                 ("time_surface",f.time),("scope",f.scope)) if k in item)]
    if len(matches)!=1:
        raise ValueError("unverified annotation")
    return matches[0]


# Operation spans, including words after the interrogative, carry the binding
# constraints. A target such as "地方" alone loses that information.
@dataclass(frozen=True)
class Projection:
    operation: str
    projection: str
    window: tuple | None
    action: str = ""
    subject: str = ""
    stages: tuple = ()
    lifecycle: tuple = ()
    scope: str = ""
    fields: tuple = ()
    spoken: bool = False


_SPOKEN = re.compile(r"(?:今天|今日|昨天|昨日|前天|[这本上]周|月|日|号|天|年)(?:里|内)?[，, ]*"
                     r"(?:我|本人)?(?:曾经|都|还)?(?:说|讲|聊|提|写|记录)(?:过|了|的)")
_PLACE_SLOT = re.compile(r"(?:哪几|哪些|多少|几)个?(?:不同的?)?(?:地方|地点|场所|处|站)|(?:地方|地点|场所)(?:都)?有哪些")
_DO = r"(?:做完|完成|参加|进行|做|实施|开展|参与)(?:了|过)?"
_DAY = r"(?:\d{4}-\d\d-\d\d|(?:\d{4}年)?[一二三四五六七八九十\d]{1,3}月[一二三四五六七八九十\d]{1,3}[日号]|昨日|今日|昨天|今天|前天)"
_STAGE_LINK = r"(?:对应|保留|选用|采用|改用|换成|使用|新增|添加|加入|选|加|用|做|定)(?:了|的)?(?:是)?"
_STAGE_DELIM = re.compile(r"、|以及|和|与|及|[，,]")
_STAGE_HEAD = re.compile(r"^(?:我(?:在)?|本人|在|当时|后来|最后|起初|最初|当初|接着|然后|到了)")
_STAGE_DEFAULT = r"(?:第[一二两三四五六七八九十\d]+(?:阶段|次|轮|期|步|版|场)|(?:初|中|后|末)期|阶段[\w]{1,4})"


def stage_keys(line):
    head=re.split(r"分别|各自|各\s*(?:是|对应|用|为|选|阶段|个阶段)",line,maxsplit=1)[0].strip(" ，,？?")
    parts=tuple(dict.fromkeys(phase_labels(head) or [x.strip() for x in _STAGE_DELIM.split(head) if x.strip()]))
    return parts if len(parts)>1 else ()


def place_action(line):
    slot=_PLACE_SLOT.search(line)
    if not slot:
        return "", ""
    before,after=line[:slot.start()],line[slot.end():].strip(" ，,？?。")
    region=re.search(r"(?:我|本人)?在([\w·-]{2,16}?)(?:范围内|境内)?(?:都|实际|曾经)?(?:去|到)[过了]?$",before)
    scope=region[1] if region else ""
    purpose=re.search(r"为了?("+_NOUN+r")(?:去|到)[过了]?$",before)
    if purpose and re.fullmatch(r"(?:不同的?)?(?:地方|地点|场所)?",after):
        return purpose[1],scope
    if found:=re.search(r"我在("+_NOUN+r")"+_DO,before):
        scope=found[1]
    after=re.sub(r"^(?:地方|地点)?(?:去|到)?(?:"+_DO+r")?(?:一[次场])?","",after)
    after=re.sub(r"(?:的|呢|来着|过|了|啊|呀|吗)+$","",after)
    if after and not re.match(r"^(?:分别|一共|总共|有|是|列|都|地名|并|请)",after):
        return re.split(r"[,，。；;？?]",after,maxsplit=1)[0],scope
    before=re.sub(r"(?:实际|一共|总共|共|都|曾经|去|到|过|了|在|的|有)+$","",before)
    if hit:=re.search(_DO+r"("+_NOUN+r")$",before):
        return hit[1],scope
    # A bare activity before a visit or a nominalized location slot.
    prefix=line[:slot.start()]
    prefix=re.sub(r"(?:去过|去了|到过|到了|过的|了的|过|了|的|都|实际|一共|总共)+$","",prefix)
    prefix=re.sub(r"^(?:我|本人|上个月|上月|本月|上周|这周|以前|都|实际|曾经)+","",prefix)
    if re.fullmatch(r"[\w·\-]{2,24}",prefix) and not re.search(
            r"年|月|日|周|天|近|从|到|去|在|访|列|盘点|统计|记得|帮|请|现在|之前|算|截止|截至|目前|一共|多少",prefix):
        return prefix,scope
    return "",scope


_CONTEXT_ONLY = re.compile(
    r"^(?:回来后?|但|不过|反而|倒是|也|还|一直|始终|却|并|我|就|仍然|没有|没|并不|不|太|很|再|怎么|有点|都)*"
    r"(?:觉得|感觉|感到|累|疲倦|紧张|害怕|开心|难受|冷|热|[下落飘滴]着?[雨雪]|[刮起]风|天[晴黑亮])")


def local_assertion(line):
    """A separate affect/weather predicate cannot negate a prior result.
    Keep subsequent corrections, modality and lifecycle clauses in scope.
    The original authorized sentence is always the delivery unit.
    """
    parts = re.split("[，,；;]",line)
    if len(parts)==1:
        return line
    kept = [parts[0]]
    for part in parts[1:]:
        if _CONTEXT_ONLY.match(part.strip()) and not re.search(
                r"取消|作废|撤销|未|改口|更正|其实|说错|并非|不是|没.{0,6}(?:[完好成妥]|去|到|过|了)",part):
            continue
        kept.append(part)
    return "，".join(kept)


def spoken_axis(line):
    return bool(_SPOKEN.search(line) or re.match(
        r"^(?:我|本人)?(?:曾经|都|还)?(?:说|讲|聊|提|写|记录)(?:过|了|的)",line))


def projections(request,today):
    from .inventory_core import _window
    ops=request.plan.operations if request.plan else ()
    if not ops or not request.inventory:
        return ()
    # Single tallies of completed units, visits and named location classes
    # need the occurrence projector's category matching and proof budgeting.
    # A purpose attached to the visit instead needs a same-event witness.
    if (len(ops)==1 and ops[0].operation=="DISTINCT" and ops[0].projection=="PLACE"
            and not re.search(r"(?:几|多少)(?:个|处)?(?:不同的?)?(?:地点|地方|场所)[\w·-]{2,}"
                              r"|(?:为|为了)[\w·-]+(?:去|到)[过了]?(?:几|多少)",request.text)):
        return ()
    # A trailing request for the names or a scope qualifier is already
    # satisfied by the original scoped DISTINCT projection.
    if ops[0].operation=="DISTINCT" and all(
            op.projection=="FIELD" and re.match(r"^(?:地名|名称|在\w+$)",op.target)
            for op in ops[1:]) and re.search(_DO+r"[\w·\-]+(?:去|到)[过了]?(?:几|多少)",ops[0].target) and "在" in request.text:
        return ()
    if len(ops)==1 and ops[0].projection not in ("PLACE","STAGE_MAP") and not _PLACE_SLOT.search(request.text):
        return ()
    result=[]
    subject=action=""
    for op in ops:
        line="".join(request.text[a:b] for a,b in op.source_spans).strip(" ，,。？?")
        window=_window(line,today)
        if not window and op.time_window:
            window=_window(" ".join(op.time_window),today)
        kind=op.projection
        stages=stage_keys(line) if re.search(r"各|分别",line) else ()
        fields=tuple(k for k,pat in (("CANCEL_DATE","哪天|何时|日期|几[月号日]|什么时候"),
                                    ("CANCEL_REASON","为什么|为何|原因|什么原因")) if re.search(pat,line))
        if kind=="STAGE_MAP" or stages and op.operation=="ENUMERATE":
            result.append(Projection("GROUP_MAP","STAGE_MAP",window,stages=stages,spoken=spoken_axis(line),
                          subject=re.split(r"各阶段|各个阶段",line)[0] if not stages else ""))
            subject=action=""
            continue
        if op.dimension and (kind=="PLACE" or _PLACE_SLOT.search(line)):
            verb,scope=place_action(line)
            action=verb or (action if op.operation=="DISTINCT" else "")
            subject=""
            result.append(Projection(op.operation,"PLACE",window,action,scope=scope,lifecycle=op.lifecycle,
                                     spoken=spoken_axis(line)))
            continue
        if op.dimension:
            action=re.sub(r"(?:了|过)?(?:几|多少)[次回场趟].*$","",op.target)
            action=re.sub(r"^(?:我|共|一共|总共|上个月|上月|本月|最近|都|参加了|完成了)+","",action)
            result.append(Projection(op.operation,kind,window,action,lifecycle=op.lifecycle,
                                     spoken=spoken_axis(line)))
            subject=""
            continue
        key=re.split(r"那一?栏|该写|是去|去了|去过|到底|到底去|是否|有没有|取消|原定|安排|哪|怎么|何时|为什么|为何|什么|未成行|没去|改期|还是|状态",line,maxsplit=1)[0]
        key=re.sub(r"^(?:我的|我|另外|还有|以及|其中|那次|这次|下一次|下次|后来|最后|实际|请问|再问)+","",key).strip("的了呢")
        key=re.sub(r"(?:后来|最后|最终|究竟|那次|那趟|是)$","",key)
        key=re.sub(r"(?:临时|突然|正式|本来|已经|原本|当时|后来|最终|又|被|已)+$", "", key)
        # A status subject must be a noun phrase. Do not reuse a whole
        # question or a temporal modifier as an entity in missing fields.
        if (re.search(r"还要|要不要|能不能|是不是|该不该|[吗么呢？?]|^(?:去|在|把|如果|要是)",key)
                or not re.fullmatch(r"[\w·\-]{1,24}",key)):
            key=""
        if key:
            subject=key
            action=""
        result.append(Projection(op.operation,kind,window,action,subject,lifecycle=op.lifecycle,fields=fields))
    return tuple(result)


@dataclass(frozen=True)
class Fact:
    proof: tuple
    day: object
    state: str
    name: str
    place: str = ""
    action: str = ""
    planned: bool = False
    cancel_date: str = ""
    reason: str = ""
    scope: str = ""
    token: str = ""
    interval: tuple = ()
    spoken_day: object = None


_PLAN = re.compile(r"原定|原计划|原本|本来|计划|打算|准备|约好|约定|安排好|预定|预约")
_MISSED = re.compile(r"未成行|未能成行|没(?:有)?成行|没(?:有|能)?去(?:成)?|未(?:能)?去|没(?:有|能)?到场|未出席|未发生|没(?:有)?发生|未能参加|没(?:有)?参加")
_CANCEL = re.compile(r"取消|作废")
_MOVED = re.compile(r"改期|改到|改为|推迟|延期|改约")
_FOREIGN = re.compile(r"我(?:的)?(?:朋友|同事|家人|邻居|爸|妈|哥|姐|弟|妹)|(?:他|她|别人|朋友|邻居|同事|队友|有人)(?:们)?(?:说|在|去|到|把|完成|用|参加|计划|约|原|的)|告诉我|听说|据说|转述|表示|说过|写道|声称|[：:]我")
_DOUBT = re.compile(r"如果|假如|要是|可能|也许|大概|似乎|不确定|好像|据说|听说|虚构|梦到|想象|差点|是否|不是|并非|并未取消|没(?:有)?取消|不取消|未取消|取消不了|不曾|从未|[?？]|[吗吧呢]$")


def factual(line):
    return not (_FOREIGN.search(line) or _DOUBT.search(line) or _REPORT.search(line)
                or damaged(line) or re.search(r"说[，,]?我|(?:想|准备|计划|打算|可能|考虑|要|会|应该|别|不要)(?:要|再)?取消",line))


def cancellation_fields(line,at):
    from .queries import source_date
    # Never substitute the speech date, appointment date or an unrelated cause.
    stamp=reason=""
    hit=re.search(r"("+_DAY+r")(?:(?:因(?:为)?|由于)[\w·\-]{1,24}?)?(?:才|正式|临时|决定|最终|就|已|把这次)?取消|取消(?:的)?(?:日期|时间)?(?:是|为|在|于)("+_DAY+r")",line)
    if hit:
        raw=hit[1] or hit[2]
        day=source_date(raw,at)
        if day and not re.search("原定|原计划|约定",line[max(0,hit.start()-5):hit.start()]):
            stamp=str(day) if raw in ("昨天","前天","今天","昨日","今日") else raw
    if hit:=re.search(r"(?:因为|由于|因)([\w·\-]{1,40}?)(?:(?:于|在)?"+_DAY+r")?(?:才|而|所以|临时|正式|被)?取消|取消(?:了)?[，,]?(?:的)?(?:原因(?:是|为)|是因为|因为)([\w·\-]{1,40})",line):
        reason=hit[1] or hit[2]
    return stamp,reason


def clean_prefix(text):
    return _PREFIX.sub("",re.sub(r"^(?:(?:"+_DAY+r")|[，, ]|于|在(?=\d)|我(?:的)?|本人|实际|确实|曾经|还|又|已经|已|后来|最终|最后|原定|原本|本来|原计划|计划|约好|约定|打算|准备|了|把|将)+","",text))


def location(body,actions):
    """Split only a single predicate frame. No cartesian product of slots."""
    m=re.fullmatch(r"(?:在|前往|去[了过]?|到访[了过]?|到[了过]?|抵达了?|回到)([\w·\-]+)",body)
    if not m:
        return "",""
    tail=m[1]
    if hit:=re.fullmatch(r"([\w·\-]+?)(?:并且|并|又|也|还|已|实际)*"+_DO+r"(?:一[次场])?([\w·\-]+)",tail):
        return hit[1],re.sub(r"(?:过了|了|过)$","",hit[2])
    for verb in actions:
        if hit:=re.fullmatch(r"([\w·\-]+?)(?:并|又|也|还|去|已|实际|顺便|并且)*(?:"+_DO+r")?(?:一[场次])?"+re.escape(verb)+r"(?:过了|了|过|完了?)?(?:一[次场])?",tail):
            return hit[1],verb
    if not body.startswith("在") and not re.search(r"之后|然后|后来|为了|再去|又去|并去|改去|接着",tail):
        return tail,""
    return "",""


def event_facts(row,actions,subjects):
    from .queries import local_date
    from .inventory_core import event_date
    line=row.line.strip(" 。！!；;")
    if damaged(line):
        head,sep,tail=line.partition("，")
        if sep and _CANCEL.search(head) and damaged(tail) and re.match(
                r"^(?:但|不过|具体|确切|取消的?)*(?:日期|原因|时间|哪天)",tail):
            line=head
    if not factual(line):
        return
    day=event_date(line,row.span.at)
    if not day and not re.search(_DAY+r"|那天|上个月|上月|上周|去年|时区不明",line):
        day=local_date(row.span.at)
    proof=row.span.sources()
    token=re.search(r"(?:编号|事件号|单号)[：: ]*([A-Za-z0-9_-]+)",line)
    token=token[1] if token else ""
    owner=bool(re.match(r"^(?:(?:"+_DAY+r")|[，, ]|后来|最后|随后|当天|当时|原本|原定|原计划|今天|昨天|上周|上个月|这次|其实|最终|本来|之前|起初|早上|下午|晚上)*(?:我|本人)",line))
    named=next((s for s in subjects if clean_prefix(line).startswith(s) or
                owner and re.search(r"(?:取消了?|把|将)"+re.escape(s)+r"(?:[，,]|$|那次|的|已|取消)",line)), "")
    if named and re.search(r"(?:他|她|朋友|邻居|同事|别人|队友|小[\w])(?:在|去|到|说|计划|准备|取消)",line[len(named):]):
        return
    if not owner and not named:
        return
    planned=bool(_PLAN.search(line))
    cancel=_CANCEL.search(line)
    missed=_MISSED.search(line)
    moved=_MOVED.search(line)
    if cancel or missed or moved or planned:
        # Future intent can govern the transition itself ("plan to cancel").
        # It does not attest either the decision or its effective date.
        transition=cancel or missed or moved
        if transition:
            lead=re.split(r"[，,]",line[:transition.start()])[-1]
            if re.search(r"将要|尚未|还未|明天|下周|下个?月|后天|拟于?|预计|准备|打算|考虑|希望|或许|将会|可能会|将$",lead):
                return
            if re.search(r"(?:计划|原定|约定|决定要|想|要|会)(?:在|于)?(?:"+_DAY+r")?(?:正式|临时)?$",lead):
                return
        # Do not attach a later, separately named cancellation to a visit.
        if not named and re.search(r"[，,](?:后来|最后|但|最终)?(?:我)?(?:又|才)?(?:取消了?[\w]{2,}|(?:去|到|在)[^，,]+取消)",line):
            return
        state=("CANCELLED" if cancel else "EXPLICIT_NON_OCCURRENCE" if missed else
               "RESCHEDULED" if moved else "PLANNED")
        head=re.split(r"[，,]|(?:由于|因为|因)|取消|作废|改期|延期|改到|推迟|未成行|没去成|没有成行",line,maxsplit=1)[0]
        body=clean_prefix(re.sub(_DAY,"",head)).removesuffix("正式").removesuffix("临时").removesuffix("被").removesuffix("已")
        body=re.sub(r"(?:那次|这次|的安排|的行程|的计划|那趟)$","",body).removeprefix("的")
        if missed:
            body=re.sub(r"^(?:没(?:有|能)?|未能?)(?=去|到|参加)","",body)
        place,action=location(body,actions)
        name=named or place or body
        if not name and cancel:
            target=re.search(r"取消了?([^，,]+)",line)
            if target:
                name=re.sub(r"(?:那次|的计划|的行程)$","",target[1])
        if not name and missed:
            name=re.search(r"(?:去成?|参加)([\w·\-]+)",line[missed.start():])
            name=name[1] if name else ""
        if name:
            stamp,reason=cancellation_fields(line,row.span.at) if cancel else ("","")
            if re.fullmatch(r"[\w·\-]+",name):
                yield Fact(proof,day,state,name,place,action,planned,stamp,reason,token=token)
        return
    if day and day>local_date(row.span.at):
        return
    if unsafe(line) or re.search(r"下个?月|明年|下星期|万一|假使|虚拟|故事里|小说中|不去|不曾|尚未|从不|将要|想去|会去|要去|下周|明天|后天|即将|希望",line):
        return
    # An explicit same-place continuation is part of the visit frame.
    joined=re.sub(r"([，,])(?:并|并且)?(?:我)?(?:在那里|在那儿|在当地|在该处)(?="+_DO+r")","",line)
    for part in _PART.findall(joined):
        body=clean_prefix(part)
        if named:
            body=clean_prefix(body.removeprefix(named))
        place,action=location(body,actions)
        if re.search(r"那[儿里]|该处|别处|其他地方",place):
            continue
        if not re.search(r"去了|去过|到了|到过|到访|抵达|做完|完成|做过|做了|参加了|进行了|了(?:一[次场])?$|过$|完了?$",body) and not (
                action and event_date(part,row.span.at) and day and day<=local_date(row.span.at)):
            continue
        if not place:
            action=next((a for a in actions if re.fullmatch(r"(?:"+_DO+r")?"+re.escape(a)+r"(?:了|过|完了?)?",body)),"")
        if place in ("那里","那儿","某地","某处","一处","别处","这里","这儿"):
            continue
        scope=""
        if "的" in place:
            scope,place=place.split("的",1)
        if place or action or named and re.search("完成|成行",body):
            yield Fact(proof,event_date(part,row.span.at) or day,"COMPLETED",named or place or action,place,action,scope=scope,token=token)


def stage_pairs(row,task):
    """Keep the condition and its value in one assertion, never zip separate lists."""
    line=row.line.strip(" 。！!；;")
    if not factual(line) or unsafe(line):
        return
    for part in _PART.findall(line):
        body=clean_prefix(part).removeprefix("在")
        if task.subject:
            if not body.startswith(task.subject):
                continue
            body=body[len(task.subject):].lstrip("的")
        keys=task.stages
        if not keys:
            m=re.match(_STAGE_DEFAULT,body)
            if not m:
                continue
            keys=(m[0],)
        for key in keys:
            label=_STAGE_HEAD.sub("",key)
            stem=re.sub(_STAGE_LINK+r"$","",label).rstrip("的")
            if not stem:
                continue
            source=_STAGE_HEAD.sub("",body)
            if phase_label(stem):
                # Normalize only the label, leaving the value and its witness intact.
                prefix=re.split(_STAGE_LINK+r"|是|为|[：:→]",source,maxsplit=1)[0]
                if phase_label(prefix)==stem:
                    source=stem+source[len(prefix):].lstrip()
            if not source.startswith(stem):
                continue
            tail=source[len(stem):].removeprefix("时").removeprefix("的")
            # A named phase alone is insufficient. Require an assignment verb.
            m=re.fullmatch(r"(?:我)?(?:"+_STAGE_LINK+r"|是|为|[：:→])(?:的)?(?:是)?(?:了)?\s*[《「]?([\w·\-]{1,64})[》」]?",tail)
            if not m:
                continue
            value=m[1]
            if not re.search(r"没有|未知|未定|不明|还是|或者|可能|取消|计划|改期|还没|未确认",value):
                yield key,value
