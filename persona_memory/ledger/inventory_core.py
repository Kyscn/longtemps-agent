"""Language and immutable observations. Query constraints never become witnessed values."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from calendar import monthrange
import re

from .extractor import clause_tone
from .lexicon import TOTAL
from .queries import LOCAL_ZONE, local_date, source_date

@dataclass(frozen=True)
class InventoryPolicy:
    full_scan: bool = True
    typed_membership: bool = True
    constrained: bool = True
    certified: bool = True
    optimize: bool = True
    page_size: int = 256

    def issue(self,certificate,bounds):
        return certificate.issue(bounds)


DEFAULT_POLICY = InventoryPolicy()

# These families are operations, not domains, names, or fixture membership lists.
_OPERATIONS = {
    "verify": r"校准|检定|复核|校验|核验|查验|验收|复测|抽检|检测|试验|校正|\b(?:calibrat|validat|verif|inspect|test)\w*",
    "document": r"归档|登记|存档|录入|记录|编目|收录|归册|挂(?:完|好|妥)?牌|\b(?:register|record|catalog|archive)\w*",
    "assemble": r"组装|拼装|装配|拼合|接合|安装|接驳|组立|合拢|\b(?:assembl|mount|install)\w*",
    "repair": r"修理|修复|修补|补缀|维护|整修|缮补|修整|补好|修好了|\b(?:repair|mend|service)\w*",
    "visit": r"游览|到访|跑完|去了|去过|探访|拜访|抵达|到过|巡访|走访|\b(?:visit|reach|arrive|went to)\w*",
    "produce": r"制作|制成|做成|做完|加工|产出|成型|成品|完工|\b(?:made|produce|manufactur|craft|finish making)\w*",
    "deliver": r"交付|交接|送到|递交|交割|交收|送达|寄出|签收|交完|\b(?:deliver|dispatch|handover|submit)\w*",
    "attend": r"参加|出席|到场|\b(?:attend|participat)\w*",
}
# Each pair defines a broad activity in requests and observable actions in witnesses.
# Mere shared tense, dates, or completion markers are insufficient for nomination.
_DAILY_ACTIVITIES = {
    "exhibition": (r"展览|观展|参观展|看展|展陈|\bexhibitions?\b",
                   r"(?:看|观赏|逛|参观)(?:过|了)[^，。；]{0,16}展|(?:去|到|逛)(?:了|过)?[^，。；]{0,8}(?:美术馆|博物馆|双年展|展厅)|"
                   r"(?:出席|参观|逛)(?:了|过)?双年展|\b(?:attended|visited|saw) (?:\w+ ){0,4}exhibitions?\b"),
    "exercise": (r"健身|锻炼|运动|体能|训练", r"慢跑|跑步|骑行|(?:跑|骑)了[^，。；]{0,12}(?:公里|圈)|游泳|蛙泳|自由泳|举重|跳绳"),
    "food_outing": (r"下馆子|外出就餐|外食|堂食", r"(?:去|在)[^，。；]{0,18}(?:餐馆|饭馆|食堂|小吃店|面馆|餐厅)[^，。；]{0,8}(?:吃|喝|点)|(?:吃|喝)了[^，。；]{0,14}(?:餐厅|面馆|饭馆)"),
    "gardening": (r"园艺|打理花草|侍弄植物|种植活动", r"(?:浇|栽|种|播|剪|移栽|修剪)(?:过|了)[^，。；]{0,18}(?:花|草|苗|树|种子|枝)"),
    "reading": (r"读书|阅读|看书", r"(?:读|翻|阅|看)(?:过|了)[^，。；]{0,18}(?:页|章|小说|散文|传记|书|绘本|短篇)"),
    "music_practice": (r"器乐|乐器|练琴|音乐练习", r"(?:弹|吹|拉|敲|练)(?:过|了)[^，。；]{0,18}(?:曲|音阶|钢琴|提琴|笛|鼓|琶音)"),
    "laundry": (r"洗衣|衣物清洗|洗晒", r"(?:洗|漂|晾|烘)(?:过|了)[^，。；]{0,18}(?:床单|被套|衣|袜|围巾|裤|毛巾|布料|布)"),
    "pet_care": (r"宠物护理|照料宠物|给宠物做护理|养护宠物", r"(?:给|替)[^，。；]{0,8}(?:猫|狗|犬|兔|龟|鸟|仓鼠|豚鼠)[^，。；]{0,8}(?:梳|剪|洗|喂|换)(?:过|了)"),
    "photography": (r"摄影|取景|拍摄活动", r"(?:拍|摄)(?:过|了)[^，。；]{0,16}(?:照|底片|胶卷|相|景|张|人像)"),
    "hiking": (r"徒步|登山|远足", r"(?:爬|走|登)(?:过|了)[^，。；]{0,18}(?:山|岭|峰|步道|山路|栈道)"),
}
_PARTY = re.compile(r"^\s*(?:[他她]|(?:我的?)?(?:朋友|邻居|同事|家人|父亲|母亲|爸爸|妈妈|哥哥|姐姐|弟弟|妹妹|孩子|搭档|队友|亲友)|"
                    r"(?:he|she|they|my (?:friend|colleague|neighbor))\b)", re.I)
_FICTION = re.compile(r"假设|假如|如果|要是|听说|据说|声称|转述|帖子|传闻|做梦|梦见|梦到|梦里|玩笑|闹着玩|反话|才怪|开玩笑|虚构|\b(?:if|fictional|dreamed|rumou?r|joking|I heard|I was told|allegedly)\b", re.I)
_TOTAL_ONLY = re.compile(r"(?:一共|总共|总计|合计|累计)[^。！？]{0,12}?[零一二两三四五六七八九十百\d]+[次场趟回]|"
                         r"\b(?:a total of|in total|twice|(?:three|four|five|six|seven|eight|nine|ten|\d+) times)\b",re.I)
_CANCELED = re.compile(r"取消|撤销|作废|告吹|不办了|不做了|未举行|\b(?:cancell?ed|called off|scrapped)\b", re.I)
_DAILY_VERBS = r"参观|阅读|移栽|修剪|摄影|拍摄|慢跑|骑行|练习|购买|游览|清洗|看|逛|跑|骑|游|买|吃|喝|读|写|练|打|爬|上|听|寄|领|拍|弹|吹|拉|敲|浇|栽|种|播|剪|翻|阅|洗|漂|晾|烘|梳|喂|换|摄|走|登|点"
_NEGATED = re.compile(r"没有(?:完成|做|去|参加)|未完成|没做完|没(?:有)?(?:去|做|办|参加)|尚未|"
                      rf"(?:没有?|不曾|未曾?|从未|并未|差点(?:就)?)(?:真的?|实际)?(?:{_DAILY_VERBS})|"
                      r"\b(?:never|not yet|did not|didn.t)\b",re.I)
_SHIFT = re.compile(r"改期|改约|改到|改为|推到|提前到|延后到|延期至|顺延|调到|\b(?:reschedul|postpon|moved to)\w*",re.I)
_PLANNED = re.compile(r"预定|原定|计划|打算|拟于|准备|预约|约在|预备|(?:明[日天]|后天|下周|下个月).{0,10}(?:要|想|去)|"
                      r"(?:提议|建议|想要|本来要).{0,6}(?:去|做|把|参加)|\b(?:plan|intend|schedule)\w*",re.I)
_DAILY_PAST = re.compile(rf"(?:{_DAILY_VERBS})了\s*(?:[一二两三四五六七八九十几数\d]|[这那一两]?(?:[个本张场次份册件篇杯碗盆])|"
                         r"(?!吗|么|吧|呢|呀|啊|哦|啦|就|再|起来|下去)[\u3400-\u9fff]{2}|"
                         r"[书报饭菜面茶水酒药课班戏歌琴球牌画字信件花草树衣鞋猫狗鱼](?=[，。；！,.!\s]|$))")
_UNCONFIRMED_CANCEL = re.compile(r"(?:没(?:有)?|并未|尚未|未曾|打算|准备|想|考虑|建议|可能|"
                                 r"(?<!的)计划|计划(?!(?:已经|已)?(?:取消|撤销|作废))).{0,8}(?:取消|撤销|作废)|"
                                 r"\b(?:not|may|might|intend to|plan to) (?:be )?cancel",re.I)
_FINISHED = re.compile(r"完成|办成|做成|完工|收讫|合格|通过|落定|做妥|办妥|收尾|搞定|"
                       r"(?:修|装|办|弄|交|寄|送|测|拍|清|收|复|贴|挂|校|归|封).{0,5}(?:完了|完毕|完|好了|妥了|妥)|"
                       r"参加了|出席了|去了|\b(?:finished|completed|attended|visited|went|did|passed|delivered)\b",re.I)
_REPEAT = re.compile(r"同一(?:次|趟|项|场)|还是那次|又提到|前面那次|再次提到|刚说过|重复提及|\bsame (?:visit|event|attempt)\b",re.I)
_ANOTHER = re.compile(r"又[^。，]{0,4}了|再次|另一次|另一轮|另起|另行|新一轮|又.{0,7}(?:做|装|完成|到|跑|交|检)|第[一二三四五六七八九十\d]+(?:次|回|轮)|"
                      r"\b(?:another|again|separate|second|third)\b",re.I)
_REFERENCE = re.compile(r"(?:原定的?|先前的?|上[次回]的?)?(?:那|这)(?:一)?(?:次|场|项|趟|批|件|单)|\b(?:that|this) (?:one|attempt|visit|event)\b",re.I)
_EXPLICIT = re.compile(r"(?:实例|批次|单据|凭证|任务|流水|工单|票据|场次)(?:编号|号)?[：: ]*(?:为|是)?[：: ]*([A-Za-z]*[-_]?\d+[A-Za-z0-9_-]*)")
_QUOTED = re.compile(r"[「『“]([^」』”]+)[」』”]")
_PLACE = re.compile(r"(?:地点(?:是|为)?|位于|(?:在|到|去往))([^\s，,。；;！？]{2,18}?)(?=把|做|给|将|校|验|测|复|修|接|巡|登|完|度|[，。；]|$)")
_KIND = re.compile(r"(?:类别|种类|类型|品类)(?:为|是|叫|[：:])?[「“]?([^\s」”，,。；;]{2,14})")
_FILLERS = re.compile(r"已经|实际|总共|一共|一共有|合计|现在|此刻|过去|本月|上月|今年|去年|最近|近来|"
                      r"盘点|清点|枚举|分别|逐项|列出|清单|完整|记得|我|本人|自己|这次|哪些|哪几|几个|几种|几类|多少种|多少类|"
                      r"几处|多少处|几次|几趟|几回|几项|多少次|多少趟|多少回|多少项|多少|成员|不同地点|不同对象|活动|"
                      r"发生过|数量|数目|对照|已完成|做成|办成|办妥|完成|器物|共有|取消|作废|做了|做过|了|过|多少|个数|截至|"
                      r"\b(?:how|many|list|all|each|completed|finished|canceled|cancelled|locations|types|distinct|"
                      r"documented|visits|events|items|which|were|and|attended|rescheduled|times|this|last|year|month|where|did|my|i)\b",
                      re.I)
_ABSOLUTE_MONTH = re.compile(r"(?<!\d)(\d{4})年\s*(\d{1,2})月(?!\s*\d{1,2}[日号])")
_SCOPE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}|\d{4}年\s*\d{1,2}月(?:\s*\d{1,2}[日号])?|"
                         r"\b(?:this|last) (?:week|month|year)\b|\b(?:yesterday|today|tomorrow)\b|(?:本|这个?|上一?个?|当)月|去年|今年|上周|本周|近[一二两三四五六七八九十\d]+(?:个)?[天日月]")
_DATED_PREFIX = re.compile(r"^\s*(?:\d{4}-\d{2}-\d{2}|\d{4}年\s*\d{1,2}月\s*\d{1,2}[日号]|[今昨前明后][天日])[\s，,:：]*")
_EXCLUDE = re.compile(r"(?:排除|不算|别计入|不要计入|不包括|\bexcluding\s+|\bexcept(?: for)?\s+)[「“]?"
                      r"([^」”，,。；.!?？]{1,40})",re.I)

# A classifier inside a separable verb phrase binds the action to its object.
_ALL_EVENTS = re.compile(
    r"(?:请|帮我|我|的|盘点|列出|清点|逐项|一下|[\s，,])*"
    r"(?:所有|全部)(?:的|已|已经|完成|的)*(?:事项|日程|活动|事件|任务)[。！？?]*|"
    r"list all (?:completed |finished )?(?:items|events|tasks)[.!?]*",re.I)
_PAST_ACTION = re.compile(r"[\u3400-\u9fff]了(?:[\u3400-\u9fff\d]+)|"
                          r"(?:已经|当日|当天)[\u3400-\u9fff]{2,}完毕")
_NONASSERTION = re.compile(r"并未|尚未|从未|未曾|不曾|没有|没|差点|可能|想象|据称|转告|说要|[?？]")


def reliable_quantity(text):
    return not (_FICTION.search(text) or _PLANNED.search(text) or _CANCELED.search(text)
                or _NONASSERTION.search(text) or _PARTY.search(_DATED_PREFIX.sub("",text)))


def _families(text):
    return frozenset(k for k,verb in _OPERATIONS.items() if re.search(verb,text,re.I))


def _activities(text, *, observation=False):
    return frozenset(key for key,(request,witness) in _DAILY_ACTIVITIES.items()
                     if re.search(witness if observation else request,text,re.I))


def _status(text,event):
    if (re.search(r"[?？]|(?:了|过)[吗么吧呢][。！!]?$",text) or _UNCONFIRMED_CANCEL.search(text)):
        return None
    if _CANCELED.search(text) or event and event.update_intent in ("cancel","revoke"):
        return "cancelled"
    if _NEGATED.search(text) or event and event.polarity!="affirm":
        return None
    if _SHIFT.search(text):
        return "rescheduled"
    if event and event.modality in ("plan","commitment"):
        return "planned"
    if _PLANNED.search(text) and not re.search(r"(?:完成|办妥|办成)了[^，。]*(?:预约|预定|计划)",text):
        return "planned"
    if (_FINISHED.search(text) or _DAILY_PAST.search(text) or event and event.modality=="occurred"
            or _experience_parts(text)
            or any(re.search("(?:"+pattern+r")了",text,re.I) for pattern in _OPERATIONS.values())):
        return "completed"
    return None


def _query_terms(query):
    from .hybrid_recall import _count_focus, _tokens
    focus=_count_focus(_SCOPE_DATE.sub(" ",query))
    focus=re.sub(r"跨(?:几|多)[次回](?:见面|碰面|会面)|改(?:约|期)(?:不重复|不多|不另)算", " ",focus)
    for pattern in _OPERATIONS.values():
        focus=re.sub(pattern," ",focus,flags=re.I)
    focus=_FILLERS.sub(" ",_EXCLUDE.sub(" ",focus))
    return focus,_tokens(focus)-_tokens("有几 哪些 做成 办成 办妥 已经 完成 取消 作废 次数 清单 不同 几处 种类 改期 变更")


_INVALID_WINDOW = (date.max, date.min)
_YEAR_DIGITS = str.maketrans("零〇一二三四五六七八九", "00123456789")


def _endpoint(token, today, year=None):
    from .queries import _date_number
    if token in ("现在","目前","至今"):
        return today
    if match := re.fullmatch(r"(?:(.+)年)?(.+)月(.+)[日号]", token):
        y,m,d = match.groups()
        return date(int(y.translate(_YEAR_DIGITS)) if y else year or today.year,
                    _date_number(m.replace("两","二")), _date_number(d.replace("两","二")))
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", token):
        return date(*map(int,re.split("[-/]",token)))
    stamp = datetime.combine(today,time.min,LOCAL_ZONE).timestamp()
    return source_date(token,stamp)


def temporal_window(query,today):
    from .recall_request import _DAY_TOKEN, _RANGE, _BOUND, _ROLLING, _TITLE
    query = _TITLE.sub(" ",query)
    try:
        if interval := re.search(_RANGE,query):
            left,right = re.findall(_DAY_TOKEN+r"|现在|目前", interval[0])
            end = _endpoint(right,today)
            start = _endpoint(left,today)
            if "月" in right and "年" not in right:
                if ("月" in left and "年" not in left and end.month < start.month
                        and today.month < start.month):
                    start = _endpoint(left,today,today.year-1)
                end = _endpoint(right,today,start.year + (end.month < start.month))
            elif "月" in left and "年" not in left:
                start = _endpoint(left,today,end.year - (start.month > end.month))
            if start > end:
                return "UNRESOLVED", _INVALID_WINDOW
            return "INTERVAL", (start,end)
        if bound := re.search(_BOUND,query):
            token = re.search(_DAY_TOKEN+r"|至今|现在|目前",bound[0])[0]
            return "UPPER_BOUND", (date.min,_endpoint(token,today))
        if point := re.search(_DAY_TOKEN,query):
            day = _endpoint(point[0],today)
            return "POINT", (day,day)
        window = _calendar_window(query,today)
        if window and window != _INVALID_WINDOW:
            return ("ROLLING" if re.search(_ROLLING,query) else "CALENDAR"), window
        if re.search(_ROLLING+r"|\d{4}年\d+月", query):
            return "UNRESOLVED", _INVALID_WINDOW
    except (ValueError, OverflowError):
        return "UNRESOLVED", _INVALID_WINDOW
    return "UNRESOLVED", None


def event_date(line, at):
    """Resolve diary dates against the utterance, ignoring dates in titles."""
    from .recall_request import _TITLE
    surface=_TITLE.sub(" ",line).replace("昨晚","昨天晚上").replace("今早","今天早上")
    surface=re.sub(r"[零〇一二三四五六七八九]{4}(?=年)",lambda m:m[0].translate(_YEAR_DIGITS),surface)
    return source_date(surface,at)


def _window(query,today):
    return temporal_window(query,today)[1]


def _calendar_window(query,today):
    from .queries import _date_number
    spoken=datetime.combine(today,time.min,LOCAL_ZONE).timestamp()
    if match:=re.search(r"(最近|近|过去|滚动|过去完整|前|这)([一二两三四五六七八九十\d]{1,3})个?(自然|日历)?月",query):
        try:
            n=_date_number(match[2].replace("两","二"))
        except ValueError:
            return date.max,date.min
        if not 0<n<=120:
            return date.max,date.min
        whole=match[1] in ("前","过去完整") or match[1]=="过去" and match[3]
        offset=n-int(bool(match[3] and not whole))
        year,month=divmod(today.year*12+today.month-1-offset,12)
        start=date(year,month+1,1 if whole or match[3] else min(today.day,monthrange(year,month+1)[1]))
        return start,today.replace(day=1)-timedelta(days=1) if whole else today
    if day:=source_date(query,spoken):
        return day,day
    if month:=_ABSOLUTE_MONTH.search(query):
        year,value=map(int,month.groups())
        if 1<=year<=9999 and 1<=value<=12:
            return date(year,value,1),date(year,value,monthrange(year,value)[1])
    if re.search(r"今年|去年|\b(?:this|last) year\b",query,re.I):
        year=today.year-int(bool(re.search(r"去年|last year",query,re.I)))
        return date(year,1,1),date(year,12,31)
    if re.search(r"上周|本周|这周|\b(?:this|last) week\b",query,re.I):
        start=today-timedelta(days=today.weekday()+7*int(bool(re.search(r"上周|last week",query,re.I))))
        return start,start+timedelta(days=6)
    if re.search(r"本月|这个月|这月|上个月|上月|\b(?:this|last) month\b",query,re.I):
        end=today.replace(day=1)
        if re.search(r"上个月|上月|\blast month\b",query,re.I):
            end-=timedelta(days=1)
            return end.replace(day=1),end
        return end,today
    if match:=re.search(r"(?:最近|近|过去|这)([一二两三四五六七八九十\d]+)个?([天日周])",query):
        n=_date_number(match[1].replace("两","二"))
        if 0<n<=120:
            return today-timedelta(days=n*(7 if match[2]=="周" else 1)),today
    return None


# Locative heads can attach to the same qualifying stem. Bare location
# classifiers impose no object constraint, unlike a named destination.
_LOCATION = re.compile(r"(?:地点|地方|位置|场所|去处|所在处|区域)")
_LOCALIZER = re.compile(r"(.+?)(?:点|区|处|地带|区域|站点|场所)$")
_NAMESPACE = re.compile(r"^(.+?(?:协会|公司|集团|大学|学院|俱乐部|工作室|社|队|局|厂|组))的?(.+)$")
_REGION = re.compile(r"(?:东南|东北|西南|西北|[东西南北中上下内外])(?:侧|部|区|段|坡|门|岸|峰|面|端|翼|片区)")
_COUNT_WORD = re.compile(r"(?:几|多少)(?:次|回|趟|场|处|项|种|类|个)?")
_ACTION = re.compile(r"参加|出席|到访|去往|探访|拜访|游览|走访|巡访|参观|去|^到")
_ASPECT = re.compile(r"([\u3400-\u9fff]{1,8}?)(了)(.+)")
_LEADING = re.compile(r"^(?:本人|我(?!的)|实际|一共|总共|合计|已经|还|也|曾经|曾|如约|又|再次|另外|确实|刚刚|刚|终于|已|计划|原定|打算|准备|是|第[一二两三四五六七八九十\d]+[次回场]|这次|那次|另一次|[上下本这]?周[一二三四五六日天]|[昨今明前后][天日]|[上下午晚早]+|[，, ])+")
_DIGITS = r"[零一二两三四五六七八九十百千\d]+"
_NUMBER = re.compile(rf"^(?:第{_DIGITS}[次场趟回]|{_DIGITS}[个张项场回次趟只本台件份盘局遍幅间]|另一次)")
_GUO_SUFFIX = re.compile(r"[超通经不错路度越绕穿掠渡胜放难]过$")
_GUO_PREFIX = re.compile(r"过(?:去|年|度|于|分|程|敏|错|滤|关|早|晚|后|往|节|期|量|剩|渡)")
_DAILY_PREDICATE = re.compile(_DAILY_VERBS)
_TIME = re.compile(r"^(?:(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|(?:[上下午晚早]+|\d{1,2}点))")
_EN_ACTION = re.compile(r"\bI (?:again )?(visited|went to|attended|saw|met|made|\w+ed) (?:the |an? |another )?(.+)",re.I)
_TRAIL = re.compile(r"[，,。；;？！?!.]|然后|随后|顺便|并且|之后")
_NONFACT = re.compile(r"梦中|幻想|据称|转告|可能|也许|或许|差点|并没|没有|从未|未曾|不曾|并未|未能|没|不是我|不去|说[：:“「]|(?:他|她|同事|朋友|邻居).{0,6}(?:去|参加|出席|了|过)|\b(?:he|she|they|might|would|could|not|never)\b", re.I)


@dataclass(frozen=True)
class Referent:
    kind: str
    canonical_id: str
    full_surface: str
    namespace: str
    head: str
    qualifiers: tuple
    classifier: str = ""

    @classmethod
    def parse(cls, surface, kind="object", classifier=""):
        key = surface.strip(" 「」“”『』").casefold()
        match = _NAMESPACE.match(key)
        namespace, name = match.groups() if match else ("", key)
        return cls(kind, key, surface, namespace, name[-1:], (name[:-1],) if len(name)>1 else (), classifier)

    def relation(self, target):
        """The observation is on the left. Unknown abbreviations stay undecided."""
        a, b = self.canonical_id, target.canonical_id
        if not a or not b:
            return "?"
        if a == b:
            return "≡"
        # A matching question can supply the classifier for an implicit 一.
        # Never erase a bare initial character from the witnessed identity.
        if target.classifier and not (self.namespace or target.namespace) and a == target.classifier+b:
            return "⊑"
        if target.namespace:
            if self.namespace and self.namespace != target.namespace:
                return "⊥"
            if not self.namespace and b.endswith(a):
                return "?"
        if self.kind=="place" and target.kind=="location_class":
            if _LOCATION.fullmatch(b):
                return "⊑"
            label, requested = _LOCALIZER.fullmatch(a), _LOCALIZER.fullmatch(b)
            if label and requested and label[1].endswith(requested[1]):
                return "⊑"
        if target.kind == "category" and a.endswith(b):
            return "⊑"
        if self.kind == "place" and a.startswith(b) and _REGION.fullmatch(a[len(b):]):
            return "⊑"
        return "⊥"


@dataclass(frozen=True)
class EventFrame:
    agent: str
    predicate: str
    patient: Referent
    destination: str
    category: str
    aspect: str
    polarity: str
    modality: str
    time: date | None


@dataclass(frozen=True)
class Observation:
    span: object
    event: object
    frame: EventFrame
    token: str
    unit: str
    alias: str
    family: frozenset
    activity: frozenset
    again: bool
    repeat: bool
    ordinal: bool
    session_marker: str

    @property
    def line(self):
        return self.span.text

    @property
    def concrete_object(self):
        return self.frame.patient.canonical_id

    @property
    def day(self):
        return self.frame.time

    @property
    def state(self):
        return self.frame.modality

    @property
    def source(self):
        return self.span.turn_id, self.span.start, len(self.line)


@dataclass(frozen=True)
class InventoryQuery:
    text: str
    dimension: str
    action: str
    target: Referent
    family: frozenset
    activity: frozenset
    window: tuple | None
    exclude: tuple
    keywords: frozenset
    all_events: bool
    explicit: bool
    plan_digest: str | None = None
    spoken: bool = False

    @classmethod
    def parse(cls, request, today, explicit=False):
        from .recall_request import RecallPlan
        from .inventory_grammar import spoken_axis
        if isinstance(request, RecallPlan):
            request = request.to_request()
        plan = request.plan
        operation = plan.collection if plan else None
        raw = request.focused_query
        q = _EXCLUDE.sub("",raw)
        # Keep actions, dates and count words inside a quoted name out of the grammar.
        quote = _QUOTED.search(q)
        if quote:
            q = q[:quote.start()]+"「」"+q[quote.end():]
        q = _SCOPE_DATE.sub("",_TIME.sub("",_DATED_PREFIX.sub("",q))).strip(" ，,。!？?")
        dim = operation.dimension if operation else request.inventory or "completed"
        if not request.inventory:
            q = re.sub(r"(?:相差|相隔|隔了|隔)[^，。]*$","",q)
            q = re.sub(r"^(?:两次|这两次|那两次|前后两次)","",q)
        action = obj = ""
        if m := re.search(r"how many times did I (\w+) (?:to |at )?(?:the |a |an )?(.+)", q, re.I):
            action,obj = m.groups()
        elif m := re.search(r"how many visits? to (?:the )?(.+)",q,re.I):
            action,obj = "visit",m[1]
        elif m := re.search(r"how many (.+?) did I (attend|visit|see|meet)$",q,re.I):
            obj,action = m.groups()
            obj = obj.removesuffix("s")
        elif not q.isascii():
            front, sep, rest = q.partition("我")
            body = _LEADING.sub("",rest if sep else front).removeprefix("过去")
            if sep and front and _ACTION.match(body):
                obj = front.strip(" ，,")
                action = _ACTION.match(body)[0]
            elif m := _ACTION.search(body):
                action = m[0]
                tail = re.sub(r"^(?:了|过)?的?","",body[m.end():])
                obj = body[:m.start()] or _COUNT_WORD.sub("",tail).rstrip("有")
            elif m := re.fullmatch(r"(.+?)(?:了|过|的)(.+?)(?:有)?(?:几|多少)[次趟回场]",body):
                action,obj = m.groups()
            elif m := _COUNT_WORD.search(body):
                before, after = re.sub(r"[过了]$","",body[:m.start()]), body[m.end():]
                if after and dim == "completed":
                    action,obj = before,after
        obj = re.sub(r"^(?:哪些|哪几[次场回处]|几个)?(?:不同的?)?","",obj.rstrip("呢呀啊吗吧"))
        obj = quote[1] if quote and "「」" in obj else _object_name(obj)
        if dim=="types":
            terms_to_skip = {"物品","对象","器物","类型","物件","种类"}
        else:
            terms_to_skip = set()
        kind = "category" if len(obj)==1 else "object"
        if dim=="places" and (_LOCATION.fullmatch(obj) or _LOCALIZER.fullmatch(obj)):
            kind = "location_class"
        _, terms = _query_terms(raw)
        classifier = ""
        if not quote and len(obj)>1 and (unit := re.search(r"(?:几|多少)([场个])"+re.escape(obj)+"$",q)):
            classifier = unit[1]
        # A token such as 近两个日 may be only the prefix of 近两个日历月.
        surface=" ".join(request.text[a:b] for a,b in operation.source_spans) if operation else request.text
        window=_window(surface,today)
        if not window and operation and operation.time_window:
            window=_window(" ".join(operation.time_window),today)
        return cls(raw,dim,action,Referent.parse(obj,kind,classifier),
                   _families(raw)|_families(action+"了"),_activities(raw),window,
                   tuple(_EXCLUDE.findall(request.text)),frozenset(terms-terms_to_skip),bool(_ALL_EVENTS.fullmatch(q)),explicit,
                   plan.digest if plan else None, spoken_axis(surface))


def _object_name(obj):
    if quote := _QUOTED.search(obj):
        return quote[1]
    return _NUMBER.sub("",obj.strip()).strip(" 「」“”『』")


def _body(line):
    body = _LEADING.sub("",_TIME.sub("",_DATED_PREFIX.sub("",line)))
    body = _LEADING.sub("",_EXPLICIT.sub("",body))
    return _LEADING.sub("",_TIME.sub("",_DATED_PREFIX.sub("",body)))


def possession_only(line):
    """Aspect on a possession or remaining balance does not prove completion."""
    return bool(re.match(r"^(?:现在|目前|手里|手头|家里|只|仅|还|总共|一共|共)*"
                         r"(?:拥有|持有|有了|剩下|剩余|剩了|留有|存有|收到了|购入了|买了)",_body(line))
                and not _FINISHED.search(line))


def media_topic(line,targets=()):
    """A destination mentioned only inside viewed or read content is not a visit."""
    match=re.search(r"(?:观看|阅读|看|读|听)(?:完|到)?[了过]|关于|讲述|\babout\b",line,re.I)
    if not match:
        return False
    before=line[:match.start()]
    if targets:
        return any(key in line[match.start():] and key not in before for key in targets)
    return not re.search(r"去|到|抵达|走访|(?<!现)在[\w·-]+",before)


def _experience_parts(body):
    """Only a recognized verb or a first-person predicate can license experiential 过."""
    if "过" not in body:
        return None
    clause = _body(body)
    first_person = re.search(r"我|本人",body.removesuffix(clause))
    part = _TRAIL.split(clause,1)[0]
    for marker in re.finditer("过",part):
        if _GUO_SUFFIX.search(part,0,marker.end()) or _GUO_PREFIX.match(part,marker.start()):
            continue
        verb = part[:marker.start()].removeprefix("过去")
        if not re.fullmatch(r"[\u3400-\u9fff]{1,8}",verb) or "了" in verb:
            continue
        obj = part[marker.end():].strip()
        if obj in ("","了") or not _object_name(obj):
            continue
        if (_ACTION.fullmatch(verb) or _DAILY_PREDICATE.fullmatch(verb) or _OPERATIVE.fullmatch(verb)
                or first_person and re.fullmatch(r"(?!未|不|没|想|要|会|能|对|让|的|们|他|她|过)[\u3400-\u9fff]{1,3}",verb)):
            return verb,"过",obj
    return None


def lifecycle_arguments(part):
    marker = _CANCELED.search(part) or _SHIFT.search(part)
    if not marker:
        return "",part,""
    prefix = re.sub(r"(?:已经|已)$","",part[:marker.start()])
    prefix = re.sub(r"^(?:把|将)","",prefix)
    obj = prefix or (part[marker.end():].removeprefix("了") if marker.re is _CANCELED else "")
    obj = re.sub(r"^原定的?","",obj)
    obj = re.sub(r"的(?:行程|安排|计划)$","",obj)
    if action := _ACTION.match(obj):
        return action[0],obj[action.end():],""
    return "",obj,""


def _arguments(line, event, state):
    body = _body(line)
    if m := _EN_ACTION.search(line):
        return m[1].lower(), _TRAIL.split(m[2])[0], "past"
    part = _TRAIL.split(body)[0]
    verb = obj = aspect = ""
    if state in ("rescheduled","cancelled"):
        verb,obj,aspect = lifecycle_arguments(part)
    elif experience := _experience_parts(line):
        verb,aspect,obj = experience
    else:
        # In serial verb constructions the last aspect-bearing action governs the object.
        part = re.sub(r"^(?:去|到|在|给|替).+?(?=[\u3400-\u9fff](?:了|过))","",part)
        if m := _ASPECT.fullmatch(part):
            verb,aspect,obj = m.groups()
            if a := _ACTION.search(verb):
                verb = a[0]
        elif m := _ACTION.match(part):
            verb,obj = m[0],part[m.end():]
    if state == "completed" and not obj:
        obj = re.split(r"已?完成|办妥|合格|完毕",part)[0].rstrip("的")
    if quote := _QUOTED.search(line):
        return verb,quote[1],aspect
    if event and event.value_text in line and (not obj or obj==line):
        obj = event.value_text
    return verb, _object_name(obj), aspect


def observe(span,event):
    line = span.text
    if event and (event.epistemic!="asserted" or event.stance!="literal"):
        return
    if (_FICTION.search(line) or _PARTY.search(_DATED_PREFIX.sub("",line)) or _NONFACT.search(line)
            or _UNCONFIRMED_CANCEL.search(line) or re.search(r"[?？]|[吗么呢吧][。！!]?$",line)):
        return
    tone = clause_tone(line,0,len(line))
    if tone=="hypothetical" or tone=="reported" and not _QUOTED.match(line):
        return
    state = _status(line,event)
    if reliable_quantity(line) and _TOTAL_ONLY.search(line):
        state = "reported"
    if not state and not event and not _NEGATED.search(line) and (_PAST_ACTION.search(line) or _EN_ACTION.search(line)
            or re.search(r"第[一二两三四五六七八九十\d]+次去",line)):
        state="completed"
    if not state or event and event.polarity!="affirm" and state!="cancelled":
        return
    verb,obj,aspect = _arguments(line,event,state)
    stripped = _LEADING.sub("",_TIME.sub("",_DATED_PREFIX.sub("",line)))
    # A bare named actor before a verb is not a first-person diary fragment.
    if not event and state=="completed" and "我" not in line and not _EN_ACTION.search(line):
        hit = _ACTION.search(stripped)
        if hit and hit.start() and not stripped.startswith(("把","将","在","去","到")):
            return
    if not event and verb and len(verb)>2 and not re.search(r"我|本人|\bI\b",line,re.I) and not _OPERATIVE.match(verb):
        return
    token = _EXPLICIT.search(line)
    day_text = line
    if state=="rescheduled" and (shift:=_SHIFT.search(line)):
        day_text = line[shift.end():]
    day = event_date(day_text,span.at)
    if not day and event and event.valid_from>=946684800 and event.time_precision=="exact":
        day=local_date(event.valid_from)
    predicate = event.predicate if event else ""
    families = _families(line+" "+predicate)
    activity = _activities(line, observation=True) | _activities(predicate)
    place = next(iter(_PLACE.findall(line)),"")
    if verb in ("去","到"):
        families |= {"visit"}
    if "visit" in families or event and event.predicate_class=="travel_trip":
        place = obj
    kind = next(iter(_KIND.findall(line)),event.value_key if event else "")
    session = re.search(r"(?:凌晨|早晨|上午|下午|晚上|早场|午场|晚场|第[一二两三四五六七八九十\d]+场|\d{1,2}:\d\d)",line)
    frame = EventFrame("self",verb or predicate,Referent.parse(obj,"place" if place else "object"),
                       place,kind,aspect,"affirm",state,day)
    yield Observation(span,event,frame,token[1] if token else "",
                      event.count_unit if event and event.count_unit!=event.entity_key else "",
                      (event.alias_group_id or "") if event else "",families,activity,
                      bool(_ANOTHER.search(line)),bool(_REPEAT.search(line)),bool(TOTAL.search(line)),
                      session[0] if session else "")


_OPERATIVE = re.compile("|".join(_OPERATIONS.values()),re.I)


@dataclass(frozen=True)
class MembershipDecision:
    value: str
    reason: str
    nominate: bool = False


YES = MembershipDecision("M+","grounded")
NO = MembershipDecision("M-","incompatible")


def decide(q,r,policy,cosine=None,floor=None):
    """Structural exclusions precede any semantic evidence. A lead is not a member."""
    if any(x.casefold() in r.line.casefold() for x in q.exclude):
        return NO
    if q.all_events or q.explicit and not q.target.canonical_id:
        return YES
    if re.search(r"关于|讲述|\babout\b",r.line,re.I):
        return NO
    obj,verb = q.target.canonical_id,q.action.casefold()
    if verb=="完成" and possession_only(r.line):
        return NO
    if "visit" in q.family and obj and media_topic(r.line,(obj,)):
        return NO
    family = bool(q.family & r.family or "visit" in q.family and "attend" in r.family)
    if not policy.typed_membership:
        from .hybrid_recall import _tokens
        from .recall_request import split_count_target
        split = split_count_target(q.text)
        if split:
            return YES if split[0] in r.line and split[1] in r.line else NO
        if q.family and r.family and not family:
            return NO
        if q.keywords & _tokens(r.line) or family and not q.keywords:
            return YES
        if q.family and (not r.family or family and q.target.kind in ("category","location_class")):
            return MembershipDecision("B","lexical_only")
        return NO
    if obj and verb:
        same_action = (verb == r.frame.predicate or verb.isascii() and verb.rstrip("e")+"ed"==r.frame.predicate or family or
                       verb=="go" and "visit" in r.family or verb=="visit" and "visit" in r.family or
                       verb=="attend" and "attend" in r.family or verb=="完成" and "完成" in r.line)
        relation = r.frame.patient.relation(q.target)
        matched = relation in ("≡","⊑")
        conflict = bool(q.family and r.family and not family)
        if matched:
            if r.state in ("cancelled","rescheduled"):
                return YES
            if conflict:
                return NO
            if same_action:
                return YES
            if r.state=="completed":
                return MembershipDecision("B","related_action",True)
            return NO
        if relation=="?" and same_action and r.concrete_object:
            return MembershipDecision("B","ambiguous_reference")
        if relation=="⊥" and (q.target.namespace or r.frame.patient.namespace or len(obj)==1
                or q.target.head==r.frame.patient.head and ("attend" in q.family or "visit" in q.family)):
            return NO
        if (r.state=="completed" and obj in r.line and not same_action
                and not (q.family and (r.family or r.activity))):
            return MembershipDecision("B","related_action",True)
        if same_action and r.state=="completed" and not ("visit" in q.family or "visit" in r.family):
            if q.text.isascii() and not r.line.isascii() and r.event and family and q.activity:
                if cosine is not None and cosine>=.78:
                    return YES
                return MembershipDecision("M-" if cosine is not None else "B","cross_language",True)
            if cosine is not None and cosine>=.78 and cosine-floor>=.20:
                return MembershipDecision("B","semantic_lead",True)
            return MembershipDecision("M-","different_object",True)
        return NO
    if q.dimension=="revisions":
        if any(k in r.line for k in q.keywords):
            return YES
        return NO
    if q.activity:
        if q.activity & r.activity or q.activity & _activities(r.line) and r.state!="completed":
            return MembershipDecision("M+","activity",r.state=="completed")
        if r.state=="completed" and not r.activity and not r.family and r.frame.aspect:
            if "exercise" in q.activity and cosine is not None and cosine>=.45 and re.search(r"打[了过].+球",r.line):
                return YES
            return MembershipDecision("B","open_activity",True)
        return NO
    if q.family:
        if r.family and not family:
            return NO
        if family and (not q.keywords or q.text.isascii() or any(k in r.line for k in q.keywords)):
            return YES
        if not r.family and r.state=="completed":
            return MembershipDecision("B","unclassified",True)
        return NO
    if q.keywords and any(k in r.line or r.event and k in r.event.predicate for k in q.keywords):
        return YES
    return NO
