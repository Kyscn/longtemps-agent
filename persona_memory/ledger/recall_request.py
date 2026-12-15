"""Parse the memory task separately from deciding what it may disclose."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import astuple, dataclass, field, fields as dataclass_fields
from hashlib import sha256
from typing import Literal
import json
import re
import unicodedata


_SENTENCES = re.compile(r'《[^》]*》|“[^”]*”|「[^」]*」|『[^』]*』|(?<!\d)\.|\.(?!\d)|[。！？!?；;\n]')
_ASK = re.compile(r"[?？]|[吗么呢]$|哪|什么|啥|怎么|怎样|如何|多少|几|谁|是否|有没有|为何|为什么|多久|多长时间|"
                  r"\b(?:what|why|when|where|who|which|how|did|have|do)\b", re.I)
_PAST = re.compile(r"记得|回顾|回忆|之前|此前|先前|上[次回]|以前|曾经|原先|当时|过往|说过|"
                   r"提过|先定|最终|最后|定好的|挑好的|约好的|原来的|\b(?:remember|previous|last time|earlier|before)\b", re.I)
_WRITE = re.compile(r"(?:帮|替|请|麻烦|给我|我得|得先|我想).{0,42}(?:写|拟|留.{0,5}(?:条|纸|信)|整理|列|核对|对一遍|说清楚)"
                    r"|开口.{0,8}(?:说清|讲清)|\b(?:draft|write|summarize|prepare)\b", re.I)
_DEPENDENCY = re.compile(r"(?:按|根据|照|沿用).{0,18}(?:我|我们|原|前|旧)|"
                         r"(?:定|挑|选|用|说|报|交代|约|商量)(?:过|好|下|的)|(?:自家|本来|现行).{0,16}(?:标准|参数|比例|数值)|"
                         r"是多少|有几|为什么|什么原因")
_CANONICAL_TASK = re.compile(r"原话|原句|原文|逐字|复述|单引|提醒|督促|催我|查一下|核对|对一遍|"
                             r"几点|何时|哪天|哪一天|什么时候|哪儿|多久一次|频率|来着|相差|相隔|隔了|清单|"
                             r"\b(?:verbatim|exact quote|remind|look up|check)\b", re.I)
_EXTERNAL = re.compile(r"论坛|评测|网友|文章|网帖|帖子|帖里|报道|攻略|网文|网页|社报|报刊|作者|博主|外部|网站|"
                       r"\b(?:article|website|post|blog|review|forum)\b", re.I)
_COMPARE = re.compile(r"对比|比较|区别|怎么分|不同|差别|也.{0,12}(?:吗|么)|我与|我和|versus|compare", re.I)
_PERSONAL = re.compile(r"我|你的|上[次回]|记得|本人|自己|\b(?:my|our|I)\b", re.I)
_PROVENANCE = re.compile(r"我(?:自己|本人)(?:说|讲)(?:过|要|的)?")
_ADOPTION = re.compile(r"(?:我|本人).{0,18}(?:采用|采纳|用过|跟着做|照着做)|(?:采用|采纳|用过).{0,18}(?:么|吗|[?？])")
_QUOTE = re.compile(r"原话|原句|原文|逐字|复述|单引|verbatim|exact (?:quote|words)", re.I)
_COUNT = re.compile(r"(?:几|多少)[次处场个回趟]|总共|一共|清点|how many", re.I)
_QUIET = re.compile(
    r"(?:早上好|晚上好|早安|晚安|你好|嗨|哈喽|谢谢(?:你)?|在吗)[。！？.!?]*$"
    r"|(?:烦|怨|埋怨|嫌弃|讨厌|生).{0,4}(?:我|我的气)|(?:我刚才|我是不是|刚才是不是我|刚刚是不是我|方才是不是我).{0,8}(?:太急|太冲|太凶)"
    r"|(?:今晚|今早|晌午|午后|今天|现在|等会儿).{0,16}(?:吃什么好|吃点啥|喝什么好|充饥好|填饱肚子好)|还好吗|忙吗|好不好[。！？!?]*$"
    r"|(?:我(?:是不是|难道|这样).{0,8}|我(?:刚才|现在).{0,8})(?:很笨|太笨|很差|很烦|讨人嫌|丢脸|没用|糟糕|做错了)"
    r"|(?:你.{0,10}(?:在意|爱|介意|理解)我|我.{0,8}(?:让你失望|给你添麻烦))"
    r"|我好委屈|委屈得|想掉眼泪|胸口发堵|想哭|撑不住|崩溃|心里.{0,4}(?:堵|难受)"
    r"|\b(?:hi|hey|hello|good morning|thanks|are you mad at me)[.!?]*$", re.I)
_GENERAL = re.compile(r"^(?:为什么|怎么样|怎么才能|如何|怎么办|什么是|请问什么叫)|(?:应该|要不要).{0,8}(?:怎么办|怎么做)")
_FACT_REQUEST = re.compile(r"(?:放|搁|存|收|搬|刻|叫|写|接|选|挑|订|定|装|提|画|种|住|用|买|装|带|拿|做|去|算|掺|靠|对|练|隔|换|花|包|留|有|习惯|原理|暗号|同意|需).{0,18}"
                           r"(?:哪|什么|啥|几|多少|了吗|过吗|过么|是否|[吗么]|[?？])|"
                           r"(?:哪|什么|几|多少|啥).{0,12}(?:次|件|处|款|种|装置|名称|时|页|块|日|物|人)|"
                           r"(?:哪|多少|什么|谁|啥|怎么|几).{0,12}(?:放|搁|存|选|去|说|写|用|提|做|定)|"
                           r"是[？?]$|寸|规格")
_DAY_TOKEN = (r"(?:(?:[\d零〇一二三四五六七八九]{4}年)?[一二两三四五六七八九十\d]{1,3}月"
              r"[一二两三四五六七八九十\d]{1,3}[日号]|\d{4}[-/]\d{1,2}[-/]\d{1,2}|[今昨明前后][天日])")
_RANGE = rf"(?:自从?|从)?{_DAY_TOKEN}\s*(?:到|至)\s*(?:{_DAY_TOKEN}|现在|目前)"
_BOUND = rf"(?:(?:截至|截止到?|直到|到|至)(?:{_DAY_TOKEN}|现在|目前)|至今)"
_ROLLING = r"(?:最近|近|过去完整|过去|滚动|前|这)[一二两三四五六七八九十\d]+个?(?:自然|日历)?(?:月|天|日|周)"
_TIME = re.compile(rf"{_RANGE}|{_BOUND}|{_ROLLING}|{_DAY_TOKEN}|(?:上|下|本|这)(?:个?星期|周)[一二三四五六日天]?|"
                   r"\d{4}年\s*\d{1,2}月(?:\s*\d{1,2}[日号])?|\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?|(?:[今去]年|今天|到现在|至今|近[一二两三四五六七八九十\d]+个?[天日月]|[本上过去前后近这那](?:[个几两]?(?:月|周|星期|年)|几天))|"
                   r"[昨明前后]天|(?:周|星期)[一二三四五六日天]|(?:自|从|截至)[^，,。]{1,15}(?:以来|为止)|"
                   r"\b(?:last|next|this) (?:day|week|month|year)\b", re.I)
_PREFIX = re.compile(r"^(?:对了|顺便问下|顺便问问|请问|那个|嗯)[，,：:\s]+")
_LINK = re.compile(r"(?:关于|说到|以|针对|就)([^，,。；]{2,26})$|[「“『]([^」”』]+)[」”』]")
_DEICTIC = re.compile(r"(?:这|那)(?:个|次|份|项|场|种|套|本|件|支|回)|^(?:它|其|这些|那些)")
_CONSTRAINT = re.compile(r"(?:(?:(?<!分)别|不要|不算|排除|只算|只查|只问|只看|仅限)[^，,。；!?！？]{1,25})|私下|有旁人|旁人在场|只我一人")

_FIRST_PERSON = re.compile(r"(?<![你他她])我|本人|(?<![你他她])自己|\b(?:i|my|mine)\b",re.I)
_ENUMERATION = re.compile(r"盘点|枚举|逐项|分别列|列出.{0,16}(?:哪些|成员|所有|全部|已完成|已取消)|"
                          r"(?:完成|办成|做成|取消|作废|到过|跑完).{0,10}(?:哪些|哪几[场处项趟类]|了几)|"
                          r"几(?:种|类|趟|项)|多少(?:种|类|趟|项)|\b(?:list (?:all|each)|enumerate)\b",re.I)
_REVISION_INVENTORY = re.compile(r"(?:改期|改约|改过|调整|变更|推迟|提前).{0,8}(?:几|多少)[次回]|"
                                r"\bhow many.{0,25}(?:reschedul|postpon|chang)",re.I)
_INVENTORY_DURATION = re.compile(r"相差|相隔|隔了|距今|(?:多久|多少(?:小时|天|周|个月|年))|"
                                r"\bhow many (?:hours?|days?|weeks?|months?|years?)\b",re.I)
_OBJECT_UNITS = r"公斤|[双副盒箱组棵株颗辆架栋间碗杯盘块片根扇对斤克包套批单台张卷条把支枚份册本只件瓶袋]|个(?!月|星期)"
_STATE_QUANTITY = re.compile(rf"(?:有|养|存|留|剩|攒|备|买|收)(?:着|下|到|过|了)?\s*(?:几|多少)(?:{_OBJECT_UNITS})")
_OBJECT_QUANTITY = re.compile(rf"(?:几|多少)(?:{_OBJECT_UNITS})")
_SPLIT_COUNT = re.compile(r"([\u3400-\u9fff])(?:了|过)?(?:几|多少)([次回趟场]?)([\u3400-\u9fff]+)")
_SPEC_UNIT = r"毫米|厘米|千米|毫克|公斤|毫升|像素|千瓦|毫安|[目号档级倍瓦伏安寸尺米克升帧层排列格节章页版代期成折度]"
_SPEC_ASK = re.compile(rf"(?:几|多少)(?:{_SPEC_UNIT})")
_MEASURE_HEAD = re.compile(rf"(?:{_OBJECT_UNITS}|{_SPEC_UNIT}|[次回趟场种类处项年月周天日岁时分钱]|分钟|小时)")


def split_count_target(query):
    """Read the verb and object on either side of a frequency question."""
    match=_SPLIT_COUNT.search(query)
    if not match or match[1] in "成了过有计是":
        return None
    obj=re.sub(r"(?:来着|[吗呢呀啊吧])+$","",match[3])
    if obj and (match[2] or not _MEASURE_HEAD.match(obj)):
        return match[1],obj
    return None


_EVENT_QUANTITY = re.compile(r"盘点|逐项|清单|完成|办妥|发生|取消|改期|实际|参加|到访|去(?:过|了)|看过|出席|"
                             r"\b(?:completed|finished|attended|visited|tally)\b",re.I)
_SUPPORT_ACT = re.compile(
    r"(?:陪|陪着|抱抱|安慰|听听|听)(?:着)?我.{0,10}(?:说|讲|聊|坐|待|一会)|"
    r"(?:咱们|我们|跟我|和我).{0,6}(?:聊聊|说说话)|(?:给我|能不能).{0,5}(?:抱抱|拥抱)|"
    r"你.{0,8}(?:在干嘛|在做什么|有空吗|在忙吗)|能.{0,6}(?:陪陪我|抱我|听我倾诉)")
_SUBJECTIVE = re.compile(
    r"(?:你.{0,18}(?:嫌我|烦我|讨厌我|不理我|离开我|不想理我|对我生气|不在乎我|不喜欢我))|"
    r"(?:是不是|难道|会不会|该不会).{0,10}(?:黏人|粘人|蠢|笨|没用|差劲|矫情|碍事|讨人嫌|让人烦|惹你|"
    r"不值得|不够好|说重|说过头|太敏感|小题大做|太过分|不招人喜欢)|"
    r"(?:我|我的话).{0,14}(?:说重了|说得太重|让人讨厌)(?:吧|吗|[？?]|$)")
_FEELING = re.compile(r"我.{0,10}(?:好累|很累|睡不着|心情.{0,3}不好|一团乱|没精神|难过|心慌|慌张|"
                      r"焦虑|害怕|失落|喘不过气|不知所措|六神无主|快撑不住|什么都.{0,3}不好)")
_ADVICE = re.compile(r"怎么办|该.{0,6}(?:干嘛|做什么|怎么做|先做啥)|怎么(?:熬|缓|撑|办)|要不要.{0,6}(?:歇|休息|缓缓)")
_HYPOTHETICAL = re.compile(r"(?:如果|假如|万一|要是|怕).{1,48}(?:怎么办|咋[办整]|该怎么|怎么(?:面对|办|收场|处理|熬|撑|应付)|如何是好)")
_APPRAISAL = re.compile(
    r"(?:你(?:是不是)?觉得我|(?:我[^，。？！]{0,12})?(?:是不是|算不算|会不会|难道))"
    r"(?:又|也|真的|显得|就|已经|有些)*(?:太|挺|很|好|这么|那么|过于|有点|越来越|容易|不够)|"
    r"我怎么(?:老|总)(?:是)?|(?:唉|哎|天[啊哪呐])[，,\s]*我怎么(?:又|还|偏偏)|"
    r"你(?:现在|还)?(?:愿意|能不能|能|肯不肯|可以|可不可以).{0,12}(?:陪|听我|跟我|和我|抱|靠|理我)")
_FACT_QUESTION = re.compile(
    r"(?:哪|什么|啥|几|多少|谁|何时|为何|为什么|怎么(?:去|走|放|写|说|称))|"
    r"(?:了|过|好|完|到|清|妥|着|在|是)(?:没(?:有)?|[吗么呢吧？?])|"
    r"(?:有没有|是否|是不是).{1,32}(?:了|过|的)[吗么呢？?]*$|"
    r"\b(?:did|have|has|where|when|which|what|who|how)\b",re.I)


def _social_clause(part):
    return bool(_APPRAISAL.search(part) or _SUPPORT_ACT.search(part) or
                _SUBJECTIVE.search(part) or _HYPOTHETICAL.search(part) or _QUIET.search(part))


def _inventory_dimension(text, fields):
    if _INVENTORY_DURATION.search(text):
        return None
    if _REVISION_INVENTORY.search(text):
        return "revisions"
    if re.search(r"(?:完成|办成|做成|落实|实际|成了).{0,36}(?:取消|作废)|"
                 r"(?:取消|作废).{0,36}(?:完成|办成|做成|落实|实际|成了)|(?:完成|取消)清单|"
                 r"\b(?:completed|finished).{0,32}cancel",text,re.I):
        return "outcomes"
    enumeration = bool(_ENUMERATION.search(text))
    if not (_COUNT.search(text) or enumeration):
        # With an omitted frequency classifier the verb/object still names a
        # target. Ordinary price, time and physical measure questions stay fields.
        return "completed" if not (fields-{"quantity"}) and split_count_target(text) else None
    if re.search(r"几[种类]|多少[种类]|种类|品类|不同(?:物件|对象|器物|类型|品种)|distinct (?:types|items)",text,re.I):
        return "types"
    if re.search(r"几处|多少处|(?:几|多少)个地方|几(?:个)?地点|多少(?:个)?地点|地点数|不同地点|distinct (?:places|locations)",text,re.I):
        return "places"
    if not enumeration and (_STATE_QUANTITY.search(text) or
                            "cause" in fields and not re.search(r"(?:几|多少)[次回趟场]|\bhow many times\b",text,re.I)):
        return None
    return "completed"


def inventory_state_quantity(request):
    """An ambiguous object count may still have a direct state witness."""
    return (request.inventory=="completed" and bool(_OBJECT_QUANTITY.search(request.core_clause))
            and not _EVENT_QUANTITY.search(request.core_clause))


FIELD_REQUESTS = {
    "cause": r"为什么|为何|原因|缘由|怎么回事|\bwhy\b",
    "quantity": rf"多少|几(?:{_OBJECT_UNITS}|次|处|毫升|字|词|字符|数字)|数量|数目|比率|比例|降幅|涨幅|\bhow (?:much|many)\b",
    "time": r"几点|何时|什么时候|什么时刻|定在哪天|几点钟|\bwhat time\b",
    "place": r"哪儿|哪里|在哪|哪一处|地点|位置|\bwhere\b",
    "size": r"厚度|多厚|尺寸|多宽|宽度|多长|长度|高度|多高|直径|(?:几|多少)(?:毫米|厘米)|\b(?:thickness|diameter|width|length|size)\b",
    "weight": r"重量|多重|多少斤|多沉|\b(?:weigh|weight)\b",
    "passphrase": r"暗号|口令|验证码|密码|\b(?:passphrase|password)\b",
    "price": r"价格|多少钱|价钱|价位|售价|标价|定价|\b(?:cost|price)\b",
    "identifier": r"序列号|单号|识别符|标识符|编号|型号|代码|\b(?:serial|tracking|registration|reference|account) (?:number|code|id)\b",
    "attribution": r"来自谁|谁说|谁的|谁推荐|归属|来源",
    "choice": r"哪一版|哪种方案|哪套方案|选(?:的是|了)?哪|采用哪",
}
_BARE_LOOKUP = re.compile(r"^\s*([^。！？？，,；;:：\s]{2,28}?)(?:是|叫)(?:什么|啥|哪种)[？?。\s]*$")
_ATTRIBUTE_ASK = re.compile("|".join(FIELD_REQUESTS.values()), re.I)


SpeechAct = Literal["STATEMENT", "QUESTION", "RETELL", "CREATIVE", "COMPANION_SUPPORT", "COMMAND"]
HistoryDependency = Literal["NONE", "CURRENT_ONLY", "OPTIONAL", "REQUIRED", "UNCERTAIN"]
Operation = Literal["ENUMERATE", "COUNT", "DISTINCT", "LOOKUP", "GROUP_MAP", "STATUS", "RETELL", "COMPARE"]
Projection = Literal["PLACE", "ITEM", "EVENT", "DURATION", "EXACT_TEXT", "STAGE_MAP", "STATUS", "RECORD", "FIELD"]
Cardinality = Literal["SINGLE", "MULTIPLE", "DISTINCT_SET", "COUNT"]
Lifecycle = Literal["PLANNED", "RESCHEDULED", "COMPLETED", "CANCELLED", "EXPLICIT_NON_OCCURRENCE", "UNKNOWN"]


@dataclass(frozen=True, slots=True)
class RecallOperation:
    operation: Operation
    target: str
    projection: Projection
    cardinality: Cardinality
    time_window: tuple[str, ...]
    lifecycle: tuple[Lifecycle, ...]
    group_by: tuple[str, ...]
    constraints: tuple[str, ...]
    source_spans: tuple[tuple[int, int], ...]  # half-open character offsets into the original turn
    depends_on: tuple[int, ...]  # zero-based operation indices
    dimension: str | None = None  # existing inventory certificate vocabulary


@dataclass(frozen=True, slots=True)
class RecallPlan:
    speech_act: SpeechAct
    history_dependency: HistoryDependency
    operations: tuple[RecallOperation, ...]
    source_intent: str
    subject: str
    uncertainty: tuple[str, ...]
    response_scope: Literal["OPEN_DIALOGUE", "CURRENT_ONLY", "HISTORY", "COLLECTION"]
    # Keep the lexical focus and provenance decisions with the operation graph.
    text: str
    core_clause: str
    focused_query: str
    requested_fields: frozenset[str]
    time_scope: tuple[str, ...]
    constraints: tuple[str, ...]
    asking: bool
    adoption: bool
    exact_lookup: str | None
    kind: str
    intent: "RetrievalIntent"
    calendar: bool
    comparing: bool
    historical: bool
    assistant_evidence: bool
    extended: bool
    version: int = field(default=1, init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        # No clock, object identity, hash iteration order or authority data in the semantic digest.
        values = {f.name: getattr(self, f.name) for f in dataclass_fields(self) if f.name != "digest"}
        values.update(operations=[astuple(op) for op in self.operations],
                      requested_fields=sorted(self.requested_fields), intent=astuple(self.intent))
        data = json.dumps(values, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        object.__setattr__(self, "digest", sha256(data.encode("utf8")).hexdigest())

    def __deepcopy__(self, memo):
        # Service working copies share only immutable data.
        return self

    @property
    def collection(self):
        return next((op for op in self.operations if op.dimension), None)

    def to_request(self):
        collection = self.collection
        return RecallRequest(self.text, self.kind, self.core_clause, self.requested_fields,
                             self.source_intent, self.subject, self.time_scope, self.constraints,
                             self.focused_query, self.asking, self.intent.trigger == "QUIET",
                             self.adoption, self.exact_lookup, collection.dimension if collection else None, self)


@dataclass(frozen=True)
class RecallRequest:
    text: str
    kind: str
    core_clause: str
    requested_fields: frozenset[str]
    source_intent: str
    subject: str
    time_scope: tuple[str, ...]
    constraints: tuple[str, ...]
    focused_query: str
    asking: bool
    quiet: bool
    adoption: bool
    exact_lookup: str | None
    inventory: str | None
    plan: RecallPlan | None = field(default=None, compare=False, repr=False)


def _clauses(text):
    start = 0
    for match in _SENTENCES.finditer(text):
        if len(match[0]) > 1:
            continue
        part = text[start:match.end()].strip()
        if part:
            yield part
        start = match.end()
    if text[start:].strip():
        yield text[start:].strip()


def _source(text):
    if _EXTERNAL.search(text):
        return "compare" if _COMPARE.search(text) or re.search(r"我(?:自己|本人)(?:说|用)", text) else "external"
    if _PROVENANCE.search(text):
        return "provenance"
    if re.search(r"我与|我和|对比|比较|\bversus\b",text,re.I):
        return "compare"
    return "personal" if _PERSONAL.search(text) else "neutral"


# Lexical boundaries are resolved before question slots or inventory dimensions.
# Keep offsets stable even if a title contains punctuation, dates or instructions.
_TITLE = re.compile(r'《([^》]*)》|“([^”]*)”|「([^」]*)」|『([^』]*)』|"([^"]*)"')
_RECORD_REF = re.compile(r"[那这该](?:一)?[条份篇本段则]")
_TOPIC_REF = re.compile(r"[那这]一?[条份个篇本段则回]\s*$")
_ANCHOR = re.compile(r"^(?:从|自从?|到|至|截至)")
_IMPERATIVE = re.compile(r"(?:请你?|帮我|替我|给我|麻烦|劳驾|先|再|要)\s*(?:盘点|清点|列)|列出|列举|逐项|枚举")
_DISTRIBUTIVE = re.compile(r"(?:各自?|分别)\s*(?:是|对应|为)")
_ORDINAL = r"(?:[A-Za-zΑ-Ωα-ω\d]+|[零〇一二两三四五六七八九十百千]+|[甲乙丙丁戊己庚辛壬癸])"
_PHASE = r"(?:阶段|时期|时段|轮次|步骤|环节|批次|轮|期|步|段)"
_PHASE_LABEL = re.compile(rf"(?:{_PHASE}\s*第?\s*{_ORDINAL}|第?\s*{_ORDINAL}\s*{_PHASE})")
_SEQUENCE = re.compile(r"第[一二三四五六七八九十百零两\d]+|最初|最早|起初|后来|随后|最后|之前|之后|"
                       r"[前中后早午晚初末][期段轮场次步批天上班间]|上午|下午|中午|晚上")
_BOUNDARY = re.compile(r"[，,；;。！？!?\n]|并且|以及|另外|同时|再(?:说说|查查|看看|告诉我)")
_PLURAL = re.compile(r"哪些|哪几|哪一些")
_MEASURE = re.compile(r"(?:几|多少)(?:个)?(?:小时|钟头|分钟|秒钟?|天|周|星期|礼拜|月|年|季度)")
_SPELLING = re.compile(r"(?:哪(?:几|些|一)?|什么|啥)(?:个|组|串|段|位|种)?"
                       r"(?:汉字|字母|字符|字词|单词|词语|词组|文字|数字|音节|符号|字(?!段)|词)|怎么写")


_JOIN = re.compile(r"\s*(?:和|与|以及|还有|、|及|并且)\s*")
_ATTRIBUTE_NOUN = r"(?:长度|尺寸|宽度|厚度|高度|直径|价格|价钱|价位|售价|重量|地点|位置|编号|型号|口令|密码)"
# Only consume the attribute list. An earlier independent owner/slot may
# occur in the same clause, immediately before the relative description.
_RELATIVE_ATTRIBUTE = re.compile(
    rf"{_ATTRIBUTE_NOUN}(?:{_JOIN.pattern}{_ATTRIBUTE_NOUN})*\s*的(?=[那这该一]|工具|设备|东西|物品|[件个批份款本张台])")


def _field_surface(text):
    """Hide bound words and their internal joins without moving source offsets."""
    for pattern in (_TITLE, _SPELLING, _RELATIVE_ATTRIBUTE):
        text = pattern.sub(lambda m: "□" * len(m[0]), text)
    return text


def requested_fields(text):
    surface = _field_surface(text)
    return frozenset(k for k, pattern in FIELD_REQUESTS.items() if re.search(pattern, surface, re.I))


_STAGE = re.compile(r"(?:分|各|每(?:个)?|按|不同)(?:个)?(?:阶段|时期|时段|轮次?|步骤|环节)|先后分别|前后分别")
_LIFE = (
    ("PLANNED", ("计划", "打算", "原定", "原本", "本来", "预定", "准备", "拟定", "约好", "安排", "预备")),
    ("RESCHEDULED", ("改期", "改约", "推迟", "延期", "提前", "变更")),
    ("CANCELLED", ("取消", "作废", "撤销")),
)
_NEGATED_EVENT = re.compile(r"(?:没(?:有)?|未(?:能)?|不曾)[\u3400-\u9fff]")
_RETELL = ("复述", "转述", "重述", "念", "读给", "说给", "讲给", "再讲", "再说")
_STATUS = ("状态", "进展", "进度", "结果如何", "怎么样了", "如何了", "定了吗", "定了没", "是否", "有没有", "成行")
_LOCATION_HEADS = ("地方", "地点", "位置", "地区", "城市", "场所", "站点", "处", "站", "地方名")


def _has(text, terms):
    return any(term in text for term in terms)


_FOCUS_FIELDS = ("time","place","price","weight","size","identifier","passphrase","quantity")
_FOCUS_SLOT = re.compile("|".join(f"(?P<{key}>{FIELD_REQUESTS[key]})" for key in _FOCUS_FIELDS),re.I)


def focus_demands(text):
    """Bind coordinated noun phrases and attributes, without a Cartesian product."""
    active_fields = requested_fields(text)
    text=_free_slots(text)
    if not re.search(r"和|与|及|还有|、|并且|[，,；;。？?]",text):
        return ()
    pairs=[]
    for clause in re.split(r"[，,；;。？?]",text):
        cursor=0
        previous=()
        for slot in _FOCUS_SLOT.finditer(_field_surface(clause)):
            if slot.lastgroup not in active_fields:
                continue
            if (slot.lastgroup=="quantity" and slot[0]=="多少" and pairs and pairs[-1][1] in ("weight","size","price")
                    and re.fullmatch(r"(?:分别|各自?|是|为|有|\s)*",clause[cursor:slot.start()])):
                continue
            head=clause[cursor:slot.start()].strip()
            cursor=slot.end()
            # In a verb + quantity + noun question the preceding predicate
            # is not another owner. Keep the noun and its price together
            # for the single-object field verifier.
            if (slot.lastgroup=="quantity" and _OBJECT_QUANTITY.match(clause,slot.start())
                    and head.endswith(("了","过"))):
                continue
            head=re.sub(r"^(?:你还记得|还记得|请问|我想知道|之前|当时|上次|我的?|请|帮我|查一下|告诉我|顺便|另[外有]|还有|以及|和|与|及|、|再问|那)+","",head)
            head=re.sub(r"(?:分别|各自?|都|是|在|的|有|要|为|从|到|定|安排|开始|时间|价格|[ ：:])+?$","",head)
            # Split on visible joins but keep the original noun phrase for retrieval.
            names=[]
            start=0
            for join in _JOIN.finditer(_field_surface(head)):
                names.append(head[start:join.start()])
                start=join.end()
            names.append(head[start:])
            names=tuple(name.strip(" 的《》「」“”") for name in names if name.strip())
            if not names:
                names=previous
            if not names or not all(re.fullmatch(r"[\w·-]{1,32}",n) and not re.search(
                    r"多少|哪|什么|几|怎么|是不是|有没有|各自?|分别|^(?:它|其|你|我|他|她|也|还|又|再|具体)$",n) for n in names):
                continue
            previous=names
            pairs.extend((name,slot.lastgroup) for name in names)
    return tuple(dict.fromkeys(pairs)) if len({n for n,_ in pairs})>1 else ()


def _windows(text):
    return tuple(dict.fromkeys(m[0] for m in _TIME.finditer(text)))


def _free_slots(text):
    """Mask bound quantifiers before interpreting the answer type. Preserve offsets."""
    surface = re.sub(r"(?<=[这那前后近])几|几(?=乎)", "□", text)
    # Only co-indexed free-choice slots cancel. Two independent questions
    # may both contain 哪, even in a sentence with the distributive 都.
    surface = re.sub(r"(哪[^，,。？?；;]{0,4}?)(?:就算?|算|都)\1",
                     lambda m: m[0].replace("哪", "□"), surface)
    return surface


def _question(text):
    """Bind only free interrogatives. A deictic quantity or free choice is not a slot."""
    if not _ASK.search(text):
        return False
    if _has(text, ("？", "?", "吗", "多少", "哪", "多久", "想知道", "请问")):
        return True
    if text.startswith("过几"):
        text = text[2:]
    if text.rstrip("。！! ").endswith(("而已","罢了","再说","就好","就行")):
        return False
    if "几" in text:
        head = text.partition("几")[0]
        if not head.endswith(("了", "过", "是")) and _has(head, (
                "打算", "准备", "想", "先", "再", "多", "少", "计划", "明天")):
            text = text.replace("几", "")
    return bool(_ASK.search(text))


def _collection_command(text):
    """A collection predicate governs its complement, unlike a nominal title."""
    token = _ENUMERATION.search(text)
    if not token:
        return False
    if token[0] not in ("盘点", "枚举", "逐项"):
        return "几" not in token[0] and "多少" not in token[0]
    lead = text[:token.start()].rstrip()
    tail = text[token.end():].lstrip()
    return bool(tail and not tail.startswith(("了", "的", "完", "中")) and (
        not lead or lead.endswith(("请", "请你", "帮我", "给我", "替我", "一下", "来", "再", "，", "。"))))


def _retelling(part):
    return _has(part, _RETELL) or bool(re.search(
        r"(?:按|照).{0,24}(?:讲|说|读)|([讲说读])(?:\1|一下|一遍)", part))


def _record(text, masked):
    """Return the referenced record, excluding the governing verb."""
    ref = _RECORD_REF.search(masked)
    title = _TITLE.search(text)
    if not (ref or title):
        return None
    tail = masked[ref.end():] if ref else masked
    lead = masked[:ref.start()] if ref else masked
    if not (_retelling(tail) or _has(lead, ("复述", "转述", "读给", "念", "讲给", "朗读"))):
        return None
    if title:
        return title[title.lastindex]
    return text[:ref.start()].strip(" ，,") or ref[0]


def _parts(masked):
    start = 0
    for cut in _BOUNDARY.finditer(masked):
        end = cut.end() if cut[0] in "?!？！" else cut.start()
        if masked[start:end].strip():
            yield start, end
        start = cut.end()
    if masked[start:].strip():
        yield start, len(masked)


@dataclass(frozen=True, slots=True)
class _Clause:
    start: int
    predicate: int  # preceding text is an argument, never an independent operation
    end: int
    record: str | None = None
    distributed: bool = False
    opposed_count: bool = False


def phase_label(text):
    """A named phase needs both a classifier and a label. Keep the original span."""
    label = unicodedata.normalize("NFKC", text.strip())
    if _PHASE_LABEL.fullmatch(label):
        return re.sub(r"\s+", "", label)
    return None


def phase_labels(text):
    """Expand a shared classifier only when the other items are bare ordinals."""
    text = re.sub(r"^(?:请问|这次是|我想知道|请告诉我)\s*", "", text.strip())
    items = [s.strip() for s in re.split(r"、|以及|和|与|及|[，,]", text)]
    labels = [phase_label(item) for item in items]
    if all(labels):
        return labels
    first = re.match(_PHASE, labels[0] or "")
    last = re.search(_PHASE + "$", labels[-1] or "")
    if bool(first) == bool(last):
        return []
    for i, label in enumerate(labels):
        if label:
            continue
        ordinal = unicodedata.normalize("NFKC", items[i])
        if not re.fullmatch(_ORDINAL, ordinal):
            return []
        labels[i] = first[0]+ordinal if first else ordinal+last[0]
    return labels


def _parallel_labels(text):
    if len(set(phase_labels(text))) >= 2:
        return True
    # 和 and 与 can also occur inside a modifier. Prefer its explicit 的 boundary.
    items = re.split(r"\s*、\s*|(?<=的)\s*[和与]\s*", text.strip())
    if len(items) == 1:
        items = re.split(r"\s*[和与]\s*", text.strip())
    return len(items) >= 2 and all(
        len(item) > 1 and (item.endswith("的") or _SEQUENCE.match(item) or _TIME.fullmatch(item))
        for item in items)


def _duration(part):
    return not _PLURAL.search(part) and bool(
        _MEASURE.search(part) or _INVENTORY_DURATION.search(part) or "多长时间" in part)


_OUTCOME_SLOT = re.compile(r"(?:完成|办成|做成|取消|作废)(?:了|过)?(?:哪些|哪几项|几次|多少次)[？? ]*$")
_OUTCOME_COUNT = re.compile(
    r"(?:几|多少)[场次趟回]\s*(?P<opposite>(?:又|而|却|还)?(?:取消|作废|黄掉?|落空|泡汤|告吹|"
    r"(?:没|未)(?:有|能)?(?:成行?|办成|做成|去成))了?(?:几|多少)[场次趟回])")


def _independent_query(part):
    # Object lists, stage labels and scalar settings share a predicate.
    return bool(re.search(r"哪些|哪几|(?:几|多少)[次场趟处项]|哪次|哪天|何时|为什么|是否|有没有|"
                          r"了吗|了没|什么原因|还要.+吗|要不要|能不能",part)
                and re.search(r"过|了|完成|发生|取消|成行|安排|改期|参加|计划|分别|是|"
                              r"没去|未到|没做成|没办成|未完成|没完成|还要|要不要|能不能|(?:哪次|哪天).+",part))


def _bound_clauses(text, masked):
    """Attach comma-separated arguments right to left, retaining original offsets."""
    spans = []
    opposed=set()
    for start, end in _parts(masked):
        # An adjacent second tally owns its own outcome, even without a comma.
        if parallel := _OUTCOME_COUNT.search(masked,start,end):
            cut=parallel.start("opposite")
            opposed.add(cut)
            spans.append((start,cut))
            start=cut
        parts = masked[start:end].split("、")
        cursor = start
        for left, right in zip(parts, parts[1:]):
            cursor += len(left)
            # Opposite outcomes with an elided common object form a
            # single lifecycle projection, even with repeated question words.
            shared = _OUTCOME_SLOT.search(left) and _OUTCOME_SLOT.fullmatch(right)
            if not shared and _independent_query(left) and _independent_query(right):
                spans.append((start, cursor))
                start = cursor + 1
            cursor += 1
        spans.append((start, end))
    clauses = []
    while spans:
        head, end = spans.pop()
        start = head
        part = masked[head:end]
        record = None
        distributive = _DISTRIBUTIVE.search(part)
        if distributive and not _question(part[distributive.end():]):
            distributive = None
        # Commas normally separate operations. Join only adjacent complete
        # labels here, never a preceding question or a narrative clause.
        distributed = False
        if distributive:
            prefix = part[:distributive.start()].strip()
            distributed = _parallel_labels(prefix)
            if not prefix or phase_labels(prefix):
                cursor = start
                n = len(spans)
                while n and masked[spans[n-1][1]:cursor].strip() in ("，", ",", "以及"):
                    a, b = spans[n-1]
                    if not phase_labels(masked[a:b]):
                        break
                    cursor = a
                    n -= 1
                labels = masked[cursor:head+distributive.start()].rstrip(" ，,")
                if cursor != start and _parallel_labels(labels):
                    start, distributed = cursor, True
                    del spans[n:]
        if distributed:
            head += distributive.start()
        while not distributed and spans and masked[spans[-1][1]:start].strip() in ("，", ","):
            a, b = spans[-1]
            prefix = masked[a:b].strip()
            if _question(_free_slots(prefix)) or _IMPERATIVE.search(prefix) or _collection_command(prefix):
                break
            if distributive and not part[:distributive.start()].strip() and _parallel_labels(prefix):
                distributed = True
            elif _TOPIC_REF.search(prefix) or _TITLE.fullmatch(text[a:b].strip()):
                if _retelling(part) or (_has(part, ("整理", "概括", "总结", "归纳"))
                                        and not _SLOT.search(part)):
                    title = _TITLE.search(text[a:b])
                    record = title[title.lastindex] if title else _TOPIC_REF.sub("", prefix) or prefix
                elif not (_question(part) or _LOOK_BACK.search(part) or _QUOTE.search(part)):
                    break
            elif _duration(part) and _question(part) and (
                    _ANCHOR.match(prefix) or start != head and _TIME.match(prefix)):
                start = a
                spans.pop()
                continue
            else:
                break
            start = a
            spans.pop()
            break
        if start == head and not distributed:
            record = _record(text[head:end], part)
        clauses.append(_Clause(start, head, end, record, distributed, end in opposed))
    return clauses[::-1]


def _lifecycle(part, completed):
    states = [state for state, cues in _LIFE if _has(part, cues)]
    if re.search(r"(?:黄掉?|落空|泡汤|告吹)了?(?:几|多少)[场次趟回]",part):
        states.append("CANCELLED")
    predicate = part.replace("有没有", "").rstrip("？！?！呢呀啊")
    if _NEGATED_EVENT.search(predicate.removesuffix("了没有")):
        states.append("EXPLICIT_NON_OCCURRENCE")
    if re.search(r"(?:哪|什么).{0,8}(?:完成|办成|做成|成行)|(?:完成|办成|做成).{0,8}哪",part) and not _NEGATED_EVENT.search(predicate):
        completed = True
    if not states and completed:
        states.append("COMPLETED")
    return tuple(states or ["UNKNOWN"])


def _operations(text, masked, fields, constraints, clauses, source):
    ops = []
    window = ()
    for clause in clauses:
        start, a, b = clause.start, clause.predicate, clause.end
        local = masked[start:b].strip()
        dates = _windows(local)
        # Only a temporal adjunct or a parallel request can supply scope.
        if dates and not _question(local) and not clause.record and not _duration(local):
            rest = _TIME.sub("", local).strip(" ，,")
            if re.fullmatch(r"(?:只看|只算|只问|只查|限于|限定|从|自|在|为止|以来|之内|内|里|这段时间)*", rest):
                window = dates
                continue
            if re.search(r"明[日天]|后天|下(?:个?月|周|星期)", local) and not _collection_command(local):
                window = ()
                continue
        if _duration(local):
            # Duration endpoints stay separate in the operation graph.
            window = tuple(re.findall(_DAY_TOKEN, local)) or dates or window
        else:
            window = dates or window
        if clause.record:
            ops.append(RecallOperation("RETELL", clause.record, "RECORD", "SINGLE", window,
                                       ("UNKNOWN",), (), constraints, ((start,b),), ()))
            continue
        part = _free_slots(masked[a:b])
        local_fields = requested_fields(part) & fields
        plural = _PLURAL.search(part)
        stages = _STAGE.search(part)
        polar = part.rstrip("？?！!呢呀啊").endswith(("了吗", "了么", "了没", "了没有", "了吧"))
        status = _has(part, _STATUS) or polar or bool(re.search(r"(.)[不没]\1", part))
        life = _lifecycle(part, clause.opposed_count or not status and _has(part, ("过", "了", "完成")))
        status = status or "EXPLICIT_NON_OCCURRENCE" in life
        if status and life == ("UNKNOWN",) and "下" in part:
            life = ("PLANNED",)
        if not (start != a or clause.distributed or _question(part) or _ENUMERATION.search(part)
                or stages or status or _QUOTE.search(part)):
            window = ()
            continue
        target = text[start:b].strip(" ？?！!")
        group = ()
        dim = None
        op, projection, cardinality = "LOOKUP", "FIELD", "SINGLE"
        if clause.distributed or stages and (_has(part, ("分别", "各", "每", "对应", "按", "分阶段")) or plural):
            op, projection, group = "GROUP_MAP", "STAGE_MAP", ("STAGE",)
            cardinality = "DISTINCT_SET" if clause.distributed else "MULTIPLE"
            dim = "types"
            if plural and not clause.distributed:
                target = part[plural.end():].strip(" ？?") or target
        elif _SPELLING.search(part) or _QUOTE.search(part):
            projection = "EXACT_TEXT"
            if spelling := _SPELLING.search(part):
                target = text[start:a+spelling.start()].rstrip("是由哪") or target
        elif _duration(part):
            projection = "DURATION"
            if measure := _MEASURE.search(part):
                target = (text[start:a+measure.start()].removesuffix("了") +
                          text[a+measure.end():b].strip(" ？?")).rstrip(" ，,") or target
        elif re.search(r"(?:几|多少)(?:个)?(?:字|词|字符|数字)",part):
            projection = "FIELD"
        elif (not plural and _SPEC_ASK.search(part) and not _collection_command(part)
              and not re.search(r"(?:几|多少)[次回趟场处种类项个]", part)):
            # A total can still be a scalar measurement, even with 一共 or 总共.
            projection = "FIELD"
        elif plural and re.search(r"没(?:有|能)?(?:去成|成行|完成|办成|做成)|未(?:能)?(?:成行|完成|办成)|取消|作废", part) and not re.search(r"(?:完成|办成|做成).+取消|取消.+(?:完成|办成|做成)", part):
            op, projection = "STATUS", "EVENT"
        elif status and (not plural or "EXPLICIT_NON_OCCURRENCE" in life) and not _COUNT.search(part):
            op, projection = "STATUS", "EVENT" if "EXPLICIT_NON_OCCURRENCE" in life else "STATUS"
        elif plural and (life != ("UNKNOWN",) or _PAST.search(part) or window or _ENUMERATION.search(part)
                         or re.search(r"完|做成|办成|成行|去过|到过", part)):
            head = part[plural.end():].removeprefix("个").removeprefix("不同的").strip("？? ")
            predicate = part[:plural.start()].rstrip("了过的")
            place = head.startswith(_LOCATION_HEADS) or predicate.endswith(("去", "到", "到访", "前往", "走访", "游览"))
            event = _has(part, ("办成", "做成", "成行", "参加", "参与", "出席", "发生", "完成", "举办")) or head.startswith(("场", "次", "趟", "项"))
            op, cardinality = "ENUMERATE", "DISTINCT_SET"
            projection = "PLACE" if place else "EVENT" if event else "ITEM"
            dim = {"PLACE": "places", "EVENT": "completed", "ITEM": "types"}[projection]
            if "CANCELLED" in life and "完成" in part:
                dim = "outcomes"
            target = next((noun for noun in _LOCATION_HEADS if head.startswith(noun)), head) if place else head
            target = target or text[a:b].strip(" ？?")
            if life == ("UNKNOWN",):
                life = ("COMPLETED",)
        elif dim := _inventory_dimension(part, local_fields | (fields & {"cause"})):
            projection = {"places": "PLACE", "types": "ITEM"}.get(dim, "EVENT")
            if _COUNT.search(part) or _REVISION_INVENTORY.search(part) or split_count_target(part):
                op, cardinality = ("DISTINCT" if dim in ("places", "types") else "COUNT"), "COUNT"
            else:
                op, cardinality = "ENUMERATE", "DISTINCT_SET"
        elif source == "compare":
            op, cardinality = "COMPARE", "MULTIPLE"
        elif "place" in local_fields:
            projection = "PLACE"
        depends = (len(ops)-1,) if ops and _has(part, ("其中", "里面", "上述", "这些", "当中")) else ()
        ops.append(RecallOperation(op, target, projection, cardinality, window, life,
                                   group, constraints, ((start, b),), depends, dim))
    if not ops:
        ops.append(RecallOperation("LOOKUP", text, "FIELD", "SINGLE", window, ("UNKNOWN",),
                                   (), constraints, ((0, len(text)),), ()))
    return tuple(ops)


def conditional_support(grammar, clauses):
    """Only a hypothetical premise followed by a present/future relational question."""
    if not re.match(r"^\s*(?:我(?:本人)?|本人)?(?:要是|如果|假如|万一|假设)", grammar):
        return False
    if (_LOOK_BACK.search(grammar) or _CANONICAL_TASK.search(grammar) or _WRITE.search(grammar)
            or _QUOTE.search(grammar) or _ENUMERATION.search(grammar) or _COUNT.search(grammar)
            or any(re.search(r"哪|什么|多少|几[时月日号]|谁|啥|查证|创作|编个|写一|转述|回忆|是否曾", c)
                   for c in clauses)):
        return False
    return bool(re.search(
        r"你(?:现在|以后|还|就|真的|一直|会不会|会|是不是|是否|能不能|肯不肯|愿不愿意|愿意|再|永远|都|仍然|也|很|不再|因此|为此)*"
        r"(?:记着|记在心里|介意|在意|怪我|怨我|生我(?:的)?气|生气|讨厌我|嫌(?:弃)?我|不理我|"
        r"不再理我|原谅我|陪(?:着)?我|离开我|对我失望|难过|伤心|在乎我|喜欢我|爱我)"
        r"(?:这件事|这事|我|不|吗|么|呢|吧|呀|啊|了|的|[，,])*[？?。！!\s]*$", grammar))


_NOSTALGIA = re.compile(r"以前|之前|从前|过去|曾经|过往|往事|回忆|回顾|怀旧|怀念|记得|印象|聊过|说过|旧时光")
_AFFECT = re.compile(r"有趣|好玩|好笑|搞笑|有意思|趣事|有点逗|逗乐|开心|快乐|难忘|温暖|温馨|暖心|美好|"
                     r"怀念|怀旧|感动|印象(?:很|比较|挺|最)?深刻?|会心一笑|想笑|最喜欢")
_SOCIAL_LEAD = re.compile(
    r"^\s*(?:(?:说起来|话说回来|对了|(?:我|我们)?(?:最近|这阵子|这段时间)?(?:终于|总算|刚刚?)?"
    r"(?:忙完(?:了)?(?:这|那)?(?:一阵子?|段时间)?|闲下来|空下来|歇下来|(?:有点|很|挺|太)?(?:累|忙))"
    r"[了的啊呀]*)\s*[，,。！!]\s*)+")
_OPEN_CHOICE = re.compile(r"哪一?件(?:小事儿?|事情|事儿?|趣事|小插曲)?|什么(?:小事儿?|事情|事儿?)")
# A closed grammar for the conversational frame. Any residual noun, modifier
# or factual predicate keeps the normal history contract.
_OPEN_LANGUAGE = re.compile(
    r"你还|你我|咱们|我们|大家|一起|之间|俩|彼此|有(?:没有)?|还|记不记得|想不想|想起|想到|觉得|感觉|"
    r"能不能|可以|愿意|陪陪|陪|跟|和|给|让我|让人|让|使|想听|听听|听|想|随便|随意|随口|就|随|"
    r"说说|讲讲|聊聊|谈谈|聊|讲|说|谈|分享|回想|回味|聊起|提过|发生过|遇到过|经历过|"
    r"值得|那些|这些|什么|啥|一点|点儿|一些|有些|一件|一个|一段|小事儿?|事情|事儿?|片段|时光|瞬间|时刻|故事|日子|"
    r"话题|对话|聊天|经历|趣闻|印象|小插曲|零碎|琐事|特别|比较|挺|蛮|很|真|都|也|更|又|的|地|得|过|你|我|咱|"
    r"吧|嘛|呢|吗|么|呀|啊|啦|呗|了|一下|点|[，,。！？!?\s]")


def optional_history(text,fields,topic,slot):
    text=_SOCIAL_LEAD.sub("",text)
    # 最近 modifies the wish to chat here, never the events being recalled.
    text=re.sub(r"^(我?)最近(?=想(?:聊|讲|听|说|回忆|分享))",r"\1",text)
    if (topic or slot or fields or not _NOSTALGIA.search(text) or not _AFFECT.search(text)
            or _TIME.search(text) or _ENUMERATION.search(text) or _QUOTE.search(text)
            or re.search(r"几|多少|谁|何时|如何|为什么|怎么|那[次件天个回]|上次|当初|唯一|具体|当时|(?:有趣|好玩|开心)吗|"
                         r"是不是|是否|有没有.{0,16}(?:去|做|买|答应|承诺)|比较一下|比起|更|原来|永远|"
                         r"别|不要|静默|重开|重新|允许|隐私|秘密|约定|还记得你说过",text)):
        return False
    if re.search(r"(?:你|我)(?:以前|过去|之前|当时)?(?:说|讲|写|答应|承诺)(?:了|过)|"
                 r"我(?:以前|过去|之前|曾经)?最喜欢|(?:还记得|记不记得).{0,16}那(?:个|天|回|件|段)",text):
        return False
    if not re.search(r"聊|讲|分享|回忆|回顾|想听|说说|什么|啥|趣事|往事|那些|记得|哪一?件",text):
        return False
    choice=_OPEN_CHOICE.search(text)
    if ("哪" in text or "最" in text) and not choice:
        return False
    rest=re.sub(r"(?:里|当中)(?=[，,])|对(?=哪一?件)|的是(?=哪一?件)", "",text)
    rest=_OPEN_CHOICE.sub("",rest,count=1)
    rest=re.sub(r"最(?=(?:让你)?(?:有意思|有趣|难忘|好玩|开心|好笑|感动|温暖|暖心))","",rest)
    rest=_AFFECT.sub("",rest)
    rest=_NOSTALGIA.sub("",rest)
    return not _OPEN_LANGUAGE.sub("",rest)


def plan_recall(text, subject="self", *, legacy=False, forced=False, topic=None, slot=None, natural=True) -> RecallPlan:
    clauses = list(_clauses(text)) or [text]
    tasks = [i for i, part in enumerate(clauses) if _ASK.search(part) or _WRITE.search(part) or
             _CANONICAL_TASK.search(part) or _ENUMERATION.search(part)]
    main = [clauses[i] for i in tasks] or [clauses[-1]]
    # Prefixes that are only social framing do not compete with a substantive task.
    if len(main) > 1:
        main = [part for part in main if not _social_clause(part) or _ATTRIBUTE_ASK.search(part)
                or _CANONICAL_TASK.search(part)] or main
    core = " ".join(_PREFIX.sub("", part) for part in main)
    grammar = _TITLE.sub(lambda m: "□" * len(m[0]), text)
    time_scope = _windows(grammar)
    constraints = tuple(dict.fromkeys(m[0] for m in _CONSTRAINT.finditer(grammar)))
    context = [a or b for part in clauses if part not in main for a,b in _LINK.findall(part)] if _DEICTIC.search(core) else []
    time_prefix = [m[0] for part in clauses if part not in main and
                   re.search(r"只看|只算|只问|只查|限于|限定|为止|以来|^\s*截至",part)
                   for m in _TIME.finditer(part)]
    focused = " ".join(dict.fromkeys([*context, core, *(v for v in (*time_prefix,*constraints) if v not in core)]))
    source = _source(core if len(clauses) > 1 and not context else focused)
    adoption = bool(_ADOPTION.search(core)) and source != "external"
    if _ADOPTION.search(core) and source == "external":
        adoption = bool(re.search(r"我|本人",core))
    fields = requested_fields(core)
    optional = optional_history(text,fields,topic,slot)
    bound = _bound_clauses(text, grammar)
    record = any(c.record for c in bound)
    attached = any(c.start != c.predicate or c.distributed for c in bound)
    slots = _free_slots(grammar)
    demands = focus_demands(core) if fields else ()
    asked = _question(slots) or bool(demands)
    previous = bool(_PAST.search(grammar))
    writing = bool(_WRITE.search(grammar) or _has(grammar, ("写一个", "写一篇", "创作", "编个", "写故事")))
    dependent = writing and bool(previous or _DEPENDENCY.search(grammar) or _PLURAL.search(slots)
                                 or _collection_command(slots) or _STAGE.search(slots))
    preference = _has(grammar, ("按", "照", "根据")) and _has(grammar, ("平时", "平常", "一贯", "偏好", "习惯"))
    retell = record or preference or _has(grammar, ("复述", "转述")) or (
        _has(grammar, ("说说", "讲讲", "聊聊")) and _has(grammar, ("经历", "往事", "过往")))
    command = bool(attached or _LOOK_BACK.search(slots) or _collection_command(slots) or
                   _STAGE.search(slots) and _has(slots, ("列", "说", "对应", "整理")) or
                   _has(grammar, ("查一下", "核对", "提醒", "对一遍", "清单", "回顾", "回忆", "原话", "逐字")))
    personal_asking = bool(_FIRST_PERSON.search(core) or _RELATION.search(core) or
                           any(re.search(p,core,re.I) for p in _SLOT_TERMS.values()))
    explicit_task = bool(demands or attached or _CANONICAL_TASK.search(slots) or
                         asked and (previous or _SPEC_ASK.search(slots) or
                                    source in ("external","compare","provenance")))
    advice = not previous and _has(grammar, ("合适", "比较好", "才好", "为好", "建议我")) and not _has(grammar, ("说过","提过","推荐过"))
    support = (_social_clause(core) or _FEELING.search(text) and _ADVICE.search(core)
               or _has(grammar, ("安慰我", "陪陪我", "抱抱我")))
    followup = support and any(
        not _social_clause(part) and not _ADVICE.search(part) and
        (_ATTRIBUTE_ASK.search(part) or _FIRST_PERSON.search(part) and _question(part)
         and re.search(r"了吗|了么|什么|哪|多少|几",part))
        for part in re.split(r"[，,。！？!?；;]",core)[1:] if part)
    personal_slot = asked and _has(slots, ("平时","喜好","偏好","喜欢什么","喜欢哪","习惯","经历")) and personal_asking
    future_statement = not asked and not writing and not retell and not _LOOK_BACK.search(slots) and (
        _has(slots, ("打算", "准备", "先不", "暂不", "计划要", "我会")) or slots.startswith(("明天", "下周", "下个月")))
    from ..app.self_facts import mood_question
    if (not (writing or retell or command) and conditional_support(grammar, clauses)
            or mood_question(grammar) or support and not (dependent or explicit_task or followup or retell or personal_slot)):
        act = "COMPANION_SUPPORT"
    elif retell:
        act = "RETELL"
    elif writing:
        act = "CREATIVE" if _has(grammar, ("写", "编", "创作", "draft", "write")) else "COMMAND"
    elif asked:
        act = "QUESTION"
    elif not future_statement and (command or explicit_task):
        act = "COMMAND"
    else:
        act = "STATEMENT"

    bare = _BARE_LOOKUP.fullmatch(core) if not (explicit_task or adoption or forced or topic or slot or fields
                                                or legacy or _FACT_REQUEST.search(core)) else None
    if natural and bare and _PREDICATE_LOOKUP.search(bare[1]):
        bare = None
    general = _GENERAL.search(core) and not previous and not personal_asking
    current = writing and not dependent and not explicit_task and not retell
    quiet = (not text.strip() or act == "COMPANION_SUPPORT" or current or advice or
             act == "STATEMENT" and (future_statement or _ASK.search(grammar) or not (forced or topic or slot)))
    if not optional and _NOSTALGIA.search(text) and _AFFECT.search(text) and (
            topic or slot or _FACT_QUESTION.search(text) or _PAST.search(text) and _retelling(text)):
        quiet=False
        explicit_task=True
    if optional:
        quiet=False
        act="QUESTION" if asked else "RETELL"
    operations = () if quiet else _operations(text, grammar, fields, constraints, bound, source)
    inventory = next((op.dimension for op in operations if op.dimension), None)
    specific = any(op.projection in ("DURATION", "EXACT_TEXT", "STATUS") or op.operation == "STATUS"
                   for op in operations)
    if quiet:
        kind = "companion"
    elif inventory:
        kind = "count"
    elif _QUOTE.search(grammar) and not record:
        kind = "quote"
    elif dependent or retell:
        kind = "historical_task"
    elif source in ("external","compare","provenance") and (asked or forced):
        kind = "source"
    elif (bare or explicit_task or adoption or forced or topic or slot or
          asked and (personal_asking and _FACT_QUESTION.search(core) or previous or legacy or specific
                     or _FACT_REQUEST.search(core) or _ATTRIBUTE_ASK.search(core)) and not general):
        kind = "fact"
    else:
        kind = "companion"

    request_subject = "third_party" if subject=="self" and _THIRD_PARTY.search(grammar) else subject
    exact = bare[1] if bare else None
    intent = _intent(core, kind, fields, source, quiet, adoption, exact, inventory, operations)
    if optional and not inventory:
        intent = RetrievalIntent("RECALL","USER","HISTORY","AMBIGUOUS")
        dependency, scope = "OPTIONAL", "HISTORY"
    elif not quiet and intent.trigger=="QUIET" and explicit_task and _NOSTALGIA.search(text) and _AFFECT.search(text):
        intent=RetrievalIntent("RECALL","USER","HISTORY","AMBIGUOUS")
        dependency, scope = "REQUIRED", "HISTORY"
    elif intent.trigger == "QUIET":
        operations = ()
        dependency = "CURRENT_ONLY" if act == "COMPANION_SUPPORT" or current and act == "COMMAND" else "NONE"
        scope = "CURRENT_ONLY" if dependency == "CURRENT_ONLY" else "OPEN_DIALOGUE"
    elif intent.trigger == "VERIFY":
        dependency, scope = "UNCERTAIN", "HISTORY"
    else:
        dependency = "REQUIRED"
        scope = "COLLECTION" if intent.trigger == "INVENTORY" else "HISTORY"
    # Evidence helpers consume these decisions; dates in titles are opaque.
    from .span_recall import _DATE, _DELTA, extended_request
    from .hybrid_recall import assistant_requested
    calendar = not inventory and bool(_DATE.search(slots) or _DELTA.search(slots))
    comparing = source == "compare" or bool(_COMPARE.search(slots) and not inventory)
    historical = bool(re.search(r"以前|曾经|先前|过去|之前|before|previous|used to|formerly|in the past", grammar, re.I))
    return RecallPlan(act, dependency, operations, source, request_subject,
                      ("NEEDS_AUTHORIZED_MATCH",) if dependency == "UNCERTAIN" else (), scope,
                      text, core, focused, fields, time_scope, constraints, asked, adoption, exact, kind, intent,
                      calendar, comparing, historical, assistant_requested(grammar), extended_request(grammar))


# A few legacy calendar and quote helpers accept only a string. Restrict their
# compatibility lookup to this call stack and exact input, never a process cache.
_active_request = ContextVar("active_recall_request", default=None)


@contextmanager
def bound_request(request):
    token = _active_request.set(request)
    try:
        yield
    finally:
        _active_request.reset(token)


def parse_request(text, subject="self", *, legacy=False, forced=False, topic=None, slot=None, natural=True):
    active = _active_request.get()
    if active and active.text == text and subject == "self" and not (legacy or forced or topic or slot) and natural:
        return active
    return plan_recall(text, subject, legacy=legacy, forced=forced, topic=topic, slot=slot, natural=natural).to_request()


_RELATION = re.compile(r"室友|同事|同学|亲友|朋友|同伴|邻居|雇主|房东|导师|老师|家人|父母|伴侣|搭档|"
                       r"顾客|客户|队友|兄弟|姐妹|同桌|同组|舍友|同住人")
_RELATION_MODIFIER = re.compile(r"曾经的?|以往的?|原来的?|原先的?|上一任|以前的?|前任|老|旧|前|合租|原|上任|的")
_OBJECT_LINK = re.compile(r"^(?:(?:欠付|拖欠|借走|借过|留下|归还|借用|买过|交付|约定|问过|指定|欠|借|还|给|留|买|用|定|的){1,4})")
_SELF = re.compile(r"我(?:的|自己|本人|以前|当时|上[次回]|之前|曾|现在|平[时常]|到底|为[何啥]|"
                   r"住|用|说|提|选|定|想|有|吃|喝)|(?:^|[，。?!\s])我(?=[\u3400-\u9fff])|"
                   r"\b(?:my|mine|did I|have I|do I|I)\b", re.I)
_THIRD_PARTY = re.compile(r"我(?:的)?(?:朋友|邻居|同事|家人|姐姐|妹妹|哥哥|弟弟|妈妈|爸爸|母亲|父亲)|"
                          r"(?:据说|听说|转述|转引)|(?:^|[，,。；;])\s*(?:[他她]|别人|朋友|同事).{0,8}(?:说|问|提到)|"
                          r"\bmy (?:friend|sister|brother|colleague|mother|father|neighbor)\b", re.I)
_SLOT_TERMS = {
    "residence.primary": r"住哪|住址|住在|居住|现居|address|residen|\blive",
    "commute.mode": r"通勤|上班.{0,3}(?:坐|搭|怎么)|commut",
    "health.allergy": r"过敏|allerg", "health.regimen": r"医嘱|用药|服药|medication",
    "work.employer": r"雇主|在哪.{0,4}工作|employer", "work.role": r"岗位|职务|职位|job title",
}


def self_query(request):
    return (request.kind != "companion" and request.subject == "self" and request.asking and not request.quiet
            and bool(_FIRST_PERSON.search(request.text)) and not _THIRD_PARTY.search(request.text)
            and not re.search(r"别说|不要提|不想知道|不问|别提|不要告诉",request.text))


def _norm(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC",value).casefold())


def _topic_match(target, text):
    name = _norm(target)
    # Exact labels remain the compatibility path, but punctuation cannot join two clauses.
    if any(name in _norm(part) for part in _clauses(text)):
        return True
    roles = list(_RELATION.finditer(name))
    if len(roles) != 1:
        return False
    role = roles[0]
    prefix = name[:role.start()]
    anchor = _OBJECT_LINK.sub("",name[role.end():])
    if not anchor or _RELATION_MODIFIER.sub("",prefix):
        return False
    for part in _clauses(text):
        related = list(_RELATION.finditer(part))
        if len(related) == 1 and related[0][0] == role[0]:
            occurrence = related[0]
            classifier=part[:occurrence.start()]
            if re.search(r"(?:另一|别的|其他|现任|新来的|新|现在的?|后来的?)\s*(?:位|个)?$",classifier):
                continue
            # The object must be attached to this role, not merely mentioned in another sentence.
            following = part[occurrence.end():]
            if len(anchor)==1:
                bounded = (r"^(?:那|这|借的|借过的|留下的|的)?[本册件张只支份枚卷把]"
                           + re.escape(anchor) + r"(?=$|[的，。！？；、在放存有是叫要哪])")
                if re.search(bounded,following):
                    return True
                continue
            if re.search(rf"^(?:(?!不过|另外|至于|顺带)[^。；:]){{0,38}}{re.escape(anchor)}", following):
                return True
    return False


def scope_match(config, request, *, routed=None, slot_hint=None, decision=None):
    """Return (possibly applicable, strong text match). Hints never authorize a grant."""
    from .hybrid_recall import _INTENTS
    text = request.text
    if not isinstance(config, dict):
        return True, False
    for key in ("target_topic", "slot_key", "predicate_class", "entity_key"):
        value = config.get(key)
        if value is not None and (not isinstance(value, str) or not _norm(value)):
            return True, False
    terms = config.get("forbidden_terms", ())
    if not isinstance(terms, (list, tuple)) or any(
            not isinstance(term, str) or not _norm(term) for term in terms):
        return True, False
    target, slot, category = (config.get(k) for k in ("target_topic","slot_key","predicate_class"))
    if not (target or slot or category):
        entity = config.get("entity_key")
        if decision is not None and not isinstance(decision, dict):
            return True, False
        if decision and decision.get("scope_rule") and not config:
            try:
                if json.loads(decision["scope_rule"]) != {}:
                    return True, False
            except (ValueError, TypeError):
                return True, False
        directed = decision and (decision.get("target_turn_id") or decision.get("target_event_id"))
        if not (entity or directed or terms):
            return True, False
        query = _norm(text)
        return bool(entity and _norm(entity) in query or any(_norm(t) in query for t in terms)), False
    tested = []
    if target:
        strong = _topic_match(target,text)
        normal = _norm(target)
        weak = any(normal[i:i+2] in _norm(text) for i in range(len(normal)-1))
        tested.append((strong, strong or weak or target==routed))
    if slot:
        slot_text = _norm(slot) in _norm(text) or bool(re.search(_SLOT_TERMS.get(slot,r"(?!)"),text,re.I))
        tested.append((slot_text and slot_hint in (None,slot),slot_text or slot==slot_hint or slot==routed))
    if category:
        category_text = _norm(category) in _norm(text) or bool(re.search(_INTENTS.get(category,r"(?!)"),text,re.I))
        tested.append((category_text,category_text or category==routed))
    return (not tested or any(p[1] for p in tested), bool(tested) and all(p[0] for p in tested))


_ADOPTION_NEGATIVE = re.compile(r"(?:(?:没(?:有)?|未(?:曾)?|从未|没有实际|不曾|并未)(?:采用|采纳|用|照做|照着做|跟着做)|"
                                r"拒绝采纳|\b(?:never used|did not adopt|didn['’]t use)\b)", re.I)


@dataclass(frozen=True)
class RetrievalIntent:
    trigger: str
    speaker: str
    answer: str
    quantity: str


_LOOK_BACK = re.compile(r"(?:帮我|替我|烦请|麻烦|请你?|能不能|劳驾)?(?:翻翻|找找|查查|搜搜|"
                        r"(?:查|翻|找|搜|查看|查找)(?:一查|一找|一下|下|一翻))")
_SLOT = re.compile(r"哪|什么|啥|谁|几|多少|怎么(?:了|.{1,8}了)|何处|何人|何时|为何|如何了|了[吗么]")
_PREDICATE_LOOKUP = re.compile(r"[我你他她](?:在|到|把|给|曾|.{1,10}[的了过])|[了过]的?$|的(?:要求|限制|条件|细节|结果)$")
_ASSISTANT_PAST = re.compile(r"(?:^|[，,。！？\s]|当时|之前|上次)你(?:自己|本人|当时|那时|之前|上次|曾经)?"
                             r"(?!觉得|能|可以|记得|还记|知道|说我|帮我|替我|认为)[^，,。！？我]{1,18}(?:了|过|的|什么|啥|哪|谁)"
                             r"|\b(?:did you|you (?:once |previously )?(?:said|did|had))\b", re.I)
_SINGLE_DATE = re.compile(r"\d{1,2}月\d{1,2}[日号]|\d{4}[-/]\d{1,2}[-/]\d{1,2}|昨天|前天|那天|当天|那次|上次")
_AMOUNT = re.compile(r"(?:几|多少)(?!次|趟|回|场|处|种|类|项|点|时|天|月|年)([\u3400-\u9fff])")


def quantity_kind(request):
    if request.plan:
        return request.plan.intent.quantity
    return _quantity(request.core_clause, request.inventory, request.requested_fields)


def _quantity(q, inventory, fields):
    if inventory == "revisions":
        return "REVISION_COUNT"
    if inventory in ("types", "places") or _ENUMERATION.search(q):
        return "DISTINCT_MEMBERS"
    if _EVENT_QUANTITY.search(q) or re.search(r"(?:几|多少)[次回趟场]|一共|总共|累计|合计|以来|期间|每次|分别|共计", q):
        return "EVENT_FREQUENCY"
    if fields & {"size", "price", "weight"}:
        return "MEASUREMENT"
    if (_SINGLE_DATE.search(q) and _AMOUNT.search(q) and
            re.search(r"(?:给|向|把|为|从|到|在|对|替)[\u3400-\u9fff]{2,16}?(?:了|过|几|多少)", q)):
        return "OBJECT_AMOUNT"
    return "AMBIGUOUS"


def retrieval_intent(request):
    if isinstance(request, RecallPlan):
        return request.intent
    return request.plan.intent if request.plan else _intent(
        request.core_clause, request.kind, request.requested_fields, request.source_intent,
        request.quiet, request.adoption, request.exact_lookup, request.inventory)


def _intent(q, kind, fields, source, quiet, adoption, exact, inventory, operations=()):
    if inventory and any(op.cardinality == "DISTINCT_SET" for op in operations):
        amount = "DISTINCT_MEMBERS"
    elif operations and all(op.projection in ("DURATION","EXACT_TEXT","RECORD") for op in operations):
        amount = "MEASUREMENT" if operations[0].projection == "DURATION" else "AMBIGUOUS"
    elif operations and not inventory and _SPEC_ASK.search(q):
        amount = "MEASUREMENT"
    else:
        amount = _quantity(q, inventory, fields)
        if operations and not inventory and amount == "DISTINCT_MEMBERS":
            amount = "AMBIGUOUS"
    speaker = {"external":"EXTERNAL", "compare":"COMPARE", "personal":"USER"}.get(
        source, "UNSPECIFIED")
    if speaker not in ("COMPARE","EXTERNAL") and _ASSISTANT_PAST.search(q) and not adoption:
        speaker = "ASSISTANT"
    single = amount == "OBJECT_AMOUNT"
    collection = inventory and not single
    answer = ("COLLECTION" if collection else "SINGLE_QUANTITY" if single else
              "QUOTE" if kind == "quote" else "HISTORY" if kind == "historical_task"
              else "ATTRIBUTE" if fields else "FACT")
    comfort = re.search(r"抱抱我|陪陪我|陪我|听我(?:说|唠)|靠着歇|想哭|心烦|委屈|好难受", q)
    if (quiet or not q.strip() or
            (comfort or _FEELING.search(q)) and not (_FACT_QUESTION.search(q) or _LOOK_BACK.search(q)) or
            kind == "companion" and (_social_clause(q) or _WRITE.search(q) or _GENERAL.search(q))):
        trigger = "QUIET"
    elif collection:
        trigger = "INVENTORY"
    elif kind == "companion" or exact:
        trigger = "VERIFY" if exact or _LOOK_BACK.search(q) or _SLOT.search(q) else "QUIET"
    else:
        trigger = "RECALL"
    return RetrievalIntent(trigger, speaker, answer, amount)


def adoption_negative(text):
    return bool(_ADOPTION_NEGATIVE.search(text))
