"""Recall when the user spoke, independently of the date of an event they described."""
import re
from datetime import date, datetime, time, timedelta

from .common import instant
from persona_memory.provenance import public_project


HOURS = {"全天":(0,24), "凌晨":(0,6), "早上":(6,12), "上午":(6,12),
         "中午":(11,14), "下午":(12,18), "傍晚":(17,20), "晚上":(18,24)}
_PART = r"凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|晚间|早|晚"
_TIME = re.compile(rf"(?P<day>\d{{4}}[-/]\d{{1,2}}[-/]\d{{1,2}}|今天|昨日|昨天|前天|今日|[今昨](?=早|晚))(?:的)?(?P<part>{_PART})?|(?P<part_only>凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|晚间)")
_SPEECH = re.compile(r"(?:我(?:们)?|咱(?:们)?)[^，,。；;！？!?]{0,30}?"
                     r"(?:说|聊|谈|提|讲|发过|发了|问过|告诉)|聊天记录|聊天内容|对话记录|(?:都)?(?:聊|说)(?:了|过)?(?:什么|啥)")
_OTHER_SPEAKER = re.compile(r"(?<![和跟对向给])你(?:刚才|之前|怎么|咋|为什么|一直|还|都|也|又|曾经|到底|没(?:有)?|不)*(?:提|说|讲|聊|告诉|回答)")
_PRECISION = re.compile(r"什么时候|什么时间|几点|日期|哪天|几月|哪一天|原话|逐字|一字不差|哪个(?:工作区|项目)|在哪.{0,3}(?:项目|工作区)")
_BROAD = re.compile(r"(?:有|都|到底|具体|大概)?(?:些?什么|些?啥|哪些|哪几).{0,5}(?:吗|呢|来着)?$|"
                    r"^(?:过|了)?(?:话|天|消息|聊天记录|聊天内容|对话记录)?(?:吗|没|没有)?$")
_FOLLOW = re.compile(r"(?:那|那么|那就|换成|再看)?\s*(?:的)?\s*(?:呢|呐|怎么样|如何|那会儿呢)?")
_SPOKEN = re.compile(r"说|聊|提|讲|谈|告诉|发过|发了|问过")
_UNSPECIFIC = {"这", "那", "这个", "那个", "这件事", "那件事", "这句话", "那句话", "这个编号", "那个编号"}
_QUOTED = re.compile(r"[「『“\"]([^」』”\"\n]+)[」』”\"]")
_WHEN = re.compile("什么时候|什么时间|几点(?:钟)?|哪一天|哪天|几月几号|具体时间")
_FACT_FIELDS = "验收编号|编号|代号|号码|编码"
_SUBJECT = re.compile(r"(?:我(?:们)?(?:给|为|把)|(?:给|为))(.{2,48}?)(?:设定|设|选定|定|起|取)(?:的)?(" + _FACT_FIELDS + ")")
_FUTURE = re.compile("想跟[我你]|想和[我你]|想告诉|想说|想聊|打算|准备|计划|可以聊|该聊|能聊|要不要聊|聊点|聊件|讲个|编个")


def _topic_in_question(text):
    subject = _SUBJECT.search(text)
    if subject:
        return subject[1].strip("「」『』“” "),subject[2]
    from persona_memory.retrieval.query import build_query
    from persona_memory.retrieval.named_fact import named_fact_query
    named = named_fact_query(build_query(text)).get("named_fact")
    if named:
        return named
    quoted = _QUOTED.findall(text)
    return (quoted[0],"") if len(quoted)==1 and 1<len(quoted[0])<=64 else ("","")


def _when_subject(text):
    if not _WHEN.search(text) or _FUTURE.search(text):
        return None
    if not re.search(r"我.{0,22}(?:说|讲|提|告诉|定|设|问过|发过)|(?:我说的|我提到的)",text):
        return None
    topic, field = _topic_in_question(text)
    if not topic:
        clean = _WHEN.sub("",text)
        tail = _SPOKEN.split(clean)[-1]
        tail = re.sub(r"^(?:过|了|起|到|及|的|跟你|给你|你)+", "", tail)
        tail = re.sub(r"(?:这件事|的事|这句(?:话)?|是什么时候|是|了|的|吗|来着|呢)+$", "", tail)
        topic = tail.strip("「」『』“”\" ，,。？?")
    return (topic if topic not in _UNSPECIFIC else "",field)


def _parse(text, at, previous=None):
    clean = text.strip().strip("？?！!。 \n")
    # Keep character offsets: a quoted "昨天下午" may be what was said, not when.
    outside_quote = _QUOTED.sub(lambda m:" " * len(m[0]),clean)
    if _FUTURE.search(outside_quote) or _OTHER_SPEAKER.search(outside_quote):
        return None
    if previous and _PRECISION.search(clean) and len(clean)<=14 and not _TIME.search(clean):
        return {**previous, "strict":True}
    same_project = bool(re.search("本项目|本工作区|这个项目|当前项目|当前工作区", outside_quote))
    match = _TIME.search(outside_quote)
    if not match:
        focus = _when_subject(clean)
        if focus is not None:
            topic, field = focus
            if not topic and previous:
                topic, field = previous.get("topic"),previous.get("field","")
            return {"day":None,"period":"全天","topic":topic or None,"field":field,"same_project":same_project}
        return None
    rest = clean[:match.start()] + clean[match.end():]
    day_word = match["day"]
    field = ""
    if _FOLLOW.fullmatch(rest):
        if not previous or previous.get("topic_only"):
            return None
        topic = previous["topic"]
        field = previous.get("field","")
        project_only = previous["same_project"]
    elif (_SPEECH.search(clean)
          and re.search(r"什么|哪些|哪几|啥|吗|呢|是否|是不是|有没有|[?？]|回顾|查一下|查查|告诉我", text)
          and not re.match(r"^(?:那|所以)?你(?:都|又|有|曾经|之前|当时|还|有没有|是否)*(?:跟我|对我|和我|给我)?(?:说|聊|讲|发|提|谈|问|告诉)", rest)):
        tail = _SPOKEN.split(rest)[-1].strip()
        tail = re.sub(r"^(?:过|了|起|到|及|的|跟你|给你|你|一些|些什么)*", "", tail)
        tail = re.sub(r"(?:的事(?:情)?|这件事|这个话题)?(?:了)?(?:对吗|了吗|吗|呢|来着)$", "", tail)
        if _BROAD.fullmatch(tail) or "聊天记录" in tail or "对话记录" in tail:
            topic = ""
        else:
            topic = tail.strip("「」『』“”\" ")
        # “说过吗” and “说过什么” have different scopes. Never answer an
        # implicit accusation by borrowing an unrelated fact from the same day.
        implicit = tail in _UNSPECIFIC or re.search(r"(?:说|讲|提)(?:过|了|的)?吗$", rest) and not topic
        if implicit:
            topic, field = (previous.get("topic"),previous.get("field","")) if previous else (None,"")
            topic = topic or None
        project_only = same_project
    else:
        return None
    if day_word and day_word[0].isdigit():
        try:
            y, m, d = map(int, re.split("[-/]",day_word))
            day = date(y,m,d)
        except ValueError:
            return None
    elif day_word:
        days_ago = {"昨":1,"昨日":1,"昨天":1,"前天":2}.get(day_word,0)
        day = instant(at).astimezone().date() - timedelta(days=days_ago)
    elif previous and previous.get("day") and _FOLLOW.fullmatch(rest):
        day = date.fromisoformat(previous["day"])
    else:
        day = instant(at).astimezone().date()
    part = match["part"] or match["part_only"] or "全天"
    part = {"早":"早上","早晨":"早上","晚":"晚上","夜里":"晚上","晚间":"晚上"}.get(part,part)
    return {"day":day.isoformat(), "period":part, "topic":topic, "field":field,"same_project":project_only,
            "strict":bool(_PRECISION.search(clean) or project_only or topic)}


def speech_question(event, ctx):
    if not (_TIME.search(event["text"]) or _PRECISION.search(event["text"])):
        return None
    prior = event.get("recent_public", [])
    previous = None
    for turn in prior:
        if turn.get("origin") == "main" and turn.get("user_id") == ctx["user_id"]:
            previous = turn.get("speech_question") or _parse(turn["user_text"], turn["at"], previous)
            if not previous:
                topic,field = _topic_in_question(turn["user_text"])
                if topic:
                    previous={"day":None,"topic":topic,"field":field,"same_project":False,"topic_only":True}
        else:
            previous = None
    return _parse(event["text"], event["at"], previous)


def recent_detail(service, ctx, event):
    """A detail challenge may use a recent literal from this same public conversation."""
    from .librarian import muted_sources, safe_turn
    from persona_memory.retrieval.lexical import terms
    if not _OTHER_SPEAKER.search(event["text"]) or not re.search(r"什么|哪|谁|几|啥",event["text"]):
        return None
    query=set(terms(event["text"]))
    muted=muted_sources(service,ctx)
    for turn in reversed(event.get("recent_public",())):
        if (turn.get("session_id")!=ctx["session_id"] or turn.get("user_id")!=ctx["user_id"]
                or turn.get("origin")!="main" or not turn.get("completed")):
            continue
        visible=safe_turn(service,ctx,turn,muted)
        if visible and len(visible["user"].encode())<=320 and len(query.intersection(terms(visible["user"])))>=2:
            event.setdefault("speech_refs",[]).append(visible["ref"])
            return visible["user"]
    return None


def local_day_bounds(day,period):
    start_hour,end_hour=HOURS[period]
    midnight=datetime.combine(date.fromisoformat(day),time())
    return tuple((midnight+timedelta(hours=h)).astimezone() for h in (start_hour,end_hour))


def speak(service, ctx, event, question):
    """Return verified fields for the character and the original receipt for older hosts."""
    start = end = None
    records = []
    topic = question["topic"]
    today = instant(ctx["at"]).astimezone().date()

    def result(status, receipt):
        return {"conversation_recall": receipt, "verified_answer": {
            "kind": "speech", "status": status, "day": question["day"], "period": question["period"],
            "same_project": question["same_project"], "topic": topic, "records": records,
            "render_mode":"conversational" if status=="found" and question.get("day") and not question.get("strict",bool(topic)) else "strict",
        }}

    def record(row, summary):
        if row.get("ref"):
            event.setdefault("speech_refs",[]).append(row["ref"])
        local = row["at"].astimezone()
        days_ago = (today - local.date()).days
        return {"date": local.date().isoformat(), "time": local.strftime("%H:%M"),
                "relative_day": {0: "今天", 1: "昨天", 2: "前天"}.get(days_ago),
                **({"period":question["period"], "speaker":"user"}
                   if question.get("day") and not question.get("strict", bool(topic)) else {}),
                "project": public_project(row["project_name"]), "summary": summary}

    label = "公开主线发言"
    if question["day"]:
        start,end=local_day_bounds(question["day"],question["period"])
        label = question["day"] + " " + question["period"] + "（本地时间）"
    if topic is None:
        return result("clarify", f"你问的是{label}说过的哪句话？给我一个关键词，我才能核对你当时是否提过。")
    events = service.store.public_speech_events(ctx,start,end,exclude_ref=event["ref"],
                                                same_project=question["same_project"],topic=topic)
    lines = []
    events.sort(key=lambda r:(r["session_id"] == ctx["session_id"],
                              bool(r["project_id"] and r["project_id"] == ctx.get("project_id")),r["at"]),
                reverse=True)
    for row in events:
        for summary in row["summaries"]:
            if topic and topic.casefold() not in summary.casefold():
                continue
            if question.get("field") and question["field"] not in summary:
                continue
            project = public_project(row["project_name"])
            place = f"「{project}」，" if project else ""
            # Preserve the distinction between the user's words and the worker's summary.
            excerpt = summary if len(summary) <= 110 else summary[:109] + "…"
            stamp = row["at"].astimezone().strftime("%H:%M" if start else "%Y-%m-%d %H:%M")
            line = f"{stamp}，{place}记忆摘要：{excerpt}"
            if line not in lines and len(lines)<4 and (len("\n".join(lines+[line]).encode("utf-8")) <= 570):
                lines.append(line)
                fact = record(row, excerpt)
                original = row.get("user_sentences", {}).get(excerpt)
                if original is not None:
                    fact["user_sentence"] = original
                records.append(fact)
    if lines:
        prefix = f"我能核实{label}你说过的内容" if start else "可核实的发言时间（本地时间）和内容"
        return result("found", prefix + "：\n" + "\n".join(lines))
    if not start:
        return result("unverified", "在当前可核实的公开记忆里，我没找到你说这件事的时间。")
    if topic:
        other = service.store.public_speech_events(ctx,None,None,exclude_ref=event["ref"],
                                                   same_project=question["same_project"],topic=topic)
        for row in sorted(other,key=lambda r:r["at"],reverse=True):
            if start <= row["at"] < end:
                continue
            if any(topic.casefold() in s.casefold() and (not question.get("field") or question["field"] in s)
                   for s in row["summaries"]):
                project = public_project(row["project_name"])
                place = f"在「{project}」" if project else ""
                mention = f"提到了「{topic[:60]}」。"
                records.append(record(row, mention))
                return result("outside_period", f"我没找到你在{label}提过这件事的依据。能核实的一次发言是"
                              f"{row['at'].astimezone():%Y-%m-%d %H:%M}（本地时间），你{place}{mention}")
    if events:
        clocks=list(dict.fromkeys(row["at"].astimezone().strftime("%H:%M") for row in events[:4]))
        timestamps="、".join(clocks)
        receipt=result("activity_only", f"{label}有你发言的记录（{timestamps}），但没有找到能核实{'这件事' if topic else '具体内容'}的活跃记忆。")
        receipt["verified_answer"]["activity_times"]=clocks
        return receipt
    return result("unverified", f"在{label}可核对的记录里，我没有找到你的发言，无法判断当时是否聊过。")
