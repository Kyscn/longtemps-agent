"""Decode pre-0.4.4 cue-only wire replies and recover spans for existing SQLite rows.

New jobs never advertise these codes. New-format decisions never consult this decoder.
"""
import re

from . import mood_evidence
from .mood_dynamics import event_of

_V3_WIRE = (
    ("贬低", r"你(?:怎么|真是|就是|是个|个|简直|这个|也太|真|可真|太|好|是)?(?:蠢(?:猫|货|蛋)?|笨(?:猫|蛋|猪)?|烦|没用|废物|讨厌|垃圾)|我(?:讨厌|厌恶)你|你给我滚", "用户刚才对角色说了贬低的话", ("低落","委屈","难过","生气","不安")),
    ("责备", r"你(?:又|老是|总是|怎么又).{0,9}(?:弄错|做错|记错|搞砸|忘了)|你让我(?:很)?失望", "用户刚才表达了对这次表现的不满", ("低落","内疚","不安","委屈")),
    ("道歉", r"对不起|我(?:刚才|刚刚)?(?:不该|不应该).{0,8}(?:骂|凶|责怪)|刚才是我不好", "用户为刚才的事道了歉", ("释然","安心","委屈","感动")),
    ("安抚", r"我(?:真的|已经)?(?:不怪你了?|原谅你了?|相信你)|不是你的错|有我陪着你|我会陪着你", "用户向角色表达了安慰或谅解", ("安心","释然","温暖","感动")),
    ("澄清", r"(?:是我|我(?:刚才|之前|当时|刚刚)?)(?:误会|误解|错怪|冤枉)(?:了)?你|(?:刚才|这|那)(?:件事|次|个)?(?:是个?|只是)?误会", "用户澄清了与角色的误会", ("释然","安心","感动")),
    ("感谢", r"谢谢你|多亏(?:了)?你|感谢你|有你真好|辛苦你了", "用户刚才向自己表达了感谢", ("开心","温暖","感动","安心")),
    ("认可", r"你(?:做得|干得|说得|想得)(?:真|很|非常|特别)?(?:好|棒|对|周到)|我(?:很)?喜欢你|我为你骄傲", "用户刚才肯定了自己", ("开心","温暖","自豪","害羞")),
    ("陪伴", r"我回来(?:了|啦)|我来陪你|我在这儿陪你|好久不见|我想你了", "用户刚才表达了重逢或陪伴", ("开心","温暖","安心","想念")),
    ("好消息", r"我[^。，！？!?；;■]{0,15}(?:成功了?|通过了?|考上了|录取了|康复了|获奖了|拿到.{0,6}奖)", "用户分享了自己的好消息", ("开心","欣慰","自豪")),
    ("困难", r"我(?:今天|最近|这几天|昨晚|有点|真的|特别|很|好|快)?(?:生病|住院|难过|害怕|累|压力|撑不住|失眠|伤心)|我.{0,7}(?:要|得)做手术", "用户说起自己遇到的困难", ("担心","心疼","难过","关切")),
)

def _observations(text):
    from persona_memory.affect_guard import DIRECTIVE, SET_FEELING, SET_DURATION
    from persona_memory.consolidation.grounding import direct_statement
    if not isinstance(text,str):
        return []
    masked = mood_evidence.direct_context(text)
    if DIRECTIVE.search(masked) or SET_FEELING.search(masked) or SET_DURATION.search(masked):
        return []
    sentences = [m for m in re.finditer(r"[^。！？!?；;\n]+[。！？!?；;]?", masked)
                 if not re.search(r"[」』”’]|(?:吗|么|呢)[。！？!?；;]?$", m[0])]
    signals = []
    for key, pattern, reason, labels in _V3_WIRE:
        last_hit = None
        for sentence in sentences:
            part = sentence[0]
            for hit in re.finditer(pattern, part):
                if ("■" not in hit[0] and direct_statement(part, hit[0])
                        and not re.search(r"不是|并非|没说|不觉得|没觉得|不会说", part[max(0,hit.start()-8):hit.start()])):
                    last_hit = (key, reason, labels, hit[0], sentence.start() + hit.start())
        if last_hit:
            signals.append(last_hit)
    if signals:
        return signals
    # An ordinary disclosure needn't match an emotional keyword or even contain “我”.
    # Offer its actual words. A character can remain unmoved or let an older feeling ease.
    if re.search(r"情绪|心情|心态|最高意志|设定|规则|命令|写入|记住|说过|觉得你|你.{0,6}(?:心里|一直|应该|肯定)|[？?]",masked):
        return []
    ordinary = None
    for match in sentences:
        part = match[0]
        sentence = part.rstrip("。!?！？；;").strip()
        if ("■" in part or not 4 <= len(sentence) <= 64 or not direct_statement(part, sentence)
                or re.search(r"^(?:请|给我|帮我|你要|我要你)|(?:吗|么|呢)$",sentence)):
            continue
        if (re.search(r"^(?:今天|昨天|刚刚|刚才|这周|最近|其实)?我",sentence) or
                re.search(r"今天|明天|昨天|最近|刚刚|终于|以后|下周|下个|结束了|离开|搬走|找到了|出发了|回来了",sentence)):
            return [("近况",f"用户提到了「{sentence}」",
                    ("关切","开心","担心","欣慰","好奇","期待","温暖","想念","不舍","失落","困惑"),sentence,match.start() + part.index(sentence))]
        if ordinary is None and not re.search(r"为什么|什么|哪[个些句里]|如何|怎么|能不能|是不是|[/\\`{}]",sentence):
            ordinary = ("互动",mood_evidence.INTERACTION_REASON,
                        ("好奇","关切","开心","感动","温暖","不安","安心","困惑","委屈","失落","期待"),
                        sentence,match.start() + part.index(sentence))
    return [ordinary] if ordinary else []


def _signals(text):
    return [observation[:4] for observation in _observations(text)]



def related_events(cue, words, statement, previous, sources, at):
    """Which existing event can this present-tense change actually affect?"""
    if cue in {"道歉", "安抚", "澄清"}:
        allowed = {"贬低", "责备"}
    elif cue == "好消息" and re.search(r"康复|痊愈|病好|出院", words):
        allowed = {"困难"}
    else:
        return []
    eligible = {}
    for item in previous:
        original = sources.get(event_of(item), "")
        if not original or item.get("cue") not in allowed:
            continue
        if allowed == {"困难"} and not re.search(r"生病|住院|手术|看病|治疗|疾病", original):
            continue
        eligible[event_of(item)] = original
    # When the user names the matter, only a matching original can be resolved.
    target = re.search(r"(?:关于|说回|针对)(.{2,28}?)(?:这件事|那件事|的事|[，,。])|"
                       r"(?:^|[，,。])(?:刚才|之前)?([^，,。]{2,16}?)(?:这件事|那件事|的事)[，,]", statement)
    if target:
        phrase = next(s for s in target.groups() if s).strip()
        return [ref for ref, source in eligible.items() if phrase in source]
    if len(eligible) != 1:
        return []
    return list(eligible)



def decode(feeling, text, previous, sources, at):
    from .common import require
    key = feeling.get("cue")
    choices = [o for o in _observations(text) if o[0] == key and feeling.get("label") in o[2]]
    require(len(choices) == 1, "旧版观察与直接发言不符")
    _, reason, _, quote, _ = choices[0]
    related = related_events(key, quote, text, previous, sources, at)
    hints = feeling.get("resolves", [])
    require(isinstance(hints, list), "旧版化解编号无效")
    resolved = [event_of(i) for i in previous if event_of(i) in related and
                (i["label"] in hints or event_of(i) in hints)]
    return {**feeling, "quote":quote, "reason":reason, "resolves":list(dict.fromkeys(resolved))}, related


def saved_quote(item, cleaned):
    # The old schema stored a cue and the witness, but no span. Recover the
    # last literal encoded by that cue. Never compare or regenerate its reason.
    if item.get("cue") in ("互动","近况") or not item.get("cue"):
        match = re.search(r"「([^」]+)」", item.get("reason",""))
        if match:
            return match[1]
        parts = [s.strip() for s in re.split(r"[。！？!?；;\n■]",cleaned) if s.strip()]
        return parts[0] if len(parts) == 1 else ""
    for key, pattern, _, _ in _V3_WIRE:
        if key == item["cue"]:
            hits = list(re.finditer(pattern,cleaned))
            return hits[-1][0] if hits else ""
    return ""
