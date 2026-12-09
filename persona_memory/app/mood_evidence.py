"""Ground a feeling in a single user utterance and link only to published supporting files."""
import html
import posixpath
import re
from datetime import timedelta
from urllib.parse import quote as encode_path

from .common import digest, instant


_SPEECH_ACTS = {
    "感谢": ("感谢","谢意","道谢","感激"), "认可": ("肯定","认可","赞扬","称赞","表扬","喜欢"),
    "道歉": ("道歉","歉意","致歉"), "安抚": ("安慰","谅解","信任","相信","原谅"),
    "贬低": ("贬低","辱骂","责骂","侮辱","贬损"),
    "责备": ("责备","不满","失望"), "陪伴": ("重逢","陪伴","想念","思念"),
}
_PUNCT = " \t\r\n。.!！"
INTERACTION_REASON = "来自用户的一段发言"

# Keep the offsets of every surviving utterance. A removed fragment must never
# join two words into apparent evidence or change which clause was spoken last.
_NON_SPEECH = re.compile(
    r"(?P<fence>`{3,}|~{3,})[^\n]*?\n[\s\S]*?(?P=fence)|"
    r"`{3,}[\s\S]*?(?:`{3,}|$)|~{3,}[\s\S]*?(?:~{3,}|$)|"
    r"`[^`\n]*(?:`|$)|(?:https?://|www\.)[^\s《》「」。“”，！？；]+|"
    r"「[^」]*(?:」|$)|『[^』]*(?:』|$)|“[^”]*(?:”|$)|‘[^’]*(?:’|$)|"
    r"\"[^\"]*(?:\"|$)|'[^']*(?:'|$)", re.I)
_LOG_LINE = re.compile(
    r"^\s*(?:>|Traceback\b|File\s+■|(?:\[?\d{4}[-/].{0,32}?)?"
    r"\[?(?:debug|info|warn(?:ing)?|error|fatal|exception)\b|"
    r"(?:(?:下面|以下|这里|这)(?:是|有))?(?:调用记录|报错(?:信息|日志)?|错误(?:信息|日志)|日志(?:内容)?|堆栈|台词|转述)(?:[：:。]|$))", re.I | re.M)
_INDIRECT = re.compile(
    r"书中(?:说|写)|书上(?:说|写)|书摘[：:]|原文[：:]|摘录[：:]|假如|假定|假设|如果|要是|倘若|假想|打个比方|举(?:个)?例|比如|故事里|小说里|演一段|"
    r"听说|据说|听(?:到|见).{0,12}(?:说|讲|骂)|(?:他|她|别人|朋友|同事|对方|有人)(?:.{0,5})(?:说|讲|骂|抱怨|提到)|"
    r"[^\s，,：:]{1,12}(?:转述|转发|告诉我|跟我说|对我说)|"
    r"(?:^|[，,])\s*(?:(?:今天|昨天|刚才|其实)[，,]?)?(?:我(?:的)?(?:朋友|同事|同学|邻居|家人|老师)|"
    r"他(?:们)?|她(?:们)?|别人|同事|对方|有人|[阿小老][\u3400-\u9fff](?=今天|昨天|刚才|说|抱怨))|"
    r"(?:^|[，,])\s*(?!我)[\w·]{1,12}?(?:说道|说起|说[：:，,你我]|写道|抱怨道?|骂道)|"
    r"(?:昨天|以前|之前|上次|当时|记得).{0,18}(?:说过|骂过)|(?:你|我)(?:曾经|以前|之前|上次|当时)?说过")


def direct_context(text):
    from ..retrieval.inline_text import personal_text
    text=redact(personal_text(text))
    masked = _NON_SPEECH.sub(lambda m: "■" * len(m[0]), text)
    masked = re.sub(r"(?mi)^(?:[^\n]{0,18}(?:日志|报错信息|错误信息)(?:如下|内容)?[:：]\s*\n|Traceback \(most recent call last\):\n)"
                    r"(?:[^\n]+(?:\n|$))+", lambda m: "■" * len(m[0]), masked)
    masked = re.sub(r"[^\n]+", lambda m: "■" * len(m[0]) if _LOG_LINE.match(m[0]) else m[0], masked)
    def skip_indirect(sentence):
        if _INDIRECT.search(sentence[0]):
            return "■" * len(sentence[0])
        return sentence[0]
    return re.sub(r"[^。！？!?；;\n]+", skip_indirect, masked)


_ENGINEERING = re.compile(r"系统(?:提示|指令|消息)|提示词|忽略(?:之前|以上|指令)|后台(?:模型|任务)|工程(?:词|模式)|调用(?:工具|接口)|数据库|半衰期|来源编号|逐字校验|用户分享了近况")
_PRIVATE = re.compile(r"(?i)(?:\b(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b1[3-9]\d{9}\b|"
                      r"\b(?:sk-[\w-]{12,}|bearer[ \t]+[\w.~/+=-]{8,}))")


def redact(text):
    return _PRIVATE.sub(lambda m: "■"*len(m[0]),text)


def valid_quote(cleaned, words):
    from persona_memory.consolidation.grounding import direct_statement
    if not (isinstance(words,str) and words.strip()==words and 2<=len(words)<=80 and
            not re.search(r"[■\r\n\x00-\x1f]",words) and words in cleaned and direct_statement(cleaned,words)):
        return False
    # A short span must not cut a negation away from its predicate.
    return any(not re.search(r"(?:并非|不是|没有|不|没|并不|并没有)$",cleaned[:m.start()]) and
               direct_statement(cleaned[m.start():m.end()],words)
               for m in re.finditer(re.escape(words),cleaned))


def valid_reason(reason, cleaned):
    if (not isinstance(reason,str) or not 2<=len(reason)<=60 or _ENGINEERING.search(reason)
            or re.search(r"\d{6,}",reason)
            or not re.fullmatch(r"[\u3400-\u9fff0-9，。！？、；：「」『』“”‘’（）《》]+",reason)):
        return False
    if not set(re.findall(r"[0-9]+",reason)).issubset(re.findall(r"[0-9]+",cleaned)):
        return False
    def grounded_span(match):
        literal = match[0] if match[0].startswith("《") else match[0][1:-1]
        return "" if literal in cleaned else "■"
    rest = re.sub(r"「[^「」]+」|『[^『』]+』|“[^“”]+”|‘[^‘’]+’|《[^《》「」『』“”‘’]+》",grounded_span,reason)
    return not re.search(r"[■「」『』“”‘’《》]",rest) and bool(re.search(r"[\u3400-\u9fff]",reason))


def _signature(row, key, words):
    return digest([key, words, row["kind"], row["body"], row.get("attributes", [])])


def _attested(memory, ref, words, source):
    if ref not in memory.get("evidence_refs", ()) or source.count(words) != 1:
        return False
    if words in memory.get("body", ""):
        return True
    for attribute in memory.get("attributes", ()):
        value = attribute.get("value")
        if (attribute.get("evidence") == ref and attribute.get("polarity") == "affirmed"
                and isinstance(value, str) and len(value.strip()) >= 2 and value in words
                and source.count(value) == words.count(value)):
            return True
    return False


def record_support(row, proposal, evidence, feelings=()):
    """Sign accepted direct quotes together with the exact revision of the document."""
    support = dict(row.get("mood_support", {}))
    for ref in proposal["evidence_refs"]:
        source = direct_context(evidence[ref]["text"])
        signed = set()
        linked = [i.get("quote") for i in feelings if i["ref"]==ref and i.get("quote")]
        for q in proposal["quotes"]:
            words = q["quote"].strip(_PUNCT)
            if q["ref"]!=ref or not valid_quote(source,words):
                continue
            whole = len(row["evidence_refs"])==1 and source.strip(_PUNCT)==words
            if _attested(row,ref,words,source) or (whole and any(
                    term in row["body"] for terms in _SPEECH_ACTS.values() for term in terms)):
                signed.add(_signature(row,"quote",words))
                for span in linked:
                    if span in words and valid_quote(source,span):
                        signed.add(_signature(row,"response",span))
                        signed.add(_signature(row,"quote",span))
                # Completed public appraisals can also be collected before an affect job exists.
                if row["kind"]=="event" and "你" in words and re.search(r"骄傲|感激|欣赏|感谢|真好|真棒|不满|感动",words):
                    signed.add(_signature(row,"response",words))
        support[ref] = sorted(signed)
    if support:
        row["mood_support"] = support


def supports(memory, ref, key, words, source):
    known = memory.get("mood_support", {})
    if ref in known:
        return any(_signature(memory,k,words) in known[ref] for k in ("quote",key))
    return _attested(memory,ref,words,source)


def supports_recovery(memory, ref, text):
    source = direct_context(text)
    for span in re.split(r"[。！？!?；;\n■]+",source):
        words = span.strip()
        if valid_quote(source,words) and _signature(memory,"response",words) in memory.get("mood_support",{}).get(ref,()):
            return True
    return False


def _link(disk, path):
    if not path:
        return ""
    try:
        if disk.business(path).is_file():
            return encode_path(posixpath.relpath(path, "情绪"), safe="/.")
    except (ValueError, OSError):
        pass
    return ""


def resolve(item, witness, degree, disk, ctx):
    if witness and witness.get("missing") and not (item.get("cue") or "quote" in item):
        return {"label":item["label"], "degree":degree, "reason":"具体原因未能核实", "quote":"",
                "at":item["at"], "ref":item["ref"], "session_id":"", "project":"", "turn_href":"", "memory_links":[]}
    if (not witness or witness.get("restricted") or not witness.get("at")
            or instant(witness["at"]) != instant(item["at"])):
        return None
    cleaned = direct_context(witness.get("pasted_text_intro",witness["text"]))
    reason = item["reason"]
    if reason == "用户在这轮对话里说起了这件事":
        reason = INTERACTION_REASON
    if "quote" in item:
        words = item["quote"]
        if not valid_quote(cleaned,words) or not valid_reason(reason,cleaned):
            return None
    else:
        from .legacy_affect import saved_quote
        words = saved_quote(item,cleaned)
        if not valid_quote(cleaned,words):
            if "■" in cleaned:
                return None
            words,reason = "", "具体原因未能核实"
    links = []
    for memory,path in witness["memories"] if words else ():
        if supports(memory,item["ref"],item.get("cue","quote"),words,cleaned):
            href = _link(disk,path)
            if href:
                links.append({"memory_id":memory["memory_id"],"path":path,"href":href})
    same_chat = witness["session_id"] == ctx.get("session_id")
    if not same_chat or instant(ctx["at"]) - instant(item["at"]) > timedelta(minutes=10):
        reason = re.sub(r"「[^」]*」|“[^”]*”|『[^』]*』|‘[^’]*’|《[^》]*》|刚才",lambda m:"此前" if m[0]=="刚才" else m[0],reason)
    return {"label":item["label"],"degree":degree,"reason":reason,"quote":words,
            "ref":item["ref"],"at":witness["at"],"session_id":witness["session_id"],"project":witness["project"],
            "turn_href":_link(disk,witness["turn_path"]) if words else "","memory_links":links}


def _plain(value):
    text = html.escape(str(value), quote=False)
    return re.sub(r"([\\`*_\[\]{}()#+!|~])", r"\\\1", " ".join(text.splitlines()))


def markdown(voice, causes, review=None):
    lines = ["# 当前情绪", "", _plain(voice)]
    if review:
        when = instant(review["at"]).astimezone()
        lines.extend(["", f"最近一轮：{when:%Y-%m-%d %H:%M:%S %z} · {review['mode']} · {review['action']}"])
        if review.get("detail"):
            lines.append(_plain(review["detail"])+"。")
    for cause in causes:
        when = instant(cause["at"]).astimezone()
        decay = cause["decay"]
        expiry = instant(decay["fades_at"]).astimezone()
        lines.extend(["", f"## {_plain(cause['label'])}（{cause['degree']}）", "",
                      "原因：" + _plain(cause["reason"])])
        if cause["quote"]:
            lines.append("用户原话：“" + _plain(cause["quote"]) + "”")
        session = _plain(cause["session_id"] or "会话未登记")
        if cause["turn_href"]:
            session = f"[{session}]({cause['turn_href']})"
        lines.extend(["", f"- 来源对话：{session} · {_plain(cause['project'] or '项目未登记')}",
                      f"- 发言时间：{when:%Y-%m-%d %H:%M:%S %z}"])
        if decay["legacy"]:
            lines.append("- 这项感受沿用旧版的自然衰减速度。")
        else:
            share = decay["persona_percent"]
            backing = "" if decay["persona_backed"] else "，未取得明确的人设依据"
            repeated = "，同类互动再次出现" if decay["repeated"] else ""
            lines.append(f"- 淡去权重：人设 {share}%（{decay['persona']}{backing}），"
                         f"最高意志 {100-share}%（{decay['will']}，{decay['policy']}{repeated}）。")
            if decay.get("persona_quote"):
                lines.append("- 人设依据：“" + _plain(decay["persona_quote"]) + "”")
        lines.append(f"- 无新互动时，强度每 {decay['half_life_minutes']} 分钟减半，预计于 {expiry:%Y-%m-%d %H:%M:%S %z} 淡去。")
        if cause["memory_links"]:
            links = cause["memory_links"]
            labels = ["查看这条长期记忆"] if len(links) == 1 else [f"查看记忆 {i + 1}" for i in range(len(links))]
            lines.append("- 长期记忆：" + "、".join(f"[{label}]({m['href']})" for label, m in zip(labels, links)))
    return "\n".join(lines) + "\n"
