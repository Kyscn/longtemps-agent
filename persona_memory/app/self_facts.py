"""Keep explicit questions about a character's own life within the published evidence."""
import re
from persona_memory.affect_guard import FEELING_PATTERN, EMOTION_WORDS


FIELDS = {
    "生日": ("生日","出生日期","几月几日出生"),
    "年龄": ("年龄","几岁","多大年纪","哪年出生"),
    "出生地": ("出生地","在哪儿出生","在哪里出生","老家","家乡","故乡"),
    "童年": ("童年","小时候","从小","长大的地方"),
    "家庭": ("爸爸","妈妈","父亲","母亲","哥哥","姐姐","弟弟","妹妹","兄弟姐妹"),
    "上学经历": ("上学","毕业","读过的学校","上过的学校"),
}
MOOD = re.compile(r"(?:那|所以|说说|告诉我)?(?:你|您)(?:现在|今天|此刻|这会儿)?(?:的)?(?:是?什么(?:心情|情绪|感觉)|(?:心情|情绪|感觉)(?:现在|今天)?(?:怎么样|怎样|如何|好不好|还好吗|好吗|是什么|呢))")
MOOD_CHECK = re.compile(r"(?:那|所以)?(?:你|您)(?:现在|这会儿|此刻|刚刚)?(?:是不是|有没有|会不会|是|还|很|有点|觉得|感到)*(?P<label>" +
                        FEELING_PATTERN + r")(?:了|着)?(?:吗|么|了没有|对不对|对吧|[?？])")
WHY = r"(?:为什么(?:会这样|这么说)?|怎么回事|(?:是什么|什么)原因|原因(?:是什么|呢)?|(?:能|可以)(?:告诉我|说说)(?:原因|为什么)(?:吗|么)?)"
CAUSE_PREFIX = r"(?:那|到底|所以|能说说|告诉我)?(?:究竟|到底)?"
FEELING = r"(?:觉得|感到|这么|那么|有点|有些|很|会|有一点)*"
MOOD_WHY = re.compile(CAUSE_PREFIX + r"(?:你(?:现在|刚才)?(?:为什么|怎么会)(?:现在|刚才)?|为什么你(?:现在|刚才)?|是什么(?:原因)?让你)" + FEELING + r"(?P<label>" + FEELING_PATTERN + r")(?:了|的)?")
LABEL_CAUSE = re.compile(r"(?:那你|你)(?:现在|刚才)?"+FEELING+r"(?P<label>"+FEELING_PATTERN+r")(?:的原因(?:是什么|呢)?|是因为什么|是因为我说了(?:什么|哪句)话)")
SPEECH_CAUSE = re.compile(CAUSE_PREFIX + r"(?:是?我(?:刚才|刚刚|之前|以前|那会儿|当时)?(?:说(?:了|的|过)?|讲(?:了|的|过)?)?(?:什么|哪一?|哪几)(?:句(?:话)?|些?话|话|些话)?|(?:我说的)?(?:刚才)?(?:哪一?|哪几)句(?:话)?)(?:说的|才|会|能)?(?:让|使|惹|叫|害得)(?:你|您)" +
                          FEELING + r"(?P<label>" + FEELING_PATTERN + r"|这样)(?:了|的)?")
SHORT_WHY = re.compile(r"(?:那|所以)?(?:" + WHY + r"|(?:具体)?(?:是)?(?:我(?:刚才|刚刚|之前)?(?:说的|说过的|说了|说过)?)?(?:哪一?句(?:话)?|什么话)|(?:具体)?(?:原话|那句话)(?:是什么|呢)?)(?:呢)?")
STRENGTH = {"轻微":"有点","明显":"有些","强烈":"很"}
SHARED_ACTION = re.compile(r"(?:你|您|我们|咱们)(?:俩)?(?:昨天|前天|上午|下午|晚上|以前|之前|上次|那天|刚才|刚刚|曾经|有过|有没有|是不是|还记得|真的|已经|亲自|一起|给我|替我|帮我|和我|跟我|过来|去|在){0,7}(?P<act>晾|洗|喂|照顾|遛|探望|接送|寄|递给|看望|拥抱|看)(?:过|了|着)?(?:我的|我家那只|那只|那件|那场|那次|一场|一下)?(?P<obj>袜子|衣服|猫咪|小猫|猫|小狗|狗|病人|孩子|包裹|快递|信件|礼物|星星|日出|电影)")


_NOW = r"(?:那|所以|说说|告诉我)?(?:你|您)?(?:现在|今天|此刻|这会儿)?(?:的)?"
_COLLOQUIAL = re.compile(_NOW + r"(?:(?:心情|情绪|心境|感觉)(?:现在|今天)?(?:怎么样|怎样|如何|好不好|好点了吗|还好吗|好吗|是什么|呢)|(?:是?什么)(?:心情|情绪|感觉))")
_STATE = r"(?:不开心|不高兴|心(?:里|头|口)?(?:酸酸|闷闷|发酸|发紧|难受)|闷闷|闷闷不乐|心事重重|提不起劲|" + FEELING_PATTERN + r")"
_WHY_STATE = re.compile(r"(?:那|所以)?(?:你|您)?(?:现在|今天)?(?:为什么|为啥|怎么(?:会)?)(?:你|您)?"+FEELING+r"(?P<label>"+_STATE+r")(?:了|的)?")
_FOLLOW = re.compile(r"(?:那|所以)?(?:怎么了|谁(?:说|讲)的|哪(?:一|几)?句(?:话)?|为什么(?:会|这么|这样|呢|呀)?|怎么会(?:这样|呢)?|为啥(?:呢)?)(?:呢)?")
_CHANGE_TOPIC = re.compile(r"换个话题|不(?:想|要|再)(?:谈|聊)(?:这个|心情)")
_OTHER_SUBJECT = re.compile(r"(?:^|为什么|为啥|怎么(?:会)?)(?:我(?:自己|今天|现在|有点|心情|感觉|情绪)|他|她|别人|朋友|同事|我(?:的)?(?:妈妈|爸爸|朋友|同事))")


_INNER_FEELING = re.compile(r"心里|心头|心口|心底|胸口|心情|眼眶|发酸|发紧|发闷|酸涩|空落落|堵得慌|不好受|受伤|难受|(?:松|透)了?一?口气")


def expressed_mood(reply, labels=()):
    """Recognize first-person affect constructions, including novel descriptions."""
    return bool(reply and not _CHANGE_TOPIC.search(reply) and (
        any(label in reply for label in labels if label) or re.search(FEELING_PATTERN,reply)
        or _INNER_FEELING.search(reply)))


def mood_question(text, recent=(), labels=()):
    """A bare 'why?' refers only to the last completed mood exchange in this chat."""
    explicit_question=bool(re.search(r"[？?]\s*$",text))
    text=text.strip().rstrip("。！!？? ").rstrip("呀啊")
    suffix=re.search(r"[,，、。；;？?\s]*" + WHY + r"(?:呢)?$",text)
    base=(text[:suffix.start()] if suffix else text).strip()
    if re.fullmatch(r"(?:能否|能不能|可以|想)?(?:和我|跟我|给我)?(?:聊聊|说说|讲讲|谈谈|解释一下)(?:你|您)的(?:心情|情绪|感受)(?:的?原因)?(?:吗|么)?",base):
        return {"why":"原因" in base or bool(suffix),"label":""}
    if _COLLOQUIAL.fullmatch(base) or MOOD.fullmatch(base) or (base.endswith("呢") and MOOD.fullmatch(base[:-1])):
        return {"why":bool(suffix),"label":""}
    check=MOOD_CHECK.fullmatch(base) or ((explicit_question or suffix) and MOOD_CHECK.fullmatch(base+"？"))
    if check:
        return {"why":bool(suffix),"label":check["label"]}
    for pattern in (SPEECH_CAUSE,MOOD_WHY,LABEL_CAUSE):
        match=pattern.fullmatch(text)
        if match:
            label=match["label"]
            return {"why":True,"label":"" if label=="这样" else label}
    for label in labels:
        if not re.fullmatch(r"[\u3400-\u9fff]{2,4}",label):
            continue
        if re.fullmatch(r"(?:那|所以)?(?:你|您)?(?:现在|今天)?(?:为啥|为什么|怎么(?:会)?)(?:你|您)?"+FEELING+re.escape(label)+r"(?:了|的)?",text):
            return {"why":True,"label":label}
        if re.fullmatch(r"(?:你|您)(?:现在|今天)?(?:是不是|还|有点)?"+re.escape(label)+r"(?:吗|么|了没)",text):
            return {"why":False,"label":label}
    spoken = _WHY_STATE.fullmatch(text)
    if spoken:
        label = spoken["label"]
        return {"why":True,"label":label if label in EMOTION_WORDS else ""}
    if recent and not _OTHER_SUBJECT.search(text):
        prior = recent[-1]
        previous = prior.get("mood_question") or mood_question(prior.get("user_text",""))
        reply = prior.get("assistant_text","")
        # Stored rc.1 flags can also mark factual replies with an ordinary degree adverb.
        in_context = bool((previous or prior.get("expressed_mood") and expressed_mood(reply,labels))
                          and not _CHANGE_TOPIC.search(reply))
        # A request about wording after the actual question keeps its referent.
        lead = re.split(r"[？?。！!]\s*(?=(?:请|用|换|别|可以|能不能|不用|不要))",text,maxsplit=1)[0]
        if in_context and (SHORT_WHY.fullmatch(lead) or _FOLLOW.fullmatch(lead)
                or re.fullmatch(r"(?:为什么|为啥|怎么会)(?:这么|这样|那样|还|有点|那么|心里|觉得|感到|突然|忽然).{0,14}",text)):
            return {"why":True,"label":(previous or {}).get("label","")}
    return None


def mood_answer(question, voice, causes, session_id):
    labels={row["label"]:STRENGTH.get(row.get("degree"),"有点")+row["label"] for row in causes}
    if not labels:
        labels={label:STRENGTH[degree]+label for label,degree in
                re.findall(r"("+FEELING_PATTERN+r")（(轻微|明显|强烈)）",voice)}
    feeling="我现在"+"，也".join(labels.values()) if labels else "我现在挺平静的"
    label=question["label"]
    if not question["why"]:
        content=feeling
    elif label and label not in labels:
        content=feeling+"，我没有能对上「"+label+"」的那句话"
    elif not labels:
        content=feeling+"，没有哪件事还在影响我的心情"
    else:
        reasons={}
        for row in causes:
            if not label or row["label"]==label:
                key=(row["ref"],row["session_id"],row["quote"])
                reasons.setdefault(key,[]).append(labels[row["label"]])
        sentences=[]
        for (_,sid,quote),feelings in reasons.items():
            if quote:
                where="在另一段对话里" if sid!=session_id else "之前"
                sentences.append("你"+where+"说过「"+quote+"」，我听了"+"，也".join(feelings))
            else:
                sentences.append("我"+"，也".join(feelings)+"，具体是哪句话我没法核实")
        content="。".join(sentences) if sentences else feeling+"，具体是哪句话我没法核实"
    return {"kind":"self","status":"known","content":content}


def _mentions_shared_action(line, match):
    if "？" in line or "?" in line or re.search(r"如果|假设|虚构|我没|我没有|并没有",line):
        return False
    return bool(re.search(re.escape(match["act"]) + r".{0,12}" + re.escape(match["obj"]), line))


def answer(text, profile, public_items, *, recent=(), related=""):
    if not profile or re.search(r"假设|如果|虚构|编个|编一|编造一个|写(?:个|一段|一则).*故事|设定成",text):
        return None
    action = SHARED_ACTION.search(text)
    if action and re.search(r"(?:吗|么|没有|没|对吧|记得|有没有|是不是|[？?])", text):
        lines = [profile, related]
        lines.extend(item.get("text","") if isinstance(item,dict) else str(item) for item in public_items)
        lines.extend(turn.get("user_text","") for turn in recent if turn.get("origin") == "main")
        if not any(_mentions_shared_action(line,action) for line in lines if line):
            return {"kind":"self","status":"unknown","content":"我没有能确认这件事发生过的记录"}
    if (not re.search(r"(?:你|您)(?:的|是|在|有|今年|还记得自己|当年|从小|以前|几岁|多大|上过|读过|小时候|爸爸|妈妈|父亲|母亲|生日|老家|家乡|童年)",text)
            or re.search(r"(?:我|他|她|朋友)(?:的)?(?:爸爸|妈妈|父亲|母亲|生日|小时候|童年|老家|家乡|学校)",text)):
        return None
    for subject,words in FIELDS.items():
        if not any(word in text for word in words):
            continue
        # Compound questions and actual established details continue through the normal
        # character model. Unknown biographical facts get an explicit evidence limit.
        if any(word in profile for word in words) or len(re.split(r"[？?]",text.rstrip("？?")))>1:
            return None
        if subject=="年龄" and re.search(r"\d{1,3}\s*岁|[一二三四五六七八九十]+岁",profile):
            return None
        if any(any(word in str(item.get("text","") if isinstance(item,dict) else item) for word in words)
               for item in public_items):
            return None
        return {"kind":"self","status":"unknown","content":"关于我的"+subject+"，我还没有能确认的细节"}
    return None
