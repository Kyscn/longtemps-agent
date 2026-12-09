"""Answer questions about who actually said what from the bound egg transcript."""
import re

from .common import instant


_ORDINAL = re.compile(r"第([0-9]{1,5}|[一二两三四五六七八九十]{1,3})(?:个)?(?:回合|回|轮)")
_QUOTED = re.compile(r"[「『“‘\"《]([^」』”’\"》\n]{1,400})[」』”’\"》]")
_CHECK = re.compile(
    r"(?:我|你)(?:真的|真|有|曾经|曾|刚才|之前|到底|当时|有没(?:有)?)?说过(?:吗|这|那|什么|哪|[「『“])"
    r"|(?:我|你).{0,5}(?:说过|讲过|发过).{0,100}[吗么][？?。!！]?$"
    r"|(?:什么时间|什么时候|多久|几时|几点|哪一?[回轮天]|何时).{0,10}(?:说|讲|发)"
    r"|(?:我|你).{0,8}(?:说|讲|发).{0,6}(?:几点|什么时候|哪一?[回轮天])"
    r"|(?:我|你)(?:刚才|上(?:一)?[句轮回条]|之前)(?:都|到底)?(?:说|问|发|讲)"
    r"|(?:我|你)的原话|原话(?:是什么|呢)|(?:核对|复述|念|读|查).{0,10}(?:原话|实录|聊天记录)"
    r"|(?:这段|那段|这条|那条)(?:记忆|对话|发言).{0,6}(?:具体)?时间")
_FOLLOW = re.compile(r"(?:念(?:给我听|一下)?|读(?:给我听|一下)?|复述(?:一下)?|"
                     r"(?:给我(?:发|看)|告诉我)?(?:这段|那段|这条|那条)(?:记忆|对话|发言)的(?:具体)?时间|"
                     r"(?:具体)?(?:时间|几点|哪一?[回轮]|原话)(?:呢|是(?:多少|什么))?|"
                     r"(?:请|把|请把)?前后(?:三|几)句(?:念给我听|念出来|都读一下)?)[吧啊呢？?。！!]*$")
_LAST = re.compile(r"(?:我|你)(?:刚才|上(?:一)?[句轮回条])(?:说|问|发|讲)|(?:我的|你的)?上(?:一)?[条句轮回]")
_DIGITS = dict(zip("一二三四五六七八九", range(1, 10)), 两=2)
_UNKNOWN = "我在这场彩蛋的实录里核对不到对应原话，无法给它标回合或时间。你可以给我几个原词再查。"
_AMBIGUOUS = "只凭这个指代，我核对不到唯一的一句。你想查的是哪句话？给我几个原词，我可以按本场实录核对。"


def _number(raw):
    if raw.isascii():
        return int(raw)
    if "十" in raw:
        tens, _, ones = raw.partition("十")
        return 10 * _DIGITS.get(tens, 1) + _DIGITS.get(ones, 0)
    return _DIGITS.get(raw)


def _checking(text):
    return bool(_CHECK.search(text) or (_ORDINAL.search(text) and
                re.search(r"说|问|讲|发|原话|几点|时间|哪句|念|读", text)))


def _clues(text):
    quoted = _QUOTED.findall(text)
    if quoted:
        return quoted
    tail = re.search(r"(?:我|你|什么时候|多久|何时|几时|有没有|真有|真的有|是否曾|曾经|真的|到底)"
                     r"(?:跟你|对你)?(?:说过|说了|讲过|发过)(.+)", text)
    if tail:
        phrase = re.sub(r"(?:这句话|这件事|这话)?(?:了?吗|呢)?[？?。！!]*$", "", tail[1]).strip()
        if len(phrase) >= 2 and phrase not in {"这个", "那个", "这句", "那句", "什么"}:
            return [phrase]
    return []


def _line(row, speaker):
    user = speaker == "user_text"
    when = row.get("at" if user else "completed_at")
    stamp = "，本地时间 " + instant(when).astimezone().strftime("%Y-%m-%d %H:%M:%S") if when else ""
    text = row[speaker]
    excerpt = text if len(text) <= 400 else text[:400] + "…（原句较长，这里仅摘录开头）"
    return f"第{row['turn']}回{stamp}，{'你发来' if user else '我回复'}「{excerpt}」。"


def verified_reply(text, history):
    """Return a literal transcript answer, or None for the usual creative conversation."""
    if (re.search(r"(?:刚才|前面|之前|那些|这些).{0,18}(?:测试|演戏)", text)
            and re.search(r"(?:不要|别)(?:当真|当作真的|当成真的)", text)):
        return "明白，刚才那些是测试台词，我会按测试来理解。"
    previous = history[-1] if history else {}
    follow = bool(_FOLLOW.fullmatch(text.strip()) and (
        _checking(previous.get("user_text", "")) or _FOLLOW.fullmatch(previous.get("user_text", ""))
        or re.search(r"原话|实录|核对|念给你听|前后三句", previous.get("assistant_text", ""))))
    if not follow and not _checking(text):
        return None

    # Follow a reference through the preceding verification questions, never through an
    # invented timestamp or ordinal in an assistant reply. Search only earlier records.
    request, pool = text, history
    while _FOLLOW.fullmatch(request.strip()) and pool:
        last = pool[-1]
        if not (_checking(last["user_text"]) or _FOLLOW.fullmatch(last["user_text"])):
            break
        request, pool = last["user_text"], pool[:-1]

    speaker = "assistant_text" if re.search(r"(?<![跟给对])你(?:的原话|[^我你，。！？]{0,10}(?:说|讲|问|回复|回答|发))",
                                            _QUOTED.sub("", request)) else "user_text"
    ordinal = _ORDINAL.search(request)
    clues = _clues(request)
    candidates = pool
    if ordinal:
        candidates = [r for r in pool if r["turn"] == _number(ordinal[1])]
    elif not clues:
        if not _LAST.search(request):
            return _AMBIGUOUS
        candidates = pool[-1:]
    if clues:
        candidates = [r for r in candidates if any(
            clue in r[speaker] and (r[speaker] == clue or speaker != "user_text" or not _checking(r[speaker]))
            for clue in clues)]
    if len(candidates) != 1:
        if candidates:
            return "本场有多条发言包含这些原词。你想核对其中哪一回？"
        return _UNKNOWN
    row = candidates[0]
    if re.search(r"前后(?:三|几)句",text):
        lines = [(r,field) for r in pool for field in ("user_text","assistant_text") if r.get(field)]
        index = lines.index((row,speaker))
        start = max(0,min(index-1,len(lines)-3))
        return "\n".join(_line(r,field) for r,field in lines[start:start+3])
    return _line(row, speaker)
