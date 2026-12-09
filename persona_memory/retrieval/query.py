"""Build retrieval clues from the current utterance and up to two completed public turns."""

import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .lexical import AGENDA_LIST, agenda_question, entity_hints, episode_subject


_TOPIC_ROWS = json.loads(Path(__file__).with_name("topics.json").read_text("utf-8"))["topics"]
_TOPIC_BY_ALIAS = {
    alias: row["key"] for row in _TOPIC_ROWS for alias in (row["key"], *row["aliases"])
}
_REF = re.compile(r"那(?:一?[家次个天条道只]|里)|这(?:家店|个地方|道菜)|它(?:叫|的)|刚才那")
_ASKED = (
    ("owner_surname", r"(?:老板|店主|店长|掌柜).{0,5}(?:姓什么|姓啥|贵姓|姓氏)"),
    ("event_date", r"哪(?:一)?天|几月几[日号]|什么(?:日子|时候)|什么日期|日期是"),
    ("venue_name", r"(?:店|面馆|餐[厅馆]|饭店|地方|馆子).{0,8}(?:叫什么|叫啥|名[字称]|叫怎么)|(?:哪家|店名|馆名)|在哪里(?:吃|用餐)"),
    ("user_reported_taste", r"(?:味道|口味|汤).{0,6}(?:如何|怎么样|怎样|咸不咸)"),
)
_OPEN_QUESTION = re.compile(r"吃(?:点|些)?什么|有(?:什么|哪些).{0,10}(?:推荐|建议)|"
                            r"(?:帮我|想请你)(?:选|挑|推荐|建议|讲解|解释)|推荐(?:一|个|些)|"
                            r"怎么(?:选|挑|安排|做|学|讲|理解|解释)|聊聊|讲讲|说说|去哪[儿里]?好")
_RECOMMEND = re.compile(r"(?:推荐|建议|帮我[选挑]|[选挑]择?)(?:去|吃|一家|一下|哪|一[个道些]|什么)|"
                        r"^(?:请(?:你)?|能否|能不能)?(?:给我|帮我|为我)?(?:推荐|建议)|哪(?:一)?家.{0,8}(?:推荐|好吃|值得去|比较好|合适)")
_PAST = re.compile(r"上次|上回|上周|上个月|当时|之前|以前|昨天|前天|记得")
_STANDING_QUESTION = re.compile(r"(?:有什么|什么|哪些|记得|之前的|以前的).{0,8}(?:约定|规则|要求)")
_EXPLICIT_RECALL = re.compile(r"还记得|记不记得|记得.{0,8}吗|(?:那次|上次|当时|之前).{0,18}(?:什么|哪|怎么|谁|多少)")
_USER_SUBJECT = r"(?<![跟和向对替帮问])我(?:亲口|亲自|自己|本人|还|曾经?|之前|以前|当时|上次|也|平时|一般|通常|一向|最|比较)*"
_OWN_WORDS = re.compile(_USER_SUBJECT +
                        r"(?:(?:和|跟|向|对)你)?(?:说(?:过|的)|提(?:过|到过?|起过?)|讲(?:过|的)|告诉(?:过你|你的))"
                        r"|我(?:的)?原话")
_OWN_PREFERENCE = re.compile(_USER_SUBJECT + r"(?:喜欢|偏好|习惯|爱吃|爱用|讨厌|不喜欢|偏爱|更常用)"
                             r"|我(?:自己|本人)?的[^，,。！？!?；;]{1,18}?(?:是(?:什么|谁|多少|哪)|叫什么|是哪)")
_ASK_SPEAKER = re.compile(r"谁(?:说|讲|提)|(?:是我|我说的).{0,14}还是(?:你|别人)|是你.{0,14}还是我")


_USER_RECALLED = re.compile(
    r"^(?:(?:你)?(?:还记得|记不记得)[，,\s]*)?我(?:还|曾经|之前|上次)?"
    r"(?:(?:和|跟|对|向)你(?:说过|讲过|提过|提到过|说起过)|告诉过你|提过|提起过|说起过?|说过)")
_FACT_QUESTION = re.compile(r"(?:叫(?:做|作)?(?:什么|啥)(?:名[字称]?)?|(?:是|有)(?:什么|谁|啥)|"
                            r"名[字称](?:是|叫)(?:什么|啥)|是哪(?:一)?[个只件种位])"
                            r"(?=(?:来着|呢|呀|啊|吗|[，,。；;？?！!\s]|$))")
_COMPANION = re.compile(r"另(?:外)?一[个只种件位本艘辆台把条家]|其余的")
_CLUE_PREFIX = re.compile(r"^(?:关于|有)?(?:那一?|这一?|一)[只件本艘辆台把棵株条盆位个家种架]")
_SHARED = re.compile(r"(?:我们|咱们).{0,8}(?:上回|上次|那次|一起|一同)|(?:上回|上次|那次).{0,4}(?:我们|咱们)")
_PERIOD_SUMMARY = re.compile(r"做过什么|做了什么|发生(?:过|了)?什么|都去过哪|" + AGENDA_LIST)
_REVIEW = re.compile(r"回顾|回忆")
_PERIOD_QUESTION = re.compile(_PERIOD_SUMMARY.pattern + "|" + _REVIEW.pattern)
_QUESTION = re.compile(r"哪|几|多少|谁|什么|何时|何处|怎么|[?？]|吗|查一下|帮我查|告诉我")
_BARE_PERIOD = re.compile(r"\s*(?:上周[一二三四五六日天]?|上月|上个月|去年|昨天|前天|近\d+天|\d{4}-\d\d?-\d\d?)\s*[呢吗？?！!。]*\s*")
_SCENE = re.compile(r"(?:[汤菜面粥饭](?:太|很|偏|过|有点)[咸辣甜酸苦淡]|鸟群|雁群|鹭群|日出|落日|手算例子)")
_PLACE_TYPE = r"(?:面馆|餐厅|饭店|湿地|观鸟点|公园|书店)"
_BARE_PLACE = re.compile(r"([\u4e00-\u9fff]{2,8}?" + _PLACE_TYPE + ")")
_PLACE = re.compile(r"(?:在|到了|去了|去过|去|路过|提到|说起|还是|和)"
                    r"((?:(?!在|去)[\u4e00-\u9fff]){2,8}?" + _PLACE_TYPE + ")")
_GENERIC = re.compile(r"那|这|某|哪|附近|当地|本地|周边|朋友|同事|同学|家人|之前|上次|我们|咱们|我|有家|一家|昨天|明天|今天|的")
_DATE = re.compile(r"(?<!\d)(\d{4})(?:-|/|年)(\d{1,2})(?:-|/|月)(\d{1,2})(?:日|号)?(?!\d)")
_RELATIVE = re.compile(r"(上周|上星期|这周|本周|本星期|下周|下星期|(?:周|星期)(?=[一二三四五六日天]))([一二三四五六日天])?|"
                       r"(?:最近|近|过去)(\d{1,3})天|上个月|上月|本月|这个月|昨日|昨天|前天|今日|今天|明天|后天|明早|明晚")
_WEEKDAY = "一二三四五六日"
_UNRESOLVED_DATE = re.compile(r"上(?:个)?月|去[年秋冬春夏]|前年|(?:前几|最近几)天|那周|\d+月\d+[号日]|上季度")
_DENY = re.compile(r"(?:不要|不能|不想|别|拒绝|不|忌)(?:再)?(?:选|点|吃|推荐)?(?:带)?辣")
_AFFIRM = re.compile(r"(?:想吃|要吃|必须吃|一定要吃)(?:很|特别|带)?辣")


def _asks_about_user(text):
    # Pronouns inside a quotation belong to its author, not necessarily to the user.
    outer = re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|‘[^’]*’', "…", text)
    question = _QUESTION.search(outer) or re.search(r"如何|怎样", outer)
    last = re.split(r"[，,。；;]", outer)[-1].strip()
    if re.match(r"(?:那(?:么)?|而)?你(?:自己|本人|平时|一般|最|通常|更)*(?:喜欢|偏好|习惯|爱吃|偏爱)", last):
        return False
    return bool(question and not _ASK_SPEAKER.search(outer)
                and (_OWN_WORDS.search(outer) or _OWN_PREFERENCE.search(outer)))


def _strings(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(s.strip() for s in value if isinstance(s, str) and s.strip()))


def _topics(text):
    return list(dict.fromkeys(key for alias, key in _TOPIC_BY_ALIAS.items() if alias in text))


def _names(text):
    names = []
    for phrase in re.split(r"[，。！？、\s]", text):
        phrase = re.sub(r"^(?:(?:请|再|帮我|我们|麻烦|继续|连续|持续|深度|深入|仔细)*回忆(?:一下|关于)?)","",phrase)
        anchors = list(_PLACE.finditer(phrase))
        bare = _BARE_PLACE.match(phrase)
        if bare and not _GENERIC.search(bare[1]) and (not anchors or bare.end() <= anchors[0].end()):
            # A bare proper name may itself contain an introducer, e.g. 清和桥面馆.
            if not re.search(r"^(?:在|到了|去了|去|路过|提到|说起)", phrase) and not re.search(r"在|去", bare[1]):
                names.append(bare[1])
                anchors = [m for m in anchors if m.start() >= bare.end()]
        names.extend(m[1] for m in anchors if not _GENERIC.search(m[1]))
    return names


_LOCATION_POSTPOSITION = re.compile(
    r"(?:从|在|到|向|往|由)\s*(?!那[里边]|这[里边]|哪[里边])"
    r"(?:[\u3400-\u9fff]{1,10}|[A-Za-z][\w·'-]*(?:[ \t]+[A-Za-z][\w·'-]*){0,2})\s*$")
_RELATIVE_OBJECT = re.compile(r"那一?[个只条家次道]$")


def _needs_antecedent(text, match):
    before = text[:match.start()]
    if match[0] == "那里" and _LOCATION_POSTPOSITION.search(before):
        return False
    tail = text[match.end():].lstrip()
    headless = not tail or re.match(r"[，,。；;！？!?、的呢吗呀啊也是]|(?:还有|以及)", tail)
    if headless and _RELATIVE_OBJECT.fullmatch(match[0]) and before.endswith("的"):
        clause = re.split(r"[。！？!?；;，,]", before[:-1])[-1].strip()
        # A descriptive relative clause supplies its own restriction. Short deictic
        # references such as “上次的那个” still need an earlier discourse referent.
        if len(clause) >= 3 and not re.fullmatch(r"(?:[我你他她]们?|[上那这]次|之前|刚才|当时|说|提到|说过)+", clause):
            return False
    return True


def _recent_turns(history):
    """Paired turn records and alternating public message rows share a two-turn window."""
    turns = []
    for row in history or ():
        if isinstance(row, str):
            row = {"user_text": row}
        if not isinstance(row, dict) or row.get("origin", "main") != "main":
            continue
        if (row.get("completed", True) is False or row.get("public", True) is False
                or row.get("visibility", "public") != "public"):
            continue
        role = row.get("role", row.get("speaker"))
        if role not in (None, "user", "assistant"):
            continue
        paired = isinstance(row.get("user_text"), str)
        fields = ("user_text", "public_answer", "assistant_text") if paired else ("text", "content")
        parts = [row[k] for k in fields if isinstance(row.get(k), str)]
        text = "，".join(parts)
        entry = {
            "entities": _strings(row.get("entities")) or _names(text),
            "scene_cues": _strings([*_strings(row.get("scene_cues")), *_SCENE.findall(text)]),
            "topics": _topics(text),
        }
        if role == "assistant" and not paired:
            if turns and turns[-1][0] == "user":
                for key, values in entry.items():
                    turns[-1][1][key].extend(values)
            continue
        turns.append((None if paired else role, entry))
    return [entry for _, entry in turns[-2:]]


def _timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value
    return None


def _interval(start, end, tz):
    return {"from_inclusive": datetime.combine(start, time.min, tz).isoformat(),
            "to_exclusive": datetime.combine(end, time.min, tz).isoformat()}


def _relative_dates(match, today):
    word, weekday, days = match.groups()
    if word:
        monday = today - timedelta(days=today.weekday())
        start = monday + timedelta(days=7 * {"上": -1, "下": 1}.get(word[0], 0))
        if weekday:
            start += timedelta(days=_WEEKDAY.index(weekday.replace("天", "日")))
            return start, start + timedelta(days=1)
        return start, start + timedelta(days=7)
    if days:
        if int(days) < 1:
            raise ValueError("a period in days must be positive")
        return today - timedelta(days=int(days) - 1), today + timedelta(days=1)
    literal = match.group()
    if literal.endswith("月"):
        first = today.replace(day=1)
        if literal.startswith("上"):
            return (first - timedelta(days=1)).replace(day=1), first
        return first, (first + timedelta(days=31)).replace(day=1)
    start = today + timedelta(days={"前天": -2, "昨日": -1, "昨天": -1, "明天": 1, "明早": 1, "明晚": 1, "后天": 2}.get(literal, 0))
    return start, start + timedelta(days=1)


def _window(text, slots, historical, local_agenda):
    supplied = slots.get("time_window")
    fallback = None
    if supplied is not None:
        if isinstance(supplied, dict):
            start, end = (_timestamp(supplied.get(k)) for k in ("from_inclusive", "to_exclusive"))
            if start and end and start < end:
                fallback = {"from_inclusive": start.isoformat(), "to_exclusive": end.isoformat()}
    matches = list(_DATE.finditer(text))
    relative = list(_RELATIVE.finditer(text)) if historical else []
    if not matches and not relative:
        unresolved = supplied is not None or (historical and bool(_UNRESOLVED_DATE.search(text)))
        return fallback, fallback is None and unresolved
    at = _timestamp(slots.get("at"))
    if at is None:
        return fallback, fallback is None
    try:
        if local_agenda and at.utcoffset() == timedelta(0):
            at = at.astimezone()
        if matches and not relative:
            spans = [(date(*map(int, m.groups())), m.start(), m.end()) for m in matches]
            if len(spans) == 2 and re.fullmatch(r"\s*(?:到|至|—|~|～)\s*", text[spans[0][2]:spans[1][1]]):
                start, end = spans[0][0], spans[1][0] + timedelta(days=1)
            elif len(spans) == 1:
                start, end = spans[0][0], spans[0][0] + timedelta(days=1)
            else:
                return None, True
        elif len(relative) == 1 and not matches:
            start, end = _relative_dates(relative[0], at.date())
        else:
            return None, True
        if end <= start:
            return None, True
        return _interval(start, end, at.tzinfo), False
    except (ValueError, OverflowError):
        return None, True


def _conditions(value):
    result = []
    for row in value if isinstance(value, (list, tuple)) else ():
        if isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip()
                                         for k in ("subject", "key", "value")):
            condition = {k: row[k].strip() for k in ("subject", "key", "value")}
            if condition not in result:
                result.append(condition)
    return result


_LITERAL = re.compile(r'「([^「」\n]+)」|『([^『』\n]+)』|“([^“”\n]+)”|‘([^‘’\n]+)’|"([^"\n]+)"')
_AUTHOR_QUESTION = re.compile(r"(?:谁|哪一?位)(?:最早|最先|首先|先|曾经|当时|亲口|最初)*(?:说|讲|提|写|发|留|建议)|"
                              r"(?:出自|来自|发言人是|说话人是|作者是|原话是)(?:于)?谁|"
                              r"谁的(?:原话|话|发言|建议)|[我你](?:先)?(?:说的)?[，,\s]*还是[我你](?:先)?说")


def quoted_question(text):
    matches = list(_LITERAL.finditer(text))
    if len(matches) != 1:
        return None
    match, = matches
    literal = next(value for value in match.groups() if value is not None).strip()
    outside = text[:match.start()] + " " + text[match.end():]
    if (not 2 <= len(literal) <= 160 or not _AUTHOR_QUESTION.search(outside)
            or re.search(r"假如|假设|如果|随便猜|(?:不管|无论|任凭)谁|(?:不必|不用|别)(?:再)?(?:问|查)|"
                         r"我(?:已经|早就)?知道(?:是)?谁|(?:编|写)(?:一[^，。]*|个)故事", outside)):
        return None
    # Preserve the speaker question outside the literal. An "I" inside the
    # quoted words is evidence to search for, never the user's identity.
    spec = {"quoted_utterance": literal, "quote_context": outside,
            "quoted_first": bool(re.search(r"最早|最初|首先|最先|先(?:说|写|提|讲|发)", outside))}
    prefix = text[:match.start()].strip(" ，,：:")
    scope = re.search(r"(?:^|[，,])(?:在|关于)?([^，,。！？]{2,60})(?:的时候|期间|时|会上|会上讨论|讨论中|谈话中)$", prefix)
    if scope:
        spec["quote_scope"] = scope[1].strip()
    return spec


def _user_statement_clue(text):
    """A past personal assertion, a literal subject, and a factual question are all required."""
    clean = text.strip()
    intro = _USER_RECALLED.match(clean)
    if not intro:
        return None
    tail = clean[intro.end():].lstrip("的，,：: ")
    ask = _FACT_QUESTION.search(tail)
    if not ask or re.search(r"如果|假如|假设|比如|假装|编个|帮.{0,6}(?:命名|取名|起名)|(?:应该|可以|想让|打算)叫", tail):
        return None
    clauses = re.split(r"[，,。；;？?！!]", tail[:ask.start()])
    if (len(clauses) > 1 and not _COMPANION.search(clauses[-1])
            and not re.fullmatch(r"(?:那|这|它|他|她|它们|他俩)?(?:个|只|位)?(?:的)?", clauses[-1].strip())):
        return None
    subject = re.split(r"同时|而且|另外|我还", clauses[0], maxsplit=1)[0]
    subject = _CLUE_PREFIX.sub("", subject).strip("的「」『』“”\" ")
    if (not re.fullmatch(r"[\w· -]{2,48}", subject) or _COMPANION.search(subject)
            or re.fullmatch(r"(?:一|那|这)?(?:件)?(?:东西|事情?|名字|名称|什么|那个|这个|一个|一种|生物)", subject)):
        return None
    return {"clue": subject, "companion": bool(_COMPANION.search(tail)),
            "naming": bool(re.search(r"叫什么|叫啥|名字|名称", tail[ask.start():]))}


def prefetchable(spec):
    """Only literal open topics or anchored requests to recall a user's own statement."""
    return spec.get("prefetch_eligible") is True and (spec.get("natural_recall") or spec.get("intent") == "open"
            or spec.get("intent") == "exact" and bool(spec.get("user_statement") or spec.get("quoted_utterance")))


def build_query(user_text, model_slots=None, recent_public=None):
    """Slots add clues only. Access scope, target IDs and request budgets live in the host."""
    if not isinstance(user_text, str):
        raise TypeError("user_text must be a string")
    slots = model_slots if isinstance(model_slots, dict) else {}
    quoted = quoted_question(user_text)
    if quoted:
        # Only the literal text and the user's own context can license this search.
        return {**quoted, "intent": "exact", "query_text": user_text, "prefetch_eligible": True,
                "entities": _strings([*_names(quoted["quote_context"]), quoted.get("quote_scope")]),
                "keywords": [quoted["quoted_utterance"]], "asked_key": None, "time_window": None,
                "topics": [], "scene_cues": [], "must": [], "must_not": [],
                "user_evidence_ref": slots.get("user_evidence_ref")}
    literal_topics = _topics(user_text)
    topics = _strings([*literal_topics, *(_TOPIC_BY_ALIAS.get(t) for t in _strings(slots.get("topics")))])
    entities = _strings([*_strings(slots.get("entities")), *_names(user_text)])
    cues = _strings([*_strings(slots.get("scene_cues")), *_SCENE.findall(user_text)])
    reference_unknown = False
    reference = any(_needs_antecedent(user_text, m) for m in _REF.finditer(user_text))
    if reference and not entities:
        entities = _strings(entity_hints(user_text))
    if reference and not entities:
        previous = _recent_turns(recent_public)
        contextual = [r for r in previous if not topics or not r["topics"] or set(topics).intersection(r["topics"])]
        if cues:
            matching = [r for r in contextual if set(cues).intersection(r["scene_cues"])]
            contextual = matching
        names = _strings([e for row in contextual for e in row["entities"]])
        scenes = [r for r in contextual if r["entities"] or r["scene_cues"]]
        disjoint = False
        if len(scenes) == 2:
            first, second = scenes
            same_object = bool(set(first["entities"]).intersection(second["entities"]))
            same_cue = bool(set(first["scene_cues"]).intersection(second["scene_cues"]))
            disjoint = not (same_object or same_cue)
        if len(names) <= 1 and not disjoint:
            entities = names
            cues = _strings([*cues, *(c for r in contextual for c in r["scene_cues"])])
        topics = _strings([*topics, *(t for r in contextual for t in r["topics"])])
        reference_unknown = disjoint or len(names) > 1 or (not entities and not cues)

    # “上次去了哪家” requests a past fact. “上次汤太咸，今晚推荐哪家” asks for a new choice.
    clauses = [c.strip() for c in re.split(r"[，,。！？?!；;]", user_text) if c.strip()]
    request = next((c for c in reversed(clauses) if _RECOMMEND.search(c) or _QUESTION.search(c)), user_text)
    recommendation = bool(_RECOMMEND.search(request) and not _PAST.search(request))
    asked_key = None if recommendation else next((key for key, pattern in _ASKED if re.search(pattern, user_text)), None)
    dated = bool(_DATE.search(user_text) or _RELATIVE.search(user_text))
    time_word = re.search(r"什么时候|何时|几点", user_text)
    # A scheduled action asks for a time within a day. A past event or speech
    # attribution keeps its field-specific evidence path.
    past_field = re.search(r"说过|提过|讲过|告诉过|原话|上次|上回|那次|当时|之前|以前|去了|做过", user_text)
    clock_query = bool(time_word and not past_field and (dated or
        re.search(r"(?:什么时候|何时|几点)(?:要|能|会|该|去|开始|结束|出发|办理|[\u3400-\u9fff]{2,10}[？?]?$)", user_text)))
    destination_query = dated and bool(re.search(r"去哪[里儿]?|到哪[里儿]?", user_text)) and not past_field
    if clock_query:
        asked_key = None
    open_form = recommendation or bool(_OPEN_QUESTION.search(user_text))
    from .inline_text import personal_title_question
    statement = _user_statement_clue(user_text) if not recommendation and not open_form else None
    if personal_title_question(user_text):
        statement={"reading_title":True}
    if not asked_key and not clock_query and not open_form and _QUESTION.search(user_text) and isinstance(slots.get("asked_key"), str):
        asked_key = slots["asked_key"].strip() or None
    intent = "open"
    if _STANDING_QUESTION.search(user_text):
        intent = "standing_rule"
    elif statement or asked_key or (not recommendation and _EXPLICIT_RECALL.search(user_text)):
        intent = "exact"
    elif not recommendation and (_PERIOD_QUESTION.search(user_text) or _BARE_PERIOD.fullmatch(user_text)):
        intent = "period"
    elif not open_form and _QUESTION.search(user_text) and slots.get("intent") in ("exact", "period", "standing_rule"):
        intent = slots["intent"]

    must, must_not = (_conditions(slots.get(k)) for k in ("must", "must_not"))
    spicy = {"subject": "dish:current", "key": "flavor", "value": "辣"}
    if _DENY.search(user_text):
        must = [item for item in must if item != spicy]
        if spicy not in must_not:
            must_not.append(spicy)
    elif _AFFIRM.search(user_text):
        must_not = [item for item in must_not if item != spicy]
        if spicy not in must:
            must.append(spicy)

    local_agenda = not asked_key and not statement and not reference_unknown and (agenda_question(user_text) or clock_query or destination_query)
    window, time_unknown = _window(user_text, slots, local_agenda or intent in ("exact", "period"), local_agenda)
    if intent == "period" and not window and not time_unknown:
        followup = _REVIEW.split(user_text, maxsplit=1)
        if episode_subject(user_text) or (len(followup) == 2 and not _PERIOD_SUMMARY.search(user_text)
                and _QUESTION.search(followup[1])
                and not re.fullmatch(r"\s*(?:一下|下|一遍|看看)?[吧吗呢？?。！!\s]*", followup[1])):
            intent = "exact"
    result = {
        "intent": intent, "topics": topics, "entities": entities, "asked_key": asked_key,
        "time_window": window, "must": must, "must_not": must_not, "scene_cues": cues,
        "user_evidence_ref": slots.get("user_evidence_ref") if isinstance(slots.get("user_evidence_ref"), str) else None,
        "query_text": user_text,
        "prefetch_eligible": bool(intent == "open" and literal_topics and open_form
                                  and not reference_unknown and not time_unknown),
    }
    if statement and intent == "exact" and not time_unknown and not window:
        result["user_statement"] = statement
        result["prefetch_eligible"] = True
    elif reference_unknown:
        result["reference_unresolved"] = True
    if asked_key and isinstance(slots.get("asked_subject"), str) and slots["asked_subject"].strip():
        result["asked_subject"] = slots["asked_subject"].strip()
    if time_unknown:
        result["time_unresolved"] = True
    if _SHARED.search(user_text):
        result["shared_event_reference"] = True
    from .preference import choice_verb
    from .answer_value import original_question_query
    if original_question_query(user_text):
        result["previous_question"]=True
    if _asks_about_user(user_text) or choice_verb(user_text) or result.get("previous_question"):
        result["requires_user_witness"] = True
    from .lexical import recall_target, terms, contextual_question
    result["keywords"] = terms(user_text)
    if open_form and not recall_target(user_text):
        result["prefetch_eligible"] = False
    if recommendation or (open_form and not contextual_question(user_text)):
        result["open_advice"] = True
    if (recall_target(user_text) and not statement and not time_unknown and not reference_unknown
            and not (literal_topics and not open_form and re.fullmatch(r"我(?:们)?(?:刚|刚才)?去[^，。？！?]{1,20}了[。！!]*",user_text))
            and not asked_key and intent not in ("standing_rule", "period")
            and not _USER_RECALLED.match(user_text) and not re.search(r"(?:跟|对|向)你(?:说过|提过|讲过)|另一个.{0,12}(?:呢|吗|[？?])", user_text)):
        from .named_fact import named_fact_query
        # Exact named fields retain the existing owner resolution and clarification route.
        literal = named_fact_query({**result, "prefetch_eligible": False})
        if open_form or not literal.get("named_fact"):
            if not contextual_question(user_text):result["conversational_recall"]=True
            result.update(natural_recall=True, prefetch_eligible=True, intent="open" if open_form and literal_topics and (recommendation or not contextual_question(user_text)) else "exact",
                          entity_hints=[] if result.get("open_advice") else entity_hints(user_text))
    if re.search(r"你(?:上次|上回|之前|以前|曾经|当时).{0,10}(?:推荐|建议|告诉|说|提过)|(?:上次|上回|之前|当时)你.{0,10}(?:推荐|建议|告诉|说)|what did you (?:recommend|suggest|say)", user_text, re.I) and not (time_unknown or reference_unknown or result.get("requires_user_witness")):
        result.update(assistant_recall=True, natural_recall=True, prefetch_eligible=True, intent="exact")
        if re.fullmatch(r"你(?:上次|上回|之前|当时)(?:给我|向我|曾经|都)*(?:推荐|建议)(?:过|了|的|我)*(?:什么|啥)[呢吗？?。 ]*",user_text.strip()):
            result["last_assistant_advice"] = True
    if local_agenda:
        result["working_plan_query"] = True
    history_period = re.search(r"上周|上星期|上个?月|昨天|前天|过去|(?:最近|近)\d+天|经历|回顾|回忆",user_text)
    if local_agenda and not time_unknown and (clock_query or destination_query or not history_period):
        result.update(natural_recall=True, prefetch_eligible=True)
        if clock_query or destination_query:
            result.update(intent="exact", focused_schedule=True, conversational_recall=True)
    return result
