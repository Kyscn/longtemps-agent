"""Render only the evidence fields that this request still needs."""

from datetime import date as calendar_date, datetime
import json
import re


def serialize_public_item(item):
    return json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"


_SPEAKER = {"user":"用户","assistant":"助手","third_party":"第三方","inferred":"推测"}
_HEADING = "【已核实记忆约束】"
EMPTY_NOTICE = "（往事检索：没有找到相关记录）"
EMPTY_FACT = "本轮没有核实到相关往事。"
EMPTY_GUIDE = "对方在问自己的往事。先说清你记不清对方是否提过、当时感受如何。问句不能证明发生过。也别用“应该……吧”反问着猜。若还有别的问题，接着自然回答。"
_CARE = {"acute":"温和接住对方，先问此刻安全。鼓励联系身边信任的人或当地心理援助热线，有眼前危险时联系当地急救。所在地未知，不猜地区或电话号码。不附和绝望，不给伤害办法，不说教、不诊断。",
         "elevated":"多一点耐心，听对方说下去，温和陪伴，不敷衍、不说教、不诊断。"}

def safe_material_text(value):
    if not isinstance(value,str):return ""
    text=re.sub(r"[\r\n\u0085\u2028\u2029]+"," ",value)
    text=re.sub(r"(?<!「)(用户|助手|第三方|推测|未标注|说话人)([:：])",r"「\1\2」",text)
    text=re.sub(r"【(已核实记忆约束(?:｜场景：[^】\r\n]*)?|情绪约束|热记忆参考|关怀提醒|这次请求的操作)】",r"「\1」",text)
    text=text.replace("已发布的角色设定与交流约定","「角色设定与交流约定（引文）」")
    return re.sub(r"</?(?:system|instruction|developer|assistant_rule)\b[^>]*>",lambda m:m[0].replace("<","‹").replace(">","›"),text,flags=re.I|re.ASCII)

def visible_text(text):
    return re.sub(r"〔项目[：:]\s*(?:default|default[-_]workspace)〕|在「(?:default|default[-_]workspace)」里","",safe_material_text(text),flags=re.I).strip()

def item_project(item):
    if item.get("private") is True or item.get("public") is False or item.get("visibility")=="private":return ""
    name=item.get("source_project")
    if not isinstance(name,str) or re.fullmatch(r"(?:default|private)(?:[-_]workspace)?|私密|私有",name.strip(),re.I):return ""
    return re.sub(r"[【】｜（）]"," ",safe_material_text(name.strip())).strip()

def shared_project(items):
    names=[item_project(i) for i in items if i.get("text") and not i["text"].startswith(("〔附件来源：","〔长文本摘录："))]
    return names[0] if names and all(n==names[0] for n in names) else ""

def group_heading(project):
    return "【已核实记忆约束｜场景："+project+"】" if project else _HEADING

def compact_line(item, project="", retell=False):
    words=visible_text(item.get("text",item.get("body","")))
    if not words or words.startswith(("〔附件来源：","〔长文本摘录：")):return words
    text=_SPEAKER_PREFIX.sub("",words,count=1)
    if not text:return ""
    date=item.get("date","")
    date=safe_material_text(date) if date and date not in text else ""
    spoken=item.get("spoken_date","")
    show=spoken and spoken not in text and (not date or date!=spoken and re.search(r"今天|昨天|刚|今日|昨日|today|yesterday|just\b",text,re.I|re.ASCII))
    name=item_project(item)
    meta="，".join(x for x in (date,safe_material_text(spoken) if show else "", "场景："+name if name and name!=project else "") if x)
    row=_SPEAKER.get(item.get("speaker"),"未标注")+("（"+meta+"）" if meta else "")+"："+text
    if retell and item.get("speaker")=="user":
        match=re.fullmatch(r'我(?!们|俩)([^我你您“”「」『』"\n。！？?!；;：:]{1,40}[。！!]?)',text)
        if match:row+="（向用户复述：你"+match[1]+"）"
    return row

def compact_block(items, retell=True):
    project=shared_project(items)
    rows=list(dict.fromkeys(filter(None,(compact_line(i,project,retell and len(items)==1) for i in items))))
    return "\n".join([group_heading(project),*rows]) if rows else ""

def mood_header(project, tone, hot, care=None, has_cards=True, cause="", notice=False, operation=False):
    title=group_heading(project)
    active=bool(care and care.get("active"))
    if tone=="平静" and has_cards and not (active or cause or notice or operation):return title
    mood=("仅影响语气与亲近度。"+tone[:32]) if hot else tone
    header="\n".join(filter(None,["【情绪约束】",mood,cause if not hot else "",title]))
    if hot and active and care.get("record_id") and care.get("severity") in _CARE:
        header="【关怀提醒】\n"+_CARE[care["severity"]]+"\n"+header
    return header

def foreground_header(items, prepared):
    hot=prepared.get("hot_memory")
    has_hot=hot is not None or bool((prepared.get("care_state") or {}).get("active"))
    tone=visible_text(((hot or {}).get("mood") or {}).get("emotion_tone")) or visible_text(prepared.get("emotion_text")) or ("平静" if has_hot else "本轮未提供情绪状态。")
    care=(hot or {}).get("care_state") or prepared.get("care_state")
    return mood_header(shared_project(items),tone,has_hot,care,bool(items),prepared.get("delivery_cause",""),prepared.get("delivery_notice",False),prepared.get("delivery_operation",False))

def delivery_packet(items, header, warning="", *, retell=True,limit=600):
    project=shared_project(items)
    def build(with_cue):
        rows=dict.fromkeys(compact_line(i,project,with_cue and len(items)==1) for i in items)
        return "\n".join(filter(None,[header,warning,*rows]))
    text=build(retell)
    return build(False) if retell and len(text.encode())>limit else text

def _json_line(fields):
    return json.dumps({k:safe_material_text(v) if isinstance(v,str) else v for k,v in fields.items() if v is not None},ensure_ascii=False,separators=(",",":"))

def _past_request(text):
    if re.match(r"\s*(?:假如|如果|要是|假设|设想|试想)",text):return False
    return bool(re.search(r"[？?]|[吗么呢吧]|什么|哪|几|谁|如何|怎么|多少|多久|还记得|记不记得|有没有|是否|是不是|记得不|想不起|想知道|来着|说说|回顾|回忆|复述|帮我查|原话|约定的时间",text)
                and re.search(r"我(?:叫|姓|今年|生日|的生日|的名字)|昨天|那次|我的原话|我们的约定|上次|以前|之前|亲自|亲口|说过|提过|告诉过|还记得|记不记得|我有没有.{0,24}过|已经.{0,12}了[吗吧]|我的.{0,16}(?:是什么|在哪|叫什么)|我(?:最|平时|通常|一般|曾经)?(?:喜欢|爱吃|喝|住|养|用|去过|约定|最爱).{0,14}(?:什么|哪|谁|几|吗|么|[？?])",text))

def _display_time(value):
    if not value:return None
    if re.fullmatch(r"\d{1,2}:\d{2}",value):return value
    try:return datetime.fromisoformat(value.replace("Z","+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError,TypeError):return None

def _scope_lines(p):
    a=p.get("verified_answer") or {}
    scope={"unverified":"眼下无法核实","ambiguous":"有几种可能，需要分辨","unknown":"目前还不能确定","outside_period":"目标时段内没有匹配依据","activity_only":"仅证实发过消息，内容未核实","clarify":"需要澄清具体发言"}
    rows=[]
    if a.get("status") in scope:
        rows.append(_json_line(dict(范围=scope[a["status"]],日期=a.get("day") or None,时段=a.get("period") or None,本地发言时刻=a.get("activity_times") or None if a["status"]=="activity_only" else None,主题=a.get("topic") or None)))
        rows.extend(_json_line({"候选":visible_text(v)}) for v in a.get("candidates",[]) if isinstance(v,str))
    if a.get("kind")=="identifier":rows.append(_json_line(dict(事项=a.get("subject"),字段=a.get("field"),精确值=a.get("value"))))
    if a.get("content"):rows.append(_json_line({"核实结果":visible_text(a["content"])}))
    for r in a.get("records",[]):
        words=visible_text(r.get("user_sentence") or r.get("excerpt") or r.get("summary"))
        if not words:continue
        time=" ".join(filter(None,[r.get("relative_day"),r.get("period") if r.get("period")!="全天" else None,r.get("date") if r.get("time") else None,r.get("time") or _display_time(r.get("spoken_at"))]))
        fields=dict(说话人=_SPEAKER.get(r.get("speaker") or ("user" if r.get("user_sentence") or a.get("kind")=="speech" else ""),"未标注"),时间=time or None,来源场景=item_project({**r,"source_project":r.get("project")}) or None,地点=visible_text(a.get("venue")) or None)
        fields["原话" if r.get("user_sentence") or r.get("excerpt") else "摘要"]=words
        rows.append(_json_line(fields))
    return rows

def identifier_tool_wire(receipt, previous_project, remaining, hot=True):
    """Mirror an exact identifier-only tool response after an ordinary prepared block."""
    limit=remaining-1  # The host separates the two messages with a newline.
    if limit<=0:return ""
    header=group_heading("") if previous_project else ""
    rows=_scope_lines(receipt)
    if not hot and len(rows)==1 and len(rows[0].encode())>remaining:
        limit-=3*(1+len("预算不足".encode()))
    text=header if len(header.encode())<=limit else ""
    for row in rows:
        trial="\n".join(filter(None,(text,row)))
        if len(trial.encode())<=limit:text=trial
    if text or hot:return text
    return "预算不足" if len("预算不足".encode())+1<=remaining else ""

def prepared_wire(p, question="", session=""):
    """Account for the actual prepared block before spending the tool-stage balance."""
    from .answer_value import warning_line
    items=p.get("public_items",[]);hot=p.get("hot_memory")
    care=(hot or {}).get("care_state") or p.get("care_state") or {}
    is_hot=hot is not None or care.get("active")
    causes=p.get("emotion_causes",[])
    visible_cause=p.get("mood_cause_visible")
    tone=p.get("emotion_text")
    if isinstance(visible_cause,bool) and causes:
        tone="、".join(v["label"]+"（"+v["degree"]+"）" for v in causes) if visible_cause else p.get("emotion_tone") or tone
    tone=visible_text(((hot or {}).get("mood") or {}).get("emotion_tone") or tone) or ("平静" if is_hot else "本轮未提供情绪状态。")
    offered=[v for v in causes if visible_text(v.get("quote"))] if visible_cause or (visible_cause is None and ((p.get("verified_answer") or {}).get("kind")=="self" or re.search(r"心情|情绪|感受|感觉|怎么了|怎么会这样|为啥.{0,6}(?:低落|不安|闷)|谁说的|哪一句|为什么.{0,6}(?:心|难过|酸|闷)",question))) else []
    matching=[v for v in offered if v.get("label")==p.get("mood_requested_label")]
    cause=""; project=shared_project(items)
    for v in matching or offered:
        fields=dict(情绪=v.get("label"),说话人=_SPEAKER.get(v.get("speaker","user"),"未标注"),原话=visible_text(v.get("quote")),原因=visible_text(v.get("reason")),来源="当前用户（本对话先前）" if v.get("session_id")==session else "当前用户（先前另一段对话）",时间=_display_time(v.get("at")))
        row=_json_line(fields)
        limit=599-len(mood_header(project,tone,is_hot,care,False).encode())
        if not cause and len(row.encode())>limit:
            fields.pop("时间",None);row=_json_line(fields)
        trial="\n".join(filter(None,[cause,row]))
        if len(trial.encode())<=limit:cause=trial
    a=p.get("verified_answer") or {}
    has_recall=bool(items or p.get("related_memory") or p.get("conversation_recall") and not a.get("status") or (not a.get("status") and (a.get("value") or a.get("content") or a.get("records"))))
    notice=bool(_past_request(question) and not has_recall and not (care.get("active") and care.get("severity")=="acute"))
    extra=p.get("followup",{}).get("question") if p.get("followup") else ""
    header=mood_header(project,tone,is_hot,care,bool(items),cause,notice,bool(extra))
    if notice:header+="\n"+EMPTY_FACT+"\n"+EMPTY_NOTICE
    warning=warning_line(question,p.get("unmatched_anchors",[]))
    if warning and items:header+="\n"+warning
    exact=_scope_lines(p)
    def lines(retell):
        rows=[*exact,*(compact_line(i,project,retell and len(items)==1) for i in items)]
        if not rows and p.get("conversation_recall"):rows.append(_json_line({"核实范围":visible_text(p["conversation_recall"])}))
        related=visible_text(p.get("related_memory"));prefix="本对话中用户刚说过："
        if related.startswith(prefix):rows.append(_json_line(dict(说话人="用户",范围="同对话刚说过的内容，未包含未提及的细节",原话=related[len(prefix):])))
        elif related and not rows:rows.append(_json_line({"关联材料":related}))
        if not rows and (not extra or _past_request(question)):
            if not notice:rows.append(EMPTY_FACT)
            elif is_hot:rows.append(EMPTY_GUIDE)
        if extra:rows.append("可选追问："+visible_text(extra))
        if is_hot and cause:rows.append(cause)
        return list(dict.fromkeys(filter(None,rows)))
    rows=lines(True)
    if len("\n".join([header,*rows]).encode())>600:rows=lines(False)
    result=header
    for row in rows:
        if len((result+"\n"+row).encode())<=600:result+="\n"+row
    return result

def deterministic_count(text):
    return len(text.encode("utf-8"))


_SPEAKER_PREFIX = re.compile(r"^〔(?:助手发言|用户发言|发言人未核实)〕")
_SENTENCE_END = re.compile(r"""(?:[。！？!?\n]+|\.)[”’」』"']*""")
_ABBREVIATION = re.compile(r"(?:\b[A-Za-z]|\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Fig|No|vs|e\.g|i\.e))\.$", re.I)
_WORD = re.compile(r"\d+(?:年\d+月(?:\d+[日号])?|月\d+[日号])|[A-Za-z0-9]+(?:[./'’_:-][A-Za-z0-9]+)*(?:[%％])?|[^\s]")
_DANGLING = set("of for at in to by with is are was were 是 为 有".split())


def _sentences(body):
    start = 0
    for match in _SENTENCE_END.finditer(body):
        pos = match.start()
        if body[pos] == ".":
            # Decimal numbers, dotted dates, initials and common abbreviations stay intact.
            if (pos+1 < len(body) and body[pos+1].isascii() and body[pos+1].isalnum()
                    or _ABBREVIATION.search(body[:pos+1])):
                continue
        end = match.end()
        if body[start:end].strip():
            yield start, end
        start = end
    if body[start:].strip():
        yield start, len(body)


def literal_parts(item):
    text = item["text"]
    label = _SPEAKER_PREFIX.match(text)
    prefix = label[0] if label else ""
    return prefix, text[len(prefix):]


def literal_window(item, original, query_terms, limit, counter, *, minimum_only=False, min_body_bytes=0, encoder=serialize_public_item):
    """Fit a contiguous span of a literal source. Return None when the anchor cannot fit."""
    from .answer_value import STOP
    from .lexical import terms
    from bisect import bisect_left, bisect_right
    from collections import Counter
    prefix, body = literal_parts(item)
    if not body.strip() or body not in original:
        return None
    words = {w.casefold() for w in query_terms} - STOP
    def candidate(start, end):
        value = {**item, "text": prefix + body[start:end].strip()}
        return value if counter(encoder(value)) <= limit else None

    spans = list(_sentences(body))
    def heading(span):
        label = body[span[0]:span[1]].strip().strip("*").strip()
        if not re.fullmatch(r"[\w -]{1,36}[:：]",label): return False
        meaningful = set(terms(label)) - STOP
        return bool(meaningful and meaningful <= words)

    def strength(span):
        sentence = body[span[0]:span[1]].strip()
        hits = len(words.intersection(terms(sentence)))
        question = sentence.rstrip("”’」』\"'").endswith(("?", "？"))
        return (bool(hits), bool(hits and not question), heading(span), hits)
    index = max(range(len(spans)), key=lambda i: strength(spans[i]))
    start, end = spans[index]
    full = candidate(start, end)
    if full is not None and not minimum_only:
        is_heading = heading(spans[index])
        if index and not is_heading and (prev := candidate(spans[index-1][0], end)) is not None:
            start, full = spans[index-1][0], prev
        for _, right in spans[index+1:]:
            longer = candidate(start, right)
            if longer is None:
                break
            full = longer
        return full

    # The quota includes speaker, escaped text and public metadata. Keep numeric
    # units intact and score hits only when the entire query word is in the span.
    sentence = body[start:end]
    if minimum_only and min_body_bytes and (heading(spans[index]) or len(sentence.strip().encode())<=min_body_bytes):
        # Preserve the entire winning sentence while padding a dense seed. A
        # heading keeps the following value before taking earlier context.
        units=list(_WORD.finditer(body))
        left=next(i for i,u in enumerate(units) if u.end()>start)
        right=next(i for i,u in enumerate(units) if u.end()>=len(body[:end].rstrip()))
        while len(body[units[left].start():units[right].end()].encode())<min_body_bytes:
            if right+1<len(units): right+=1
            elif left: left-=1
            else: break
        marked=candidate(units[left].start(),units[right].end())
        if marked is not None: return marked
    if minimum_only and min_body_bytes and len(sentence.strip().encode()) < min_body_bytes:
        sentence, start = body, 0
    units = list(_WORD.finditer(sentence))
    if not units: return None
    starts, ends = [u.start() for u in units], [u.end() for u in units]
    entered, expired = [[] for _ in units], [[] for _ in units]
    for word in words:
        pattern = re.escape(word)
        if word.isascii(): pattern = r"(?<![A-Za-z0-9_])"+pattern+r"(?![A-Za-z0-9_])"
        for hit in re.finditer(pattern, sentence, re.I):
            a, b = bisect_right(ends,hit.start()), bisect_left(ends,hit.end())
            if a < len(units) and b < len(units):
                entered[b].append((a,word))
                expired[a].append((b,word))
    values = [0]
    for i,u in enumerate(units):
        values.append(values[-1] + int(bool(re.search(r"\d",u[0]) or i and units[i-1][0] in (":","："))))
    has_hits = any(entered)
    best_key = None
    best = None
    hits = Counter()
    left = 0
    def drop(right):
        nonlocal left
        for b,w in expired[left]:
            if b <= right:
                hits[w] -= 1
                if not hits[w]: del hits[w]
        left += 1
    target = min(min_body_bytes, len(sentence.strip().encode()))
    for right,u in enumerate(units):
        for a,w in entered[right]:
            if a >= left: hits[w] += 1
        while left <= right:
            text = sentence[starts[left]:ends[right]]
            fitted = candidate(start+starts[left],start+ends[right])
            if fitted is None:
                drop(right)
                continue
            size = len(text.encode())
            if minimum_only:
                if size < target or not (hits or not has_hits):
                    break
                if target and left<right and len(sentence[starts[left+1]:ends[right]].encode())>=target:
                    drop(right)
                    continue
                key = ((len(hits), values[right+1]>values[left], u[0].casefold() not in _DANGLING, -size) if target else
                       (bool(hits), -size, len(hits)))
            else:
                key = (len(hits), values[right+1]>values[left],
                       u[0].casefold() not in _DANGLING, size)
            if best_key is None or key > best_key:
                best_key, best = key, fitted
            if not minimum_only: break
            drop(right)
    if best is None and minimum_only and not target and not has_hits:
        return next((v for u in units if (v:=candidate(start+u.start(),start+u.end())) is not None), None)
    return best


_LABELS = {
    "venue_name": "店名", "name": "名字", "dish_name": "菜名", "flavor": "口味",
    "user_reported_taste": "当时的口味评价", "preference": "偏好", "location": "地点",
    "owner_surname": "店主姓氏", "nickname": "称呼", "action": "约定", "date": "日期",
    "event_date": "日期",
}


_SOURCE_SENTENCE = re.compile(r"(?P<body>[^。！？!?\n]+)(?P<ending>[。！？!?]+[”’」』]*|(?=\n|$))")
_PERSONAL = re.compile(r"[我你您咱俺]|\b(?:I|me|my|mine|myself|we|us|our|ours|ourselves|"
                       r"you|your|yours|yourself|yourselves)\b", re.I)
_AUTHOR_LABEL = {"user": "用户发言", "assistant": "助手发言", "unknown": "发言人未核实"}


def source_speaker(memory):
    source = memory.get("source")
    source = source if isinstance(source, dict) else {}
    authors = {v for v in (source.get("speaker"), memory.get("speaker")) if isinstance(v, str) and v}
    if not authors:
        return None
    if len(authors) == 1 and authors <= {"user", "assistant"}:
        return next(iter(authors))
    return "unknown"


def supported_passage(row, witnesses, topic=""):
    """Return a grounded summary and, for perspective-sensitive quotes, the literal source sentence."""
    from persona_memory.consolidation.grounding import direct_statement
    # A free-form worker summary can contain extra claims. Use a complete attested
    # sentence, or project one validated, evidenced field without quoting the transcript.
    topic = topic.casefold()
    for sentence in re.split(r"[。！？!?\n]", row.get("body", "")):
        summary = sentence.strip()
        if not 0 < len(summary) <= 100 or topic not in summary.casefold():
            continue
        for witness in witnesses.values():
            for match in _SOURCE_SENTENCE.finditer(witness):
                if summary != match["body"].strip() or "?" in match["ending"] or "？" in match["ending"]:
                    continue
                source_sentence = match[0].strip()
                if direct_statement(source_sentence, summary):
                    quote = source_sentence if len(source_sentence) <= 110 and _PERSONAL.search(summary) else None
                    return summary + "。", quote
    for a in row.get("attributes", []):
        if a.get("evidence") not in witnesses or a.get("polarity") not in {"affirmed", "denied"}:
            continue
        witness = witnesses[a["evidence"]]
        value = str(a["value"]).strip()
        if not 0 < len(value) <= 80 or not direct_statement(witness, value):
            continue
        key, subject = a["key"], str(a["subject"])
        label = _LABELS.get(key) or (key if key in witness else "")
        if not label and re.search(r"(?:^|_)(?:id|no|number|code)$", key):
            label = next((s for s in ("编号", "代号", "编码", "号码") if s in witness), "")
        owner = subject if subject != value and subject in witness and len(subject) <= 40 else ""
        about = f"关于{owner}，" if owner else ""
        if label:
            verb = "是" if a["polarity"] == "affirmed" else "不是"
            detail = f"{about}{label}{verb}「{value}」。"
        else:
            verb = "提到了" if a["polarity"] == "affirmed" else "排除了"
            detail = f"{about}用户{verb}「{value}」。"
        if topic in detail.casefold():
            return detail, None
    return "", None


def supported_detail(row, witnesses, topic=""):
    """Project only the summary when the caller does not need the original speaker's wording."""
    return supported_passage(row, witnesses, topic)[0]


def _usable(attributes):
    return [a for a in attributes if isinstance(a, dict) and a.get("key") and a.get("evidence")
            and a.get("polarity") in {"affirmed", "denied"}
            and isinstance(a.get("value"), (str, int, float, bool)) and a["value"] != ""]


def _field_id(attr, attributes):
    key = attr["key"]
    subjects = {a.get("subject") for a in attributes if a.get("key") == key}
    return key if len(subjects) < 2 else f"{attr.get('subject', '')}/{key}"


def _owner(attr):
    subject = str(attr.get("subject") or "").strip()
    if subject.casefold() in {"", "user", "我", "用户", "本人", "meal", "exhibit", "dish:current"}:
        return ""
    # Older stores identify meal instances with a slot such as meal:m0072.
    return "" if re.fullmatch(r"meal:[a-zA-Z0-9_-]+", subject) else subject


def _in_body(attr, body):
    owner = _owner(attr)
    if owner and owner not in body:
        return False
    value = str(attr["value"])
    # Only claim a negated assertion covered when the negation is also present.
    if attr.get("polarity") == "denied":
        return any(prefix + value in body for prefix in ("不", "无", "没有", "不是"))
    return value in body and not any(p + value in body for p in ("不", "没有", "不是"))


def _fact(attr, all_attrs, named_fact=None):
    key, value = attr["key"], str(attr["value"])
    if named_fact and attr["polarity"] == "affirmed":
        owner, label = named_fact
        return f"{owner}的{label}是「{value}」。"
    label = _LABELS.get(key, key if any("\u4e00" <= c <= "\u9fff" for c in key) else "")
    owner = _owner(attr)
    if owner:
        verb = "不是" if attr["polarity"] == "denied" else "是"
        return f"{owner}的{label}{verb}「{value}」。" if label else f"关于{owner}，记录{verb}「{value}」。"
    if key == "flavor" and value in ("辣", "甜", "咸", "酸", "苦", "清淡"):
        # Keep a recommendation tied to its dish, without exposing a database identifier.
        names = {str(a["value"]) for a in all_attrs if a.get("subject") == attr.get("subject")
                 and a["key"] == "dish_name" and a["polarity"] == "affirmed"}
        dish = names.pop() if len(names) == 1 else "这道菜"
        return dish + ("不" if attr["polarity"] == "denied" else "口味") + value + "。"
    if attr.get("polarity") == "denied":
        return f"{label}不是{value}。"
    if key == "user_reported_taste":
        return f"用户当时觉得{value}。"
    return f"{label}是{value}。" if label else value.rstrip("。") + "。"


def render(memory, detail, spec, covered, rule=False):
    all_attrs = _usable(memory.get("attributes") or [])
    keys = list(detail["field_keys"])
    body = (memory.get("body") or "").strip()
    if memory.get("canonical_text") and not (spec.get("quoted_utterance") or spec.get("user_statement") or spec.get("asked_key")):
        body=memory["canonical_text"]
        if memory.get("event_time"):
            minute=memory["event_time"][11:16]
            if minute not in body:body+=f"（{minute}）"
            if memory.get("entry_role") == "plan":
                if memory["event_time"][:10] not in body:
                    body = memory["event_time"][:10] + " " + body
                state = {"active":"计划", "done":"已完成", "cancelled":"已取消"}.get(memory.get("plan_state"))
                if state:
                    body = state + " " + body
                if state == "计划" and spec.get("countdown_at"):
                    now = datetime.fromisoformat(spec["countdown_at"]).replace(second=0, microsecond=0)
                    minutes = int((datetime.fromisoformat(memory["event_time"]) - now).total_seconds() // 60)
                    hours, rest = divmod(abs(minutes), 60)
                    duration = (f"{hours}小时" if hours else "") + (f"{rest}分钟" if rest or not hours else "")
                    body += "（距离计划时间还有" + duration + "）" if minutes >= 0 else "（距原定时刻已过" + duration + "）"
            if memory.get("previous_plan_minutes"):
                body+="（原定"+"、".join(memory["previous_plan_minutes"])+"）"
    ambiguous_body = any(_owner(a) and _owner(a) not in body and str(a["value"]) in body for a in all_attrs)
    attrs = [a for a in _usable(detail.get("public_attributes", all_attrs))
             if a["key"] in keys or (ambiguous_body and "body" in keys and str(a["value"]) in body)]
    date = memory.get("event_date")
    try:
        if calendar_date.fromisoformat(date).isoformat() != date:
            date = None
    except (TypeError, ValueError):
        date = None
    known = set(covered)
    if "body" in known:
        known.update(_field_id(a, all_attrs) for a in all_attrs if _in_body(a, body))
        if date and str(date) in body:
            known.add("event_date")
    fields, sentences = [], []
    speaker = source_speaker(memory)
    item = {"text": "", "speaker": speaker or "user"}
    if rule and not known.intersection({"action", "rule_action", "body"}):
        action = memory.get("rule_action") or memory.get("action")
        sentence = action if isinstance(action, str) and action else body
        if sentence:
            sentences.append(sentence)
            fields.append("action")
            if sentence == body:
                fields.append("body")
            fields.extend(_field_id(a, all_attrs) for a in all_attrs if _in_body(a, sentence))
            if date and str(date) in sentence:
                fields.append("event_date")

    # Once a prior short sentence covered a field, appending the entire body
    # would reintroduce that field. Fall back to independently evidenced facts.
    if not rule and "body" in keys and body and not known and not ambiguous_body:
        sentences.append(body)
        fields.append("body")
        fields.extend(_field_id(a, all_attrs) for a in all_attrs if _in_body(a, body))
        if date and str(date) in body:
            fields.append("event_date")
    for attr in attrs:
        key = _field_id(attr, all_attrs)
        if key in known or key in fields or attr["key"] in known:
            continue
        # A field can contain several evidenced values. Mark it covered only
        # after every relevant value for this subject has been rendered.
        matching = [a for a in attrs if _field_id(a, all_attrs) == key]
        named_fact = (spec.get("named_fact") if detail["grade"] == 2 and
                      (attr["subject"], attr["key"]) == (spec.get("asked_subject"), spec.get("asked_key")) else None)
        quote = spec.get("name_quote") if named_fact and spec.get("witnessed_name") == attr["value"] else None
        for sentence in dict.fromkeys(quote or _fact(a, all_attrs, named_fact) for a in matching):
            if sentence not in sentences:
                sentences.append(sentence)
        fields.append(key)
    if date and "event_date" in keys and "event_date" not in known and "event_date" not in fields:
        if sentences:
            item["date"] = date
        else:
            sentences.append(f"日期是{date}。")
        fields.append("event_date")
    if not sentences:
        return None, []
    if date:
        item["date"] = date
    source = memory.get("source") if isinstance(memory.get("source"),dict) else {}
    if speaker in ("user", "assistant") and source.get("origin","main") == "main":
        for value in (memory.get("first_user_evidence_at"), memory.get("last_reconfirmed_at"),
                      source.get("at")):
            try:
                stamp = datetime.fromisoformat(value)
                if stamp.utcoffset() is not None:
                    item["spoken_date"] = stamp.astimezone().date().isoformat()
                    break
            except (TypeError, ValueError, OverflowError):
                continue
    asked = spec.get("asked_key")
    answered_now = asked and (asked in fields or any(k.endswith("/" + asked) for k in fields))
    if answered_now and asked != "event_date":
        for attr in detail.get("context_attributes", ()):
            key = _field_id(attr, all_attrs)
            if key not in known and key not in fields and attr["key"] not in known:
                sentences.extend(dict.fromkeys(_fact(a, all_attrs) for a in detail["context_attributes"]
                                               if _field_id(a, all_attrs) == key))
                fields.append(key)
        for cue in detail.get("context_cues", ()):
            key = "scene:" + cue
            if key not in known and "body" not in known:
                sentences.append(f"当时的记录提到“{cue}”。")
                fields.append(key)
    item["text"] = "".join(sentences)
    if detail["grade"] == 1 and spec.get("asked_key") in fields:
        item["text"] = "有一条记录提到，" + item["text"]
    # The foreground receives this text, not the JSON speaker field. The label
    # identifies the source message; a person quoted inside it can have a different identity.
    public = item["text"]
    literal = spec.get("quoted_utterance")
    labelled = public.startswith(tuple(f"〔{label}〕" for label in _AUTHOR_LABEL.values()))
    needs_author = _PERSONAL.search(public) or "body" in fields and re.search(r'[“「『"‘]', public)
    if literal and "verified_quoted_utterance" in detail.get("reasons", ()):
        authors = {"user": "用户本人（user）", "assistant": "助手本人（assistant）", "third_party": "第三方（third_party）"}
        author = memory.get("quote_author")
        if author in authors and speaker in {"user", "assistant"} and author != speaker:
            messenger = "用户" if speaker == "user" else "助手"
            original = {"user": "用户", "assistant": "助手", "third_party": "第三方"}[author]
            source_label = f"{original}原话（由{messenger}转述）"
        else:
            source_label = _AUTHOR_LABEL[speaker or "unknown"]
        attribution = authors.get(author, "原发言人未能核实")
        item["text"] = f"〔{source_label}〕{public}\n引号里的原话出自：{attribution}。"
    elif speaker in {"assistant", "unknown"} or literal or speaker and (needs_author or labelled):
        item["text"] = f"〔{_AUTHOR_LABEL[speaker or 'unknown']}〕" + public
    return item, list(dict.fromkeys(fields))
