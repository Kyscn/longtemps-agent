"""Verify background proposals against quoted user speech and the frozen candidates."""

import re
from datetime import date
from unicodedata import normalize


MUTE_REQUEST = re.compile(r"^(?:请|以后|接下来|麻烦你|请你|你)?\s*(?:别再|不要再|不用再)提(?:起|及)?")


_ACTION_CUES = {
    "pin": r"置顶|记牢|牢牢记住|一定.{0,4}记住|永久记住",
    "unpin": r"取消置顶|撤销置顶|(?:别|不要|不用)(?:把[^，。]{1,12})?置顶",
    "restore": r"恢复|移回|放回|取回",
    "revoke": MUTE_REQUEST.pattern + r"|撤回|作废|忘掉|忘了那|删除|别再?叫我|别再?称呼|不要再?叫我|别再用|不要再用|不用再叫我",
    "correct": r"更正|纠正|改正|改一下|记错|说错|改成",
    "confirm": r"确认|没记错|确实|的确|真的|还是|仍然|就是",
}
_NON_ASSERTION = re.compile(
    r"假如|假设|如果|要是|假定|举例|打个比方|比如|听说|据说|转述|复述|"
    r"(?:她|他|你|助手|模型|别人|朋友|同事|同学)(?:刚才|之前|当时|曾经|曾|又)?(?:告诉我|问(?:我)?|说|提到)|"
    r"(?:说|问|表示|写道|提到)[：:「“\"]|(?:小[一-龥]|老师|店员|同伴|室友)(?:告诉我|说|问)|"
    r"原话是|这样写|写着|台词|念一遍|不确定|说不准|不记得|记不清|未必|也许|或许|好像|是不是|"
    r"是否|对不对|能不能|会不会|请(?:帮我)?确认|我想确认|想知道|帮我查|我想问|"
    r"没有确认|没确认|不确认|不要确认|不想确认|无法确认|[？?]|吗[。！!\s]*$"
)
_CANCELLED_ACTION = re.compile(
    r"(?:不要|不用|别再?|没有|并未|不想|我没)(?:要求|让你|请你|打算|要)?(?:把.+?)?(?:记牢|确认|恢复|撤回|更正|删除|忘掉|作废)"
)
_CONTROL_WORDS = re.compile(
    r"我指的是|我是指|我说的是|(?:这|那)(?:一)?(?:次|个|件|条|顿|回|家|天)|"
    r"记忆|经历|事情|我确认|我确定|的确|确实|真的|我记得|就是|记牢|置顶|"
    r"再次|仍然|还是|用户|以前|当时|后来|之前|现在|上次|曾经|这次|请把|那里|"
    r"[我你他她把和也都在有了的过是于从又到时说，。！？、：；\s]+"
)
_NEGATIVE = re.compile(r"(?:没有|从未|没|不|无)(?!错|过)[一-龥]{0,3}")


def _norm(text):
    return normalize("NFKC", text).lower().replace("真的", "").replace("确实", "").replace("的确", "")


def _chunks(text):
    return [word for word in _CONTROL_WORDS.split(text) if len(word) >= 2]


def _anchors(row):
    """Names and exact, dated or attributed facts from a server-supplied record."""
    entities = row.get("entities", [])
    terms = {v for v in entities if isinstance(v, str) and len(v.strip()) >= 2}
    for attr in row.get("attributes", []):
        value = attr.get("value")
        if isinstance(value, str) and len(value.strip()) >= 2:
            terms.add(value)
        if attr.get("key") in {"nickname", "address_as", "preferred_name"}:
            terms.update({"昵称", "称呼"})
    if row.get("event_date"):
        try:
            day = date.fromisoformat(row["event_date"])
        except (TypeError, ValueError):
            pass
        else:
            terms.update({day.isoformat(), f"{day.month}月{day.day}日", f"{day.month}月{day.day}号",
                          f"{day.year}年{day.month}月{day.day}日", f"{day.year}年{day.month}月{day.day}号"})
    return {_norm(term.strip()) for term in terms if term.strip()}


def _match(text, candidates):
    """Intersect all positive discriminators, preserving ties and conflicting cues."""
    command = MUTE_REQUEST.match(text.strip())
    if command:
        # A short, verbatim object of a direct mute command can identify a topic in the body.
        # Require uniqueness at the caller, even when two separate cards share the same name.
        subject = re.sub(r"(?:这|那)(?:件事|个事|条记录)(?:情)?[了吧。！!\s]*$", "", text.strip()[command.end():])
        subject = subject.strip(" 了吧。！!")
        if re.fullmatch(r"[\w·-]{2,40}", subject):
            matches = {r["memory_id"] for r in candidates if subject in r.get("body", "")}
            if matches:
                return matches, matches
    source = _norm(text)
    anchors = {row["memory_id"]: _anchors(row) for row in candidates}
    bodies = {row["memory_id"]: _norm(row.get("body", "")) for row in candidates}
    terms = set().union(*anchors.values())
    mentioned = {term for term in terms if term in source}
    # Mask named entities/attribute values before looking for further scene details.
    # Otherwise a shared shop's adjacent particle can spuriously favor one event.
    def remaining(value):
        for term in sorted(mentioned, key=lambda s: (-len(s), s)):
            value = value.replace(term, " ")
        return _chunks(value)

    fragments = remaining(source)
    evidence_sets = [
        {key for key in anchors if term in anchors[key] or term in bodies[key]}
        for term in mentioned
    ]
    for year, month, day in re.findall(r"(?<!\d)(\d{4})年(\d{1,2})月(\d{1,2})[日号]", source):
        # A month/day match must not silently discard an explicit, conflicting year.
        when = f"{year}-{int(month):02d}-{int(day):02d}"
        evidence_sets.append({r["memory_id"] for r in candidates if r.get("event_date") == when
                              or when in bodies[r["memory_id"]]})
    body_chunks = {key: remaining(body) for key, body in bodies.items()}
    # A short complete word or a three-character scene detail can identify an
    # event even when the old record predates the structured attributes.
    details = set(fragments)
    details.update(word[i:i + 3] for word in fragments for i in range(len(word) - 2))
    for detail in details:
        matches = {key for key, chunks in body_chunks.items()
                   if any(detail == word or (len(detail) >= 3 and detail in word) for word in chunks)}
        if matches:
            evidence_sets.append(matches)
    if not evidence_sets:
        return set(), set()
    return set.intersection(*evidence_sets), set.union(*evidence_sets)


def _answer(text, candidates):
    # A natural answer may explicitly exclude a candidate before identifying the other.
    correction = re.fullmatch(r"\s*(?:我指的)?不是.+?[，,。\s]*(?:而是|是指|我是指|我说的是|是)(.+)", text)
    if correction:
        text = correction.group(1)
    if re.search(r"不是|不要|排除|除了|跳过|算了|不选|都行|都可以|或者|[或和]那", text):
        return ""
    # Neither an internal ID nor an ordinal in a hidden list is a user-facing clue.
    for row in candidates:
        text = text.replace(row["memory_id"], " ")
    return re.sub(r"第[一二三四五六七八九十\d]+(?:个|项|条|件|号)", " ", text)


def _explicit(action, text):
    if not re.search(_ACTION_CUES[action], text):
        return False
    if action == "pin" and re.search(_ACTION_CUES["unpin"], text):
        return False
    return action == "unpin" or not _CANCELLED_ACTION.search(text)


def _confirms(text, row):
    # Acknowledgements or pin requests alone cannot reset this statement's clock.
    if any(_explicit(op, text) for op in ("pin", "unpin", "restore", "revoke", "correct")):
        return False
    # A purely referential reply identifies an event, without reasserting its truth.
    selection = re.search(r"我(?:指的是|说的是|选的是|选择|选)|(?:就是|是指)[^，,。；;！!]{1,50}(?:那|这)(?:一)?(?:次|件|条|顿|回)", text)
    if selection:
        restatements = re.split(r"[，,。；;！!]", text[selection.end():])[1:]
        if not any(_confirms(clause, row) for clause in restatements if clause.strip()):
            return False
    if re.search(r"(?:今天|昨天|刚才|这次).{0,6}又|另一次|另一个|另一家", text):
        return False
    if not (_explicit("confirm", text) or re.search(r"我(?:本人|自己|现在|目前|一向|一直|上次|那天|当时|喜欢|偏好|习惯|爱|不)", text)):
        return False
    normalized = _norm(text)
    body = _norm(row.get("body", ""))
    attrs = row.get("attributes", [])
    literals = [body] + [_norm(a["value"]) for a in attrs if isinstance(a.get("value"), str)]
    negative_cues = _NEGATIVE.findall(normalized.replace("没记错", ""))
    if any(not any(cue in value for value in literals) for cue in negative_cues):
        return False
    if (any(a.get("polarity") == "denied" for a in attrs) or _NEGATIVE.search(body)) and not negative_cues:
        return False
    # Reassert a feature or scene beyond merely naming a location/object.
    for entity in row.get("entities", []):
        normalized = normalized.replace(_norm(entity), " ")
    if any(len(value) >= 2 and value in normalized for value in literals if value):
        return True
    return bool(_match(normalized, [row])[0])


def _candidate_refs(rows):
    return [{"memory_id": row["memory_id"], "revision": row["revision"]} for row in rows]


def validate_intent(action, fields, target, candidates, quotes, *, purpose, clarification=None,
                    source_texts=None):
    """Return verified fields for T05. No state transitions take place here.

    The caller checks quote spans against writable user turns, filters candidates to
    the task/role and checks the target revision. Pass complete source_texts so an
    excerpt from a conditional or reported sentence cannot become an instruction.
    """
    if not isinstance(fields, dict):
        raise ValueError("用户操作 fields 须为对象")
    if purpose not in {"extract", "clarify"} or action not in {"mention", "confirm", "revoke", "pending", "resolve"}:
        raise ValueError("任务未登记此操作")
    if (purpose == "clarify") != (action == "resolve"):
        raise ValueError("消歧操作与登记任务的用途不符")
    allowed_keys = {"requested_action"} if action == "pending" else set()
    if fields.keys() != allowed_keys:
        raise ValueError("动作字段与登记的操作格式不符")
    spans = []
    for ref, excerpts in quotes.items():
        full = source_texts.get(ref) if source_texts is not None else None
        for excerpt in excerpts:
            if source_texts is not None and (not isinstance(full, str) or excerpt not in full):
                raise ValueError("操作证据缺乏完整用户原话")
            utterance = full if full is not None else excerpt
            if _NON_ASSERTION.search(utterance):
                raise ValueError("假设、转述、疑问或不确定的用户原话不能支持此操作")
            if excerpt.strip():
                spans.append((excerpt, utterance))
    if not spans:
        raise ValueError("操作缺少用户原话")
    current = [row for row in candidates if row.get("status", "current") == "current"]
    if action == "pending":
        if target is not None:
            raise ValueError("待澄清不能预选目标")
        operation = fields["requested_action"]
        if not isinstance(operation, str) or operation not in _ACTION_CUES:
            raise ValueError("未知的待澄清动作")
        scopes = [utterance for excerpt, utterance in spans
                  if _explicit(operation, excerpt) and _explicit(operation, utterance)]
        if not scopes:
            raise ValueError("原话没有明确提出所请求的操作")
        matched = set()
        for utterance in scopes:
            narrowed, related = _match(utterance, current)
            matched.update(narrowed or related)
        relevant = [row for row in current if not matched or row["memory_id"] in matched]
        return {"requested_action": operation, "candidate_refs": _candidate_refs(relevant),
                "candidate_ids": [row["memory_id"] for row in relevant]}

    if target is None or (target["memory_id"], target["revision"]) not in {
        (r["memory_id"], r["revision"]) for r in current
    }:
        raise ValueError("操作缺少有效的候选目标及版本")
    if action == "resolve":
        if not isinstance(clarification, dict) or not isinstance(clarification.get("clarification_id"), str) or not clarification["clarification_id"].strip():
            raise ValueError("消歧缺少服务登记的待澄清项")
        if len(quotes) != 1:
            raise ValueError("消歧必须来自同一真实答复")
        if "candidate_refs" in clarification:
            frozen = clarification["candidate_refs"]
            if not isinstance(frozen, list) or any(not isinstance(r, dict) or not isinstance(r.get("memory_id"), str) or type(r.get("revision")) is not int for r in frozen):
                raise ValueError("待澄清候选版本无效")
            registered = {(r["memory_id"], r["revision"]) for r in frozen}
            if registered != {(r["memory_id"], r["revision"]) for r in current}:
                raise ValueError("待澄清的候选集合或版本已经改变")
    expected = {target["memory_id"]}
    for excerpt, utterance in spans:
        if action == "confirm" and not (_confirms(excerpt, target) and _confirms(utterance, target)):
            continue
        if action == "revoke" and not (_explicit("revoke", excerpt) and _explicit("revoke", utterance)):
            continue
        if action == "resolve":
            excerpt, utterance = _answer(excerpt, current), _answer(utterance, current)
        if all(_match(text, current)[0] == expected for text in (excerpt, utterance)):
            return {"clarification_id": clarification["clarification_id"]} if action == "resolve" else {}
    raise ValueError("用户原话没有唯一指向该候选或没有明确支持所提动作")
