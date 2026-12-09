"""Segment retrieval clues without a dictionary of particular users, places or fixtures."""
import re


_FILLER = re.compile(r"请(?:问|帮我|列出)|还记得|记不记得|我(?:自己|亲自|亲口)|说过|提过|告诉过|之前|上一次|上次|上回|那次|那回|当时|这次|到底|具体|怎么(?:样)?|怎样|什么|多少|哪些|哪[个里儿家]|有没?有|是不是|是否|有效|办法|来着|几个|几点|的|了|吗|呢|呀")
_CHUNKS = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[-_][a-z0-9]+)*", re.I)
_QUESTION = re.compile(r"[?？]|什么|啥|哪|何时|如何|怎样|怎么|多少|几[点号]|谁|吗|没(?:说|提)")
_ANCHOR = re.compile(r"上[次回周]|之前|以前|当天|当时|那[回次天]|记得|记不记得|曾经|原来|前几天|我(?:的|们|在|那|家|自己|亲自|亲口)|(?:跟|和|对)你|那[个只件]|这次|具体|后来|你没说|(?:收|放|约|定|藏)?在哪|叫什么|定在几点|是什么(?:颜色|样子|名字|位置)|哪[个处边].{1,8}(?:见面|碰头|集合)")
_GENERIC = re.compile(r"(?:写|编|创作).{0,16}(?:故事|谜|诗|童话|笑话)|假如|假设|要是|如果|随便(?:聊|说)|聊点什么|你感觉怎么样")


def terms(text):
    tokens = []
    for part in _CHUNKS.findall(_FILLER.sub(" ", text.casefold())):
        if part.isascii():
            tokens.append(part)
        else:
            for width in (2, 3):
                tokens.extend(part[i:i+width] for i in range(len(part)-width+1))
    return list(dict.fromkeys(tokens))


_SOCIAL=re.compile(r"\s*(?:(?:[你您]好|早[安啊]|晚安|[早晚上下午中午]+好|在吗|嗯+|哦+|好的?|谢谢|多谢|哈+|嗨+)[呀啊呢啦哟~～！。？!?\s]*)+")
_MOOD=re.compile(r"(?:我(?:现在|今天|真的|感到|觉得|好|很|挺|特别|有点|有些|不太|太)*)(?:开心|难过|高兴|欣喜|失落|伤心|低落|难受|生气|沮丧|烦躁)(?:了|啊|呀|呢)*[。！!]*")
AGENDA_LIST = r"有(?:什么|啥|哪些)(?:[^，,。？！?!；;\s]{1,12}的)?(?:事情?|安排|计划|日程|待办|经历)"
_SCHEDULE=re.compile(AGENDA_LIST + r"|(?:(?:接下来|现在|今天|明天|待会儿?)(?:该|要|得)?(?:干嘛|做什么|干什么)|(?:我的|近期|最近|今日|今天|明天).{0,4}(?:安排|计划|日程)(?:[呢吗？?！!。]|$))")

_AGENDA_NOUN = re.compile(r"安排|计划|日程|待办")
_AGENDA_REQUEST = re.compile(r"哪些|哪几(?:件|项|个)|有什么|有啥|(?:核对|查看|查一下|列出|列一下)|轮到谁")
_AGENDA_OWNER_TIME = re.compile(r"今天|明天|后天|今日|本周|下周|周[一二三四五六日天]|轮到我|我自己|我(?:要|得)?亲自|我的")


def agenda_question(text):
    return bool(_SCHEDULE.search(text) or (_AGENDA_NOUN.search(text) and _AGENDA_REQUEST.search(text)
                                           and _AGENDA_OWNER_TIME.search(text)))

# These utterances can contain a real object while deferring, quoting or merely appraising it.
_NO_LOOKUP = re.compile(r"(?:我(?:已经)?知道(?:是谁|谁).{0,8}说的|再说[吧。！!]*$|[？?]\s*(?:再|还要|然后|顺便)|(?:我喜欢|我欣赏)[「“『].+[」”』]这句|(?:真|挺|很好|非常)(?:好看|漂亮|不错)[啊呀呢。！!]*$|天气(?:很|真|挺)?(?:不错|好极了)[啊呀呢。！!]*$)")
def recall_target(text):
    from persona_memory.consolidation.grounding import _RELATION
    clean=text.strip()
    if (not _QUESTION.search(clean) and not _ANCHOR.search(clean)
            and re.search(r"(?:真|很|挺|太|非常)(?:好|美|漂亮|舒服|暖和)[啊呀呢了。！!\s]*$|"
                          r"^(?:我)?(?:(?:刚刚?|刚才)?(?:下班|出门|回家|散步)|刚刚?|刚才|路上)(?:时|后|途中)?[，,\s]*(?:(?:我)?(?:抬头|低头))?(?:看|听|闻)(?:到|见)", clean)):
        return False
    return bool(clean and not _GENERIC.search(clean) and not _SOCIAL.fullmatch(clean)
                and not _MOOD.fullmatch(clean) and not _RELATION.fullmatch(clean.rstrip("。！？!?"))
                and not _NO_LOOKUP.search(clean) and terms(clean))

def contextual_question(text):
    """Existing hybrid queries retain their original relevance calibration."""
    return bool(_QUESTION.search(text) and _ANCHOR.search(text))


_NAMED_EPISODE = re.compile(
    r"(?:关于|说到|提起|说起|谈到|回忆|记得|想起|回顾)\s*[「“]?"
    r"([\w·-]{2,36}?)[」”]?\s*(?:的)?(?:那次|那回|上次|上回)"
)


def episode_subject(text):
    match = _NAMED_EPISODE.search(text)
    if match and not re.search(r"那[个件家次回]|这[个件家]|什么|哪[个家]|当时|以前|之前|那时候|我们|咱们",match[1]):
        return match[1].removesuffix("的")
    return None


_CLAUSE_START = re.compile(r"^(?:想|看|找|听|写|画|学|问|等|吃|用|打|查|回|去|到|做|准备|开始|[这那](?:[个只件本条张次种些位家]))")
_NON_ENTITY = re.compile(
    r"今天|昨天|明天|之前|之后|以前|以后|最近|现在|目前|上周|上月|去年|前几|个月|年前|天后|"
    r"当地|本地|附近|周边|这边|那边|朋友|同事|同学|家人|"
    r"[我你他她它咱了着过]|关于|方面|感觉|有点|有些|开始|一次|多久|是否|没有|已经|哪|什么|谁|几|怎么|多少|这里|那里")


def entity_hints(text):
    # Object/place phrases are hints for ranking. Only verified owners may answer a named field.
    if subject := episode_subject(text):
        return [subject]
    phrases = re.findall(r"(?:我在|上次在|那次在|(?<!现)在|关于)([\u3400-\u9fffA-Za-z0-9·]{2,14}?)(?:时|做|的|，|[,。？?])",text)
    hints=[re.sub(r"(?:点|买|吃|取|订|选|用|见|做)$","",p) for p in phrases
           if len(p) <= 7 and not _CLAUSE_START.search(p) and not _NON_ENTITY.search(p)]
    owner=re.match(r"^([\w·]{2,16}?)那边的",text)
    if owner:
        hints.append(owner[1])
    return [p for p in hints if len(p)>=2]
