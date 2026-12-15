"""Conservative bilingual lexical checks on exact Unicode evidence."""
from datetime import datetime, timedelta, timezone
import re
from .registry import derive_slot_key, REGISTRY, VALUE_TYPES, DOMAINS


NEGATION = re.compile(r"不过敏|不吃|不喝|不弹|不再|不养|送给朋友养|送人了|戒了|not allergic|no longer|don't (?:eat|drink|play|keep)",re.I)
PAST = re.compile(r"以前|小时候|曾经|当年|used to|as a child",re.I)
TOTAL = re.compile(r"(?:第[一二三四五六七八九十百\d]+次|(?:总共|一共|总计)\s*[一二三四五六七八九十百\d]+\s*(?:次|场)|\b(?:my )?(?:second|third|fourth|fifth|\d+(?:st|nd|rd|th)) time\b)",re.I)
_INTENTS = (("correct",r"说错|讲错|更正|纠正|口误|记错|不对[，,]|actually|i meant|correction"),
            ("cancel",r"取消|不去了|作罢|cancel(?:led)?"),("revoke",r"撤销|撤回|不再|revoke|no longer"),
            ("update",r"新伴侣|现在的伴侣|换了伴侣|搬到|搬去|搬了|换成|换到|换了|换用|改为|改成|改到|改用|改在|以后|现在改|moved to|switched|changed to|instead"),
            ("add",r"另外还|新增|又养|also added"))
_SCOPES = (("weekday","星期一到星期五|周一到周五|平日|weekday"),
           ("weekend","周末|weekend"),("workday","工作日|上班日|workday"),
           ("holiday","节假日|假日|holiday"),("menstrual","生理期|经期|menstrual|on my period"),
           ("rainy","下雨时|雨天|when it rains|rainy"),("unwell","不舒服时|生病时|when sick|when unwell"),
           ("traveling","出差时|旅行时|when traveling"),("overtime","加班时|when working overtime"),
           ("morning","早上|清晨|早晨|in the morning"),("night","夜间|晚上|at night"))
_SCOPES = tuple((k,re.compile(v,re.I)) for k,v in _SCOPES)


_CREDENTIAL = re.compile(
    r"sk-[a-z0-9_-]{8,}|AIza[0-9a-z_-]{16,}|ghp_[a-z0-9]{16,}|AKIA[0-9a-z]{12,}|"
    r"\bBearer\s+[a-z0-9._-]{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"""(?:api_key|secret_key|access_token|password)["']?\s*[:=]\s*\S+""", re.I)


def capture_allowed(text):
    if _CREDENTIAL.search(text):
        return False
    return not re.search(r"(?:这[段句条件]|这段话|刚才这段)(?:话|事)?(?:请)?(?:别|不要)(?:记录|记住|记)|别记这[段句条]|不要记下这|do not (?:save|remember) this|don't (?:save|remember) this",text,re.I)


def offsets(text, quote, left_anchor="", *, allow_question=False):
    if not quote.strip() or not allow_question and quote.rstrip().endswith(("?","？")):
        return None
    all_starts = []
    at = 0
    while (start := text.find(quote, at)) >= 0:
        all_starts.append(start)
        at = start + 1
    if len(all_starts) == 1:
        start = all_starts[0]
    else:
        matches = [i for i in all_starts if left_anchor and text.endswith(left_anchor, 0, i)]
        if len(matches) != 1:
            return None
        start = matches[0]
    return start, start + len(quote)


def intent(quote, suggested):
    for key,pattern in _INTENTS:
        if re.search(pattern,quote,re.I):return key
    return suggested


def scope(quote,session,suggested="always"):
    if suggested.startswith("session:") or re.search(r"仅本次|这次聊|本次会话|这场聊天|this (?:chat|session)",quote,re.I):
        return "session:"+session
    if suggested.startswith("before_event:"):return suggested
    m=re.search(r"(?:^|[，,。]|我)([\u3400-\u9fff]{1,8}?)(?:之前|前)(?=别|不要|不许|，|,)|before (?:the )?([\w-]+)",quote,re.I)
    if m:
        slug=re.sub(r"^(?:(?:以后|今后|每次|如果|当我|在我|我|在))+", "", m[1] or m[2]).casefold()
        if slug:return "before_event:"+slug
    for key,pattern in _SCOPES:
        if pattern.search(quote):return key
    if re.search(r"如果|每当|的时候|whenever|\bif\b",quote,re.I):return "scoped_unparsed"
    return suggested


def grounded(key, text, label=""):
    norm=lambda s:re.sub(r"[\s:_-]+","",s.casefold())
    if key and norm(key) and norm(key) in norm(text):return True
    if not label or norm(label) not in norm(text):return False
    if re.fullmatch(r"对|是的?|好的?|嗯+|没错|搬了|那里|这个|那个|这里|一样|yes|right|there|that|this",norm(label)):return False
    # A code/slug may have a distinct source-language display surface.
    return bool(key and key.isascii() and re.fullmatch(r"[a-zA-Z0-9:_./ -]+",key))


def refinement(old,new):
    return bool(old and new and new.startswith(old+":") and all(new.split(":")))


def relative_start(surface,at):
    weekdays={"一":0,"二":1,"三":2,"四":3,"五":4,"六":5,"日":6,"天":6}
    dt=datetime.fromtimestamp(at,timezone(timedelta(hours=8)))
    day=dt.replace(hour=0,minute=0,second=0,microsecond=0)
    if m:=re.search(r"(上|下)周([一二三四五六日天])",surface):
        return int((day+timedelta(days=(7 if m[1]=="下" else -7)+weekdays[m[2]]-dt.weekday())).timestamp())
    for word,delta in (("昨天",-1),("明天",1),("yesterday",-1),("tomorrow",1)):
        if word in surface.casefold():return int((day+timedelta(days=delta)).timestamp())
    return None


def compile_claim(c,span,recorded,cut):
    if c.contract_version not in REGISTRY or c.value_type not in VALUE_TYPES or c.predicate_class not in DOMAINS:
        raise ValueError("unknown extraction contract or semantic category")
    pos=offsets(span.full_text,c.quote,c.left_anchor,allow_question=c.claim_kind=="assistant_utterance" and span.speaker=="assistant")
    if pos is None:return None
    key=derive_slot_key(c.contract_version,c.predicate_class,c.value_type,c.quote,c.modality)
    cls=REGISTRY[2][key].predicate_class if key else c.predicate_class
    polarity="negate" if NEGATION.search(c.quote) else c.polarity
    change=intent(c.quote,c.update_intent)
    source=c.quote+" "+c.time_surface
    start=c.valid_from
    precision=c.time_precision
    if start is None:
        start=relative_start(source,span.created_at)
        if start is None:start=cut
        else:precision="exact"
    end=c.valid_to
    if PAST.search(source) and not re.search(r"现在|目前|currently|now",source,re.I):
        end=min(end,cut);start=c.valid_from if c.valid_from is not None and c.valid_from<end else -(2**62)
        precision="approx"
    if re.search(r"最近|recently",source,re.I):precision="approx"
    reported = c.subject=="self" and re.search(r"(?:^|[，。；！？,;!?])\s*(?:我(?:妈|爸|朋友|同事|亲戚)|朋友|同事|(?!我)[\u3400-\u9fff]{1,5})(?:跟我|对我)?(?:说|告诉我)[：:“‘「『]?\s*[我他她]|\b(?:she|he|my \w+) (?:said|told me)\b",c.quote,re.I)
    if c.subject=="self" and not reported:
        # An extractor may return only the quoted clause and omit the attribution.
        prefix=span.full_text[:pos[0]]
        reported=re.search(r"(?:^|[，。；！？,;!?])\s*(?:我(?:妈|爸|朋友|同事)|(?:朋友|同事|小[\u3400-\u9fff])|(?!我)[\u3400-\u9fff]{1,5})(?:跟我|对我)?(?:说|告诉我)[：:“‘「『\s]+$",prefix)
    return dict(char_start=pos[0],char_end=pos[1],quote=c.quote,modality=c.modality,subject=c.subject,
                predicate=c.predicate or cls,entity_key=c.entity_key,count_unit=c.count_unit,value_text=c.value_text,
                valid_from=start,valid_to=end,recorded_from=recorded,external_ref_span_id=c.external_ref_span_id,
                alias_group_id=c.alias_group_id,ambiguity_note="context_needed" if c.context_needed else None,contract_version=c.contract_version,claim_kind=c.claim_kind,
                polarity=polarity,epistemic='reported' if reported else c.epistemic,stance=c.stance,predicate_class=cls,slot_key=key,slot_owner=c.slot_owner,
                scope_key=scope(c.quote,span.session_id,c.scope_key),value_key=c.value_key,update_intent=change,time_precision=precision)

def forbidden_terms(quote):
    """Extract the object of a negative behavioral directive for a backend-only postcheck."""
    clauses=re.findall(r"(?:别|不要|不许)(?:再)?(?:让我|叫我|提醒我|对我说|跟我说|提起|说|喊|提)?([^，。；！？]+)",quote)
    clauses+=re.findall(r"(?:do not|don't) (?:mention|say|ask me about|remind me to) ([^.,;?!]+)",quote,re.I)
    terms=set()
    for clause in clauses:
        for term in re.split(r"[、/]|或者|或是|以及|\bor\b",clause):
            word=term.strip("“”‘’「」『』 ")
            if word:
                terms.add(word)
                bare=re.sub(r"^(?:问|猜|谈论|询问|播放|开启|打开)","",word)
                if len(bare)>=2:terms.add(bare)
    return tuple(sorted(terms))

def subject_is_mentioned(subject,quote):
    """Basic directly mentioned family, friends and pets. No cross-speaker identity inference."""
    if subject=="self":return True
    family=r"表哥|表姐|表弟|表妹|家人|父母|妈妈|母亲|爸爸|父亲|兄弟|姐妹|姐姐|哥哥|弟弟|妹妹|伴侣|丈夫|妻子|儿子|女儿|爷爷|奶奶|外婆|外公|\b(?:family|parent|mother|father|mom|dad|sister|brother|partner|spouse)\b"
    friends=r"朋友|好友|室友|同事|同学|\b(?:friend|roommate|colleague)\b"
    pets=r"宠物|我家的|我养的|猫|狗|兔|仓鼠|鹦鹉|\b(?:pet|cat|dog|rabbit)\b"
    kind,_,label=subject.partition(":")
    parts=label.split(":")
    if len(parts)>1 and any(re.search(r"[\u3400-\u9fff]",p) and p not in quote for p in parts[:-1]):return False
    label=parts[-1]
    pattern={"kin":family,"family":family,"pet":pets,"person":family+"|"+friends}.get(kind)
    if not pattern or not label or not re.search(pattern,quote,re.I):return False
    return not re.search(r"[\u3400-\u9fff]",label) or label in quote
