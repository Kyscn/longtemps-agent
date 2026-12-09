"""Language cues used after candidate authorization, on the visible literal text only."""
import re
from functools import lru_cache

STOP = frozenset("""a an the and or but so of in on to for from with at by as is are was were be been being
do does did have has had i me my mine you your yours we our it its their they them he she his her that
these those this what which who when where why how much many can could would should will tell please
我 你 的 了 是 在 多少 什么 哪些 怎么 如何 我的 你的 是否 一个 以及 有些""".split())
_ASK_ORIGINAL = re.compile(r"怎么问|如何问|当时.{0,4}(?:提问|问的)|问了什么|原话|what did i (?:ask|request)|how did i (?:ask|phrase)|my (?:original )?(?:question|request)", re.I)
_GREETING = re.compile(r"(?:[您你]好|嗨|哈[啰喽]|早安|晚安|谢谢|hello|hi|hey|thanks|thank you|good (?:morning|evening|afternoon))[\s,，!.！。]*", re.I)
_REQUEST = re.compile(r"^(?:please\s+)?(?:create|write|give me|tell me|help me|can you|could you)\b|^(?:帮我|请给我|请帮我|替我)")
_CURRENT = re.compile(r"\b(?:now|current(?:ly)?|latest|updated?|still|more frequently|previously|these days|most recent)\b|现在|目前|最新|如今|还是|以前.{0,10}现在|变化|更高|更频繁", re.I)
_VALUES = re.compile(r"\d+(?:[.,:/-]\d+)*[%％]?|\b(?:daily|weekly|monthly|annually|once|twice|every \w+)\b|每[天日周月年]|[一二三四五六七八九十两]+[次遍趟]", re.I)

_REFUSAL = re.compile(r"(?:(?:我(?:也|还)?|这里|目前|暂时|抱歉|对不起|实在|确实|并|还|也|没有相关记录[，, ]*)*"
                      r"(?:不(?:知道|清楚|记得)|记不清|(?:没(?:有)?|未)(?:找到|查到|检索到|看到|有)?(?:相关|这方面的|对应的)?(?:记忆|记录|信息|资料)|"
                      r"无法(?:确认|核实|确定))(?:啊|呢|了|这件事|你的偏好)*[。！!，,\s]*"
                      r"|(?:sorry[,\s]*)?i (?:do not|don't|cannot|can't) (?:know|recall|remember|find (?:a |any )?record)[.!\s]*)", re.I)


def original_question_query(query):
    return bool(re.fullmatch(r"(?:你(?:还)?记得)?我(?:之前|上次|刚才|当时|以前|原来)?(?:的原话)?"
                             r"(?:是)?(?:怎么问的|如何问的|问了什么(?:原话|问题)?|原话问了什么|问的原话是什么)"
                             r"(?:来着|呢|吗)?[？?。！!\s]*",query.strip()))


def pure_question(text):
    from ..consolidation.grounding import unpunctuated_question
    clauses=[s.strip() for s in re.split(r"[，,。；;！!\n]+",text) if s.strip()]
    return bool(clauses) and all(s.endswith(("?","？")) or unpunctuated_question(s) for s in clauses)


def prefetch_echo(memory, query):
    """An old question repeated verbatim, a punctuationless question, or a standalone refusal."""
    text=memory.get("body","").strip()
    if memory.get("assistant_record"):
        segments=[v.strip() for v in re.split(r"[。！？!?\n]+",text) if v.strip()]
        return bool(segments) and all(_REFUSAL.fullmatch(v) for v in segments)
    if not memory.get("user_record") or not pure_question(text):
        return False
    return not re.search(r"[?？]",text) or text.rstrip("？?。 ") == query.strip().rstrip("？?。 ")


def non_answering(memory, query):
    from .material import _sentences, literal_parts
    if _ASK_ORIGINAL.search(query):
        return False
    text = literal_parts({"text": memory.get("body", "")})[1].strip()
    spans = [text[a:b].strip().rstrip("”’」』\"'") for a,b in _sentences(text)]
    courtesy = re.compile(r"^(?:[您你]好|很荣幸|很高兴.{0,8}交流|(?:我|我们)?(?:想|希望)(?:了解|请教|问)(?:一下)?|(?:i|we)(?:'d| would)? (?:like|want) to (?:ask|know)|it(?:'s| is) a pleasure)",re.I)
    def empty_span(span):
        return (span.endswith(("?","？")) or pure_question(span) or _GREETING.fullmatch(span) or courtesy.match(span)
                or memory.get("assistant_record") and _REFUSAL.fullmatch(span))
    if spans and all(empty_span(s) for s in spans):
        return True
    return bool(memory.get("user_record") and len(text.encode()) <= 80 and _REQUEST.match(text.lower())
                and not _VALUES.search(text) and not re.search(r"\s[A-Z][a-z]+\b|\b\w+[A-Z]\w*", text[1:]))

_QUANTITY = re.compile(r"\b(?:how (?:many|much|often)|more frequently|frequency|total count)\b|多少|多久|几[个种次只条]|频率",re.I)
_VALUE_SENTENCE = re.compile(r"\d+(?:[.,]\d+)*|\b(?:once|twice|(?:one|two|three|four|five|six|seven|eight|nine|ten) times?|every (?:other )?\w+)\b|每[天日周月年]|[一二三四五六七八九十两]+次",re.I)

def quantitative_words(question,body):
    from .lexical import terms
    from .material import _sentences
    if not _QUANTITY.search(question): return set()
    words = {singular(w) for w in terms(question)} - _GENERIC - {"local","previously","now"}
    hits=set()
    for a,b in _sentences(body):
        sentence=body[a:b].strip()
        if not sentence.endswith(("?","？")) and _VALUE_SENTENCE.search(sentence):
            hits.update(words.intersection(singular(w) for w in terms(sentence)))
    return hits

_RATE_QUERY=re.compile(r"\bhow often\b|\b(?:more|less) frequently\b|\bfrequency\b|频率|多久.{0,18}[次回]|多长时间.{0,18}[次回]",re.I)
_RATE=re.compile(r"\b(?:daily|weekly|monthly|annually|fortnightly|every (?:other |two )?(?:day|week|month|year)|(?:once|twice|(?:\d+|one|two|three|four|five|six|seven) times?) (?:a|per|each) (?:day|week|month|year))\b|每(?:隔?[一二三四五六七八九十两\d]+)?[天日周月年]|一[周天月].{0,3}次",re.I)
_WEEKDAY=re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days\b|(?:周|星期)[一二三四五六日天]",re.I)

def rate_question(text):
    return bool(_RATE_QUERY.search(text))

def compares_periods(text):
    return (bool(re.search(r"\b(?:previously|before|former(?:ly)?|used to|originally|initially)\b|以前|过去|原先|从前|先前",text,re.I))
            and current_query(text))

def measurements(query,body):
    """Subject words and explicit quantities asserted in the same sentence."""
    from .lexical import terms
    from .material import _sentences
    if not _QUANTITY.search(query): return set(),set()
    rate=rate_question(query)
    words={singular(t) for t in terms(query)} - _GENERIC - {"local","previously","now","often","频率","现在","以前","当地","多久"}
    hits,values=set(),set()
    for a,b in _sentences(body):
        s=body[a:b].strip()
        if s.endswith(("?","？")):continue
        topic=words.intersection(singular(t) for t in terms(s))
        if not topic:continue
        if rate:
            found=set(t.casefold() for t in _RATE.findall(s))
            days=set(_WEEKDAY.findall(s))
            if len(days)>1:found.add("/".join(sorted(days)))
        else:
            found=set(re.findall(r"(?<![A-Za-z0-9_])\d+(?:[.,]\d+)*(?![A-Za-z0-9_])",s))
        if found:
            hits.update(topic)
            values.update(found)
    return hits,values

def section_focus(query, body):
    from .lexical import terms
    words = set(terms(query)) - STOP
    for m in re.finditer(r"(?:^|\n)\s*(?:[*#-]+\s*)?([A-Za-z][A-Za-z -]{1,30})\s*[:：]\s*\S",body):
        label = set(terms(m[1])) - STOP
        if label and label<=words:
            return True
    return False

def identifier_context(query, body):
    """Keep a literal neighboring clause when another object's identifier would answer the question."""
    if not re.search(r"\b(?:name of|name was|name is|called|named)\b|叫什么|名字|名称",query,re.I): return body
    conflict=re.search(r"(?i:\b(?:name\s+(?:is|was)|named|called)\s+)([A-Z][\w'-]{1,30})|(?:名叫|名字是|叫作|取名为)[「“]?([\u3400-\u9fff]{2,8})",body)
    if not conflict: return body
    value=next(v for v in conflict.groups() if v)
    clauses=[match.group().strip() for match in re.finditer(r"[^,，。！？!?\n;；.]+[。！？!?.]?",body)]
    safe=[v for v in clauses if v and value.casefold() not in v.casefold()]
    if safe:
        return max(safe,key=lambda v:(v.endswith((".","。","!","！")),len(v)))
    return body[:conflict.start()].strip(" ,，：:") or body[:conflict.start(1 if conflict[1] else 2)].strip()

def object_focus(query):
    m = re.search(r"(?:什么|哪种|哪一款|哪个|哪一项)([\u3400-\u9fff]{2,8})[呢吗呀？?。]*$",query)
    return m[1].rstrip("呢吗呀") if m else ""

def current_query(text):
    return bool(_CURRENT.search(text))

def timeline_date(memory):
    source = memory.get("source") or {}
    return str(memory.get("event_date") or memory.get("spoken_date") or
               (source.get("at") if isinstance(source, dict) else "") or
               memory.get("first_user_evidence_at") or memory.get("last_reconfirmed_at") or "")[:10]

def evolving(a, b):
    if min(a.rel_tier, b.rel_tier) < 2:
        return False
    left, right = a.memory, b.memory
    first, second = timeline_date(left), timeline_date(right)
    if first and second and first != second:
        return True
    def origins(m):
        source = m.get("source") or {}
        exact = set(m.get("evidence_refs") or ()) | {source[k] for k in ("ref","turn_ref") if isinstance(source,dict) and source.get(k)}
        return exact or ({source["session_id"]} if isinstance(source,dict) and source.get("session_id") else set())
    av, bv = set(_VALUES.findall(left.get("body", ""))), set(_VALUES.findall(right.get("body", "")))
    ar, br = origins(left), origins(right)
    return bool(ar and br and ar.isdisjoint(br) and av and bv and av != bv)

# Grammatical heads that denote a unit, relation or abstraction rather than a particular object.
_GENERIC = STOP | set("""time day week month year hour minute thing item way reason question answer name title job
career relationship hobby achievement goal experience kind type sort activity work task plan collection life family
routine friend parent mother father number total cost budget price frequency size color subject advice preference
occasion visit event trip place city area session project first last best favorite favourite current old new own
monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september
october november december based according during since after before between while which when where who how
previous previously recently ago again ever still more else often yet there here yes no us""".split())
_CJK_ABSTRACT = re.compile(r"次|天|[年月日时周]|事|方式|原因|问题|职业|关系|爱好|成就|称号|身份|称谓|衔|名字|名称|时间|习惯|朋友|经历|家人|工作|目标|计划|活动|生活|情况|东西|数量|安排|项目|做法|想法|方法|地方|最|第|哪|多少|什么")
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-'][A-Za-z0-9]+)*")
_BOUNDARY = set("did do does is are was were had have has to from in on at for by after before that which who when where and or with of during since can could would should will about as named called cost weigh last ago".split())
_MODIFIER = set("new old current former first last recent previous personal favorite favourite own small large big little signed different other additional total".split())

def singular(s):
    s = s.casefold().removesuffix("'s").removesuffix("’s")
    if s=="species": return s
    if len(s)>4 and s.endswith("ies"): return s[:-3]+"y"
    if s.endswith(("ches","shes","xes","zes","sses")): return s[:-2]
    return s[:-1] if len(s)>3 and s.endswith("s") and not s.endswith(("ss","us","is")) else s

@lru_cache(maxsize=512)
def query_anchors(query):
    # Titles and explicit long-form/acronym pairs have several valid surface
    # forms. Individual capitalized words inside them cannot prove a mismatch.
    query = re.sub(r"“[^”]+”|「[^」]+」|\"[^\"]+\"|(?<!\w)'[^'\n]+?'(?!\w)",lambda m:" "*len(m[0]),query)
    query = re.sub(r"(?:[A-Z][\w-]*\s+)+[A-Z][\w-]*\s*[(（][A-Z][A-Z0-9-]+[)）]",lambda m:" "*len(m[0]),query)
    tokens = list(_TOKEN.finditer(query))
    proper, objects = [], []
    for i,t in enumerate(tokens):
        w=t[0]
        initial = not query[:t.start()].strip() or bool(re.search(r"[.!?。！？]\s*$",query[:t.start()]))
        if (not initial or re.search(r"[a-z][A-Z]",w)) and (w[0].isupper() or re.search(r"[a-z][A-Z]",w)) and len(w)>1 and singular(w) not in _GENERIC:
            proper.append(w)
        owner = w.lower()=="my"
        quantity = w.lower()=="many" and i and tokens[i-1][0].lower()=="how"
        if not (owner or quantity): continue
        phrase=[]
        for nxt in tokens[i+1:i+6]:
            if not re.fullmatch(r"\s+",query[(phrase[-1] if phrase else t).end():nxt.start()]): break
            if nxt[0].lower() in _BOUNDARY: break
            phrase.append(nxt)
        if phrase:
            head = phrase[-1][0]
            if (singular(head) not in _GENERIC and head.lower() not in _MODIFIER and
                    not head.lower().endswith(("ing","tion","ment","ness","ity","ly")) and
                    (quantity or all(m[0].lower() in _MODIFIER for m in phrase[:-1]) or any(m[0][0].isupper() or re.search(r"[a-z][A-Z]",m[0]) for m in phrase[:-1]))):
                objects.append(head)
    for m in re.finditer(r"(?:多少[个只条台辆本张枚支座双套把颗]|几[个只条台辆本张枚支座双套把颗]|我的)([\u3400-\u9fff]{2,16})",query):
        noun=re.split(r"的|叫|是|有|在|要|被|买|用|到|为|放|花|去|和|与|曾|都|已|最|能|会|可|又|还|多|[吗呢]",m[1],maxsplit=1)[0]
        noun=re.sub(r"^(?:签名|亲笔签名|手写|手工|特制|定制|进口|国产|彩色|黑白|新买|新的|旧的|大型|小型)","",noun)
        if 2<=len(noun)<=5 and not _CJK_ABSTRACT.search(noun): objects.append(noun)
    return tuple(dict.fromkeys(proper or objects))[:2]

def mentions(anchor, text):
    if not anchor.isascii():
        return anchor.casefold() in text.casefold()
    word = singular(anchor)
    return any(singular(t[0])==word for t in _TOKEN.finditer(text))

def unmatched(query, items, background=""):
    if not items: return []
    text = "\n".join([*(item.get("text","") for item in items), background])
    return [a for a in query_anchors(query) if not mentions(a,text)]

def warning_line(query, anchors):
    if not anchors: return ""
    if re.search(r"[\u3400-\u9fff]",query):
        return "注意：已核实记录未出现「"+"、".join(anchors[:2])+"」，切勿用其他相近事物替代作答。"
    return 'Note: verified records do not mention "'+'", "'.join(anchors[:2])+'"; do not substitute similar items.'


def hot_text(hot, items, *, prepared=None, tool=None):
    from .material import compact_line, shared_project, visible_text, _scope_lines, _json_line
    receipts = [prepared or {"public_items":items}]
    if tool is not None:
        receipts.append(tool)
    lines, raw = [], []
    for receipt in receipts:
        group = receipt.get("public_items",[])
        project = shared_project(group)
        facts = _scope_lines(receipt)
        facts.extend(filter(None,(compact_line(i,project) for i in group)))
        if not facts and receipt.get("conversation_recall"):
            facts.append(_json_line({"核实范围":visible_text(receipt["conversation_recall"])}))
        related = visible_text(receipt.get("related_memory"))
        prefix = "本对话中用户刚说过："
        if related.startswith(prefix):
            facts.append(_json_line({"说话人":"用户","范围":"同对话刚说过的内容，未包含未提及的细节","原话":related[len(prefix):]}))
        elif related and not facts:
            facts.append(_json_line({"关联材料":related}))
        lines.extend(facts)
        raw.extend(visible_text(i.get("text",i.get("body"))) for i in group)
    verified = "\n".join([*lines,*raw])
    main = "\n".join(lines)
    if receipts[0].get("pending_field_lookup"):
        return main
    ids = {i.get("memory_id") for i in items}
    bodies, cues = set(), []
    packet = ""
    count = 0
    header = "【热记忆参考】\n非本轮提问，仅作背景与高危提醒。若未直接回答本轮问题，严禁硬套。"
    rows = sorted(hot,key=lambda r:-(2*int(r.get("high_risk") is True)+int(r.get("pinned") is True)))
    for row in rows:
        body = visible_text(row.get("body"))
        mid = row.get("memory_id")
        if not body or not mid or mid in ids or body in bodies or body in verified:
            continue
        prefix = (packet or header)+"\n过往背景："
        short = body
        if len((prefix+short).encode())>300:
            clause = re.match(r"^.*?[。！？!?；;]",body)
            short = visible_text(row.get("compact_body")) if row.get("tail_class")=="interaction" else clause[0] if clause else ""
        if not short or len((prefix+short).encode())>300:
            continue
        packet = prefix+short
        ids.add(mid)
        bodies.add(body)
        match = re.fullmatch(r'(?:〔用户发言〕)?我(?!们|俩)([^我你您“”「」『』"\n。！？?!；;：:]{1,40}[。！!]?)',short)
        if match:
            cues.append("向用户复述：你"+match[1])
        count += 1
        if count==3:
            break
    for cue in dict.fromkeys(cues):
        if len((packet+"\n"+cue).encode())<=300:
            packet+="\n"+cue
    return "\n".join(filter(None,(main,packet)))
