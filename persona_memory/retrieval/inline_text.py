"""Recognize text shared as a document, independently of its fictional content."""
import re


_NOUN = r"(?:书(?:摘|籍)?|文章|小说|文字|文本|诗(?:歌)?|段落|散文|故事|原文|片段|摘录|内容)"
_VERB = r"(?:分享|朗读|朗诵|粘贴|转发|读|念|发|贴)"
_OBJECT = r"(?:过|了|的|这|那|一|两|几|本|篇|段|首|份|个|小|短|长){0,9}"+_NOUN
_RECEIVER = r"(?:给|向|跟)(?:你|您)"
_DIRECT = re.compile(r"(?:"+_RECEIVER+r"(?:分享|朗读|朗诵|粘贴|转发|读|念|发|贴)|"+_VERB+r"(?:了|过)?"+_RECEIVER+r"|分享|粘贴|朗读|朗诵)"+_OBJECT)
_RECENT = re.compile(r"(?:刚刚|刚才|方才)(?:我)?(?:读|念|发|贴)(?:了|过|的){0,2}[那这](?:一)?[段篇首份]"+_NOUN)
_OTHER = re.compile(r"(?<!给)(?<!向)(?<!跟)(?:你|您|他|她|别人)(?:刚才|刚刚|之前|曾经|上次|昨天|又|也)?(?:向我|给我|帮我)?"+_VERB)
_OTHER_RECIPIENT = re.compile(r"(?:给|向|跟)(?:他|她|别人|朋友|同学|同事|家人|大家)(?:们)?(?:分享|粘贴|朗读|朗诵)")
_FUTURE = re.compile(r"(?:想要|想|准备|打算|要不要|能不能|请你)(?:先|再)?(?:给[你我])?"+_VERB)
_ORIGINAL = re.compile(r"原[文句话]|逐字|哪(?:一)?句|(?:挑|选).{0,10}句|(?:再|重|续|接着|继续)[看读念]|后面.{0,4}段|写[了的]什么|讲[了的]什么")
_LIBRARY_SHARE = re.compile(r"(?:我.{0,8})?(?:给|向).{1,16}?(?:读|念|朗读|发过)"+_OBJECT)
_LIBRARY_ELLIPSIS = re.compile(r"^(?:读|念|发)(?:过)?的"+_NOUN+r"[，, ]*(?:你|您)?(?:还|有|没有|能)?(?:有)?(?:记忆|记得|印象)")
_TITLE_ASK = re.compile(r"(?:我(?:自己)?(?:之前|以前|上次|先前|最近|曾经)?(?:读|看)(?:过|了|的)*[这那]?(?:一)?[本部篇]?(?:书|小说|文章|散文)(?:的)?(?:叫(?:做|作)?(?:什么|啥)(?:名字)?|(?:书名|名字|名称)(?:是)?(?:什么|啥)))[呢啊呀吗？?。 ]*$")

_INTENT = re.compile(r"记忆|记得|记不记得|回忆|想起|还在|回顾|挑|选|喜欢|最[好爱]|觉得|评价|如何|怎样|怎么样|什么|哪[一几句段些]|写[的了]|讲[的了]|说[的了]|接着|后面|后续|继续|下一|再[看读念]|找|查|翻")
_INTRO = re.compile(r"^(?P<lead>[^：:\r\n]{1,96})(?:\r\n|[：:\r\n])")
_SHARE_END = re.compile(_VERB+r"(?:送|享|给|你|我|听|看|来|过|了|这|那|一|两|几|本|篇|段|首|份|个|小|短|长|的){0,13}"+_NOUN+r"(?:给你|听听|看看|听|看|吧|啊|如下)?[，,。 ]*$")
_INTERNAL = re.compile(r"^(?:/|<\|(?:system|assistant|tool)|<(?:system-reminder|system|tool_result)\b|【(?:系统消息|内部指令|工具结果)】)",re.I)


def shared_reference(text):
    return bool(_DIRECT.search(text) or _RECENT.search(text))


def shared_history(text):
    past=re.search(r"刚[刚才]|方才|之前|以前|上次|先前|曾经|记得|记忆|回忆|那(?:一)?[段篇本首]|"
                   +_VERB+r"(?:给你)?(?:过|的|了)",text)
    clauses=re.split(r"[，,。；;！!？?\n]",text)
    return bool(past and any(shared_reference(clause) and not _OTHER.search(clause)
                             and not _OTHER_RECIPIENT.search(clause) and not _FUTURE.search(clause) for clause in clauses))


def librarian_reading(text):
    # An independent librarian can be asked about reading to the named main character.
    return bool(shared_request(text) or not _FUTURE.search(text) and not _OTHER.search(text) and
                (_LIBRARY_SHARE.search(text) or _LIBRARY_ELLIPSIS.search(text)))


def shared_request(text):
    return shared_history(text) and bool(_INTENT.search(text))


def asks_for_original(text):
    return bool(_ORIGINAL.search(text))


def relevant_shared_memory(question,body):
    # Prior imperatives and a bare semantic neighbour cannot supply the requested text.
    if reading_instruction(body):
        return False
    if shared_history(body) or _DIRECT.search(body) and not _OTHER.search(body):
        return True
    clues=re.findall(r"[《「“]([^》」”]{2,60})[》」”]",question)
    if any(clue in body for clue in clues):
        return True
    # Look for concrete details in the question, excluding the generic reading request.
    remainder=_RECENT.sub(" ",_DIRECT.sub(" ",question))
    fragments=re.split(r"以前|之前|前面|刚才|刚刚|我|你|那段|这段|里面|里|关于|请问|还记得|记得|最喜欢|"
                       r"藏着|写着|说的|提到|挑一句|自己|是什么|什么|哪一?句|怎么|哪[个段]|[的了吗呢呀啊，。！？、,?\s]",remainder)
    return any(len(fragment)>=2 and fragment in body for fragment in fragments)


def personal_title_question(text):
    return bool(_TITLE_ASK.fullmatch(text.strip()))


def reading_instruction(text):
    """Only settle an entire reading request; leave independent clauses to extraction."""
    if not shared_request(text) or re.search(r"记住|记下|记牢|保存|置顶|撤回|改成|更正",text):
        return False
    clauses=[c.strip() for c in re.split(r"[，,。；;！!？?\n]+",text) if c.strip()]
    for clause in clauses:
        sharing=_DIRECT.search(clause) or _RECENT.search(clause)
        if sharing:
            prefix=clause[:sharing.start()]
            if not re.fullmatch(r"(?:我|刚刚|刚才|方才|之前|以前|上次|曾经|先前|把)*",prefix):
                return False
            clause=clause[sharing.end():].lstrip("里中")
        if clause and not re.fullmatch(r"(?:你|您|请|帮我|给我|能不能|可以|再|最)*(?:挑|选|觉得|评价|看|读|念|记得|还记得|写了|讲了|接着|继续|哪句|有没有印象)"
                                       r"(?:(?!我(?:平时|自己|喜欢|习惯|觉得|想|会|是|爱|讨厌|每天|最近|更|最|家|不)|但|因为|另外|而且|其实|[；;]).){0,32}",clause):
            return False
    return bool(clauses)


def personal_evidence(rows,turns):
    """Project captured turns by their saved disposition, including older capture thresholds."""
    result=dict(rows)
    for turn in turns:
        if not turn.get("pasted_text_captured"):
            continue
        ref=turn.get("user_event_ref")
        if ref in result:
            intro=turn.get("pasted_text_intro","")
            if intro:
                result[ref]={**result[ref],"text":intro}
            else:
                result.pop(ref)
    return result


def sharing_query(text):
    """A controlled verb/object variant for a non-verbatim librarian search."""
    match=re.fullmatch("("+_VERB+")("+_NOUN+")",text)
    if match:
        return re.compile(re.escape(match[1])+r"[了过那这的一两几本篇段首份个短长]{0,4}"+re.escape(match[2]))
    return None


def paste(text):
    if not isinstance(text,str) or len(text)<180:
        return None
    start=text.lstrip()
    if not start or _INTERNAL.match(start):
        return None
    candidate=_INTRO.match(start)
    if candidate and _SHARE_END.search(candidate["lead"]):
        intro=candidate["lead"]
        body=start[candidate.end():]
        if body.strip() and len(body)>=180:
            return intro,body
    if len(text)>=800:
        return "",text
    return None


def personal_intro(intro):
    """Keep independent clauses ahead of the reading introduction."""
    final=_SHARE_END.search(intro)
    if not final:
        return ""
    before=intro[:final.start()]
    clauses=re.split(r"[，,。；;！!]",before)
    return before[:len(before)-len(clauses[-1])].strip()


def personal_text(text):
    parts=paste(text)
    return personal_intro(parts[0]) if parts else text
