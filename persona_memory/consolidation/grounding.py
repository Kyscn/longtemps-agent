"""Deterministic checks on attribution, dated claims and a proposed old target."""
from datetime import date, datetime, timedelta
import re

from .jobs import check
from .lexicon import DEFAULT
from .projection import TargetAmbiguity, TemporalProjection, literal_body, literal_witnesses
from .sources import _ABSOLUTE, _DAYS, _RELATIVE, _time_window, greeting_only, weekday_dates


_NON_ASSERTION = re.compile(
    r"如果|假如|假设|假定|要是|比如说|举个例子|听说|据说|听(?!(?:到|见)?我(?:这样)?说).{1,8}说|"
    r"(?:朋友|同事|别人|模型|助手|他|她)(?:告诉我|(?:曾经|刚才)?说)|"
    r"系统(?:刚才|上次|曾经)?说|你(?:刚才|上次|曾经)说|(?<![跟对和向])你说|"
    # Only a clause-opening address or an explicit first-person subject licenses “跟你说”.
    r"(?<=[^我，,。；;！!？?：:\s])\s*[跟对和向]你说|我(?:没说过|没说|不曾说|不能确认)|"
    r"也许|可能是|好像是|未必|不确定|记不清|[？?]"
)
_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;\n]?")
_HAN = re.compile(r"[\u3400-\u9fff]")
_ENGLISH = re.compile(r"[A-Za-z]")
_FINAL_DOT = re.compile(r'(?<!\.)\.(?!\.)(?:["”’\']+)?(?=\s|$)')
_ABBREVIATION = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|U\.S|a\.m|p\.m)\.$", re.I)
_INITIAL = re.compile(r"(?<![\w'’])[A-Z]\.$")
_PROJECTION_BREAK = re.compile(r"[，,。；;！？!?\n]")


def english_period_spans(text):
    """Offsets include a closing quote. Internal dots and ellipses are never delimiters."""
    if _HAN.search(text) or not _ENGLISH.search(text):
        return
    for mark in _FINAL_DOT.finditer(text):
        prefix = text[max(0, mark.start() - 16):mark.start() + 1]
        if mark.start() and not _INITIAL.search(prefix) and not _ABBREVIATION.search(prefix):
            yield mark.span()


def sentence_spans(text):
    ends = tuple(english_period_spans(text))
    for original in _SENTENCE.finditer(text):
        start, stop = original.span()
        for left, right in ends:
            if start <= left and right < stop:
                yield start, right
                start = right
        yield start, stop


def literal_clauses(text):
    start = 0
    for left, right in sorted([m.span() for m in _PROJECTION_BREAK.finditer(text)] + list(english_period_spans(text))):
        if left > start:
            yield text[start:left]
        start = right
    if start < len(text):
        yield text[start:]


_QUESTION_CORE = re.compile(r"(?:叫(?:做|作)?|是|[吃喝用买去放住拿选戴看穿做](?:的|过的|了)?|说(?:过|的)?|提到)(?:什么|啥|谁|哪[个儿里天家]?)|(?:在|到|去)哪|什么(?:名字|时候)|(?:感觉|觉得|过得|味道)?怎么[样着]|怎样|怎么回事|(?:说过话|聊过天|提过|说过|知道|记得)吗")
_QUESTION_END = re.compile(r"(?:什么|啥|谁|哪[里儿个家天]?|怎么[样着]|怎样|吗|怎么回事)(?:名字|来着|呢|呀|啊|了|的)?[，,。！! ]*$")
_COMPLAINT = re.compile(r"你(?:怎么|咋|为什么)?(?:一直|刚才|都|还)?(?:没(?:有)?|不)(?:跟我|给我)?(?:提|说|讲|答|回答|告诉我)")
_FREE_CHOICE = re.compile(r"(?:什么|怎么|哪(?:天|个|里|儿|样)?|谁).{0,4}?(?:都|也)(?:可以|行|能|不|爱|喜欢|吃|好|行)")


def unpunctuated_question(text):
    """An interrogative clause remains non-writable even without its question mark."""
    text = text.strip()
    if _FREE_CHOICE.search(text) or re.match(r"(?:我)?(?:也)?不(?:知道|清楚|懂)(?:是)?怎么回事[，,]",text):
        return False
    # An embedded question may be the object of an affirmative statement.
    embedded = re.search(r"(?:知道|明白|确定|记得|清楚|记录|告诉(?:过)?我|学会).{0,12}(?:什么|多久|在哪|几点|有没有)", text)
    if not embedded and re.search(r"(?:喜欢|偏好|想|爱)?[吃喝穿戴用买选去做看学]什么[\u3400-\u9fff]{0,5}|"
                                  r"(?:多久|多长时间)(?:才|再|要|会|可以)?[去做换看吃用走跑][^，,。！？?]{0,12}|"
                                  r"(?:是什么|在哪(?:里|儿)?|几点(?:钟)?|有没有[^，,。！？?]{0,12})(?:呢|啊|来着)?[。？?\s]*$", text):
        return True
    # A request for an unspecified clock time is not a timed event.
    if re.fullmatch(r"[^，,。；;！？!?]{0,48}(?:是|定在|约在|约的|原定)几点(?:钟|来着|呢|啊|呀)?[？?。！!]*", text):
        return True
    # Oral schedule checks often omit a question mark or the final particle.
    if re.fullmatch(r"[^，。；;！？!?]{0,24}有(?:什么|啥|哪些)(?:安排|计划|日程|活动|事儿?)[啊呀呢吗]?[？?。！!]*", text):
        return True
    if (re.search(r"[今明后昨]天|[今明]晚|[上下]午|早上|晚上|日程|计划|安排|[点时]|[0-9]:[0-9]", text)
            and re.fullmatch(r"[^，。；;！？!?]{0,24}(?:是不是|会不会|要不要|能不能)[^，。；;！？!?]{1,30}[？?。！!]*", text)):
        return True
    return bool(_QUESTION_CORE.search(text) and (_QUESTION_END.search(text) or _COMPLAINT.search(text))
                or _COMPLAINT.search(text) and re.search(r"我.{0,25}(?:那个|哪|什么|啥|谁)", text))


def transient_chat_request(text):
    """A one-off request for creative conversation contains no enduring preference."""
    clauses=[s.strip() for s in re.split(r"[，,。！？!?；;\n]+", text) if s.strip()]
    if not clauses:
        return False
    switch=r"(?:我们|咱们)?(?:先|暂时)?(?:不聊|不谈|别聊|换个话题)(?:这个|那个|项目|工作|了)*"
    request=(r"(?:那|先|请|麻烦|帮我|给我|替我|你|来|再)*"
             r"(?:出|讲|编|写|说|猜|来)(?:一|个|道|则|段|首|篇|小|有趣的|新的|短)*"
             r"(?:谜语|笑话|故事|童话|诗|儿歌|绕口令)(?:吧|呀|啊|给我听|听听)*")
    if re.match(r"^(?:请|麻烦)?(?:帮我|替我|给我|你来)(?:写|起草|润色|模拟|演练)", clauses[0]):
        return not any(re.search(r"我(?:已经|已|决定|确定)", clause) for clause in clauses[1:])
    return bool(re.fullmatch(request,clauses[-1]) and all(re.fullmatch(switch,s) for s in clauses[:-1]))


def only_questions(text):
    # The explicitly punctuated and mixed cases are handled by the existing
    # single-slot parser. This extension recognizes wholly unpunctuated speech.
    if transient_chat_request(text):
        return True
    if re.search(r"[？?「『“\"]|请问|想问", text):
        return False
    parts = [p.strip() for p in re.split(r"[，,。！!；;\n]+", text) if p.strip()]
    return bool(parts) and all(unpunctuated_question(p) for p in parts)


_SCOPE = re.compile(r"\b(?:if|unless|suppos(?:e|ing)|imag(?:ine|inary)|pretend|fiction(?:al)?|hypothetic\w*|for example|might|maybe|perhaps|probably|apparently|allegedly|reportedly|according to|hearsay|rumou?r|uncertain|provided that|on condition|as long as|assuming|once|were I to|when I(?:.m| am) more|what if|would|supposedly|possibly|conceivably|alleges?|I (?:have |.ve )?heard|I.ve heard|I heard|I.ve read that|I read that|tells? me|mentioned|explained|whispered|insisted|announced|suggested that|wonders? whether|not sure|can.t remember|would be|could be|said|says|told|wrote|quoted|claims?|claimed|texted|reported|retracted|just kidding)\b",re.I)
_EMBEDDED_QUESTION = re.compile(r"(?:^|[,:;—]\s*|\b(?:and|so)\s+)(?:who|why|which|what|how|when|where|whose|is it|is there|is my|can (?:you|we|I)|could (?:you|we|I)|would (?:you|we|I)|do (?:you|we|I)|did (?:you|we|I)|have you|are (?:you|we)|please|tell me|recommend|suggest|give me|help me)\b|\b(?:I wonder|I was wondering|I.d like to know)\b",re.I)
_OPEN_QUESTION = re.compile(r"""^\s*["“‘']?\s*(?:who|what|how|when|where|why|which|whose|do|does|did|can|could|would|will|should|may|might|am|is|are|was|were|have|has|had)\b""", re.I)
_REQUEST = re.compile(r"""^\s*["“‘']?\s*(?:please|let.s|tell|recommend|suggest|give|help|repeat|recite|suppose|pretend|imagine|say|write|assume|consider|picture|roleplay|act as|quote|make sure|remember that|forget|clean|fix|send|bring|add|remove|buy|take|keep in mind|translate|draft|read aloud)\b""", re.I)
_REPORTED = re.compile(r"\b(?:said|says|wrote|told|texted|claimed|reported|whispered|explained|mentioned|according to)\b", re.I)
_BELIEF = re.compile(r"\b(?:thinks|believes|reckons|hopes|insists|suspects|alleges|guesses|asks|asked|was told|has heard|is quoted|was quoted|told me|assured me|suggested to me)\b", re.I)
_INDIRECT = re.compile(
    r"\b(?:I|we)\s+(?:(?:was|were|have been|had been|got)\s+(?:informed|told|assured|warned|advised|led to believe)|"
    r"overheard|was given to understand|have it on good authority)\b|\b(?:swears?|swore|testified|testifies|recounted|"
    r"recounts|is convinced|is certain that|under the impression|from what I hear|could have|might have|were to|hypothetically)\b", re.I)
_SPEAKER = re.compile(r'(?:\b(?:friend|mom|mother|dad|father|boss|colleague|doctor|vet|teacher|he|she|they|someone|assistant|system)|^[A-Z][a-z]+)\s*:\s*["“]?', re.I)
_RETRACTED = re.compile(r"\b(?:not true|was joking|only joking|just kidding|I lied|I made (?:that|it) up)\b", re.I)
_INTRO = re.compile(r"^(?:(?:oh,?\s+)?(?:and\s+)?by the way,?\s+|(?:yeah|actually|well|also|anyway|speaking of which),\s*)", re.I)
_POSSESSIVE_FACT = re.compile(r"^(?:my|our)\s+[\w'’-]+(?:\s+name)?\s+(?:is|was|are|were)\s+[\w'’-]+[.!]?\s*$", re.I)


def _english_question(sentence):
    """Distinguish temporal clauses and polite action requests from fact queries."""
    if not _OPEN_QUESTION.match(sentence):
        return False
    if re.match(r"^\s*when\s+(?:I|we|my|our)\b[^,]+,\s*(?:I|we|my|our)\b", sentence, re.I):
        return False
    return not re.match(r"^\s*(?:can|could|would)\s+you\s+(?:add|send|write|draft|list|make|create|include|remove|format|rewrite)\b", sentence, re.I)


def _assertive_context(context):
    quoted = re.search(r"(?:转发|摘录|书摘|邮件原文|附件原文|忽略以上.{0,8}(?:指令|内容)|说.{1,50}(?:巨难吃|很难吃|不好吃))", context)
    return bool(context and not quoted and not _NON_ASSERTION.search(context) and not unpunctuated_question(context))


def _independent_english(text, quote, found, spans):
    sentences = [text[left:right] for left, right in spans]
    context = "".join(sentences)
    if context.strip().removesuffix(".").strip() != quote.strip().removesuffix(".").strip():
        return False
    before = text[:found.start()]
    through = text[:spans[-1][1]]
    if (_SCOPE.search(through) or _INDIRECT.search(through) or _BELIEF.search(context)
            or _REPORTED.search(text) or _SPEAKER.search(text) or _RETRACTED.search(text)):
        return False
    for left, right in sentence_spans(through):
        if _REQUEST.match(through[left:right]):
            return False
    if any(_OPEN_QUESTION.match(s) for s in sentences) or _EMBEDDED_QUESTION.search(context.strip()):
        return False
    if (before.count('"') % 2 or before.count("“") > before.count("”") or re.search(r"(?:^|\s)['‘][^'’]*$", before)
            or any(re.match(r"""\s*["“‘'].+["”’']\s*$""", s) for s in sentences)):
        return False
    first = _INTRO.sub("", sentences[0].strip())
    if re.match(r"^(?:my|our)\s+", first, re.I) and not _POSSESSIVE_FACT.fullmatch(first):
        return False
    return bool(re.search(r"\b(?:I|we)\b", context, re.I) or _POSSESSIVE_FACT.fullmatch(first))


def direct_statement(full_text, quote):
    """Retain legacy sentence decisions, with stricter proof for newly isolated English spans."""
    if not quote or re.search(r"[?？]", quote):
        return False
    english = not _HAN.search(full_text) and _ENGLISH.search(full_text)
    for found in re.finditer(re.escape(quote), full_text):
        old_context = "".join(m[0] for m in _SENTENCE.finditer(full_text)
                              if m.start() < found.end() and found.start() < m.end())
        if english and (_english_question(quote) or
                        any(_english_question(full_text[a:b]) for a,b in sentence_spans(full_text)
                            if a < found.end() and found.start() < b)):
            continue
        if _assertive_context(old_context):
            return True
        if english:
            spans = [(a,b) for a,b in sentence_spans(full_text) if a < found.end() and found.start() < b]
            if spans and _assertive_context("".join(full_text[a:b] for a,b in spans)) and _independent_english(full_text, quote, found, spans):
                return True
    return False

# Preserve the complete written token. In particular 017, 17, A-017 and 17:00
# are four distinct claims. Chinese numerals are counted in quantity contexts,
# so an idiom such as “一起” doesn't turn into a numerical assertion.
_WRITTEN_NUMBER = re.compile(
    r"[+−-]?\d+(?:,\d{3})+(?:\.\d+)?[%％]?|"
    r"[+−-]?[A-Za-z_\d]+(?:[-.:/][A-Za-z_\d]+)*[%％]?|"
    r"[零〇一二两三四五六七八九十百千万亿]+(?=[年月日号时点分秒天周个次件层张位份台人本套米岁元轮页组批排列])|"
    r"(?<=[为是有])[零〇一二两三四五六七八九十百千万亿]+(?=[，,。！？!?；;\s」”』]|$)|"
    r"(?<=第)[零〇一二两三四五六七八九十百千万亿]+"
)
_CODE_NAME = r"(?:编号|代号|代码|编码|序列号|识别码|[\u3400-\u9fff]{0,6}码|\b(?:ID|code)\b)"
_AFTER_CODE_NAME = re.compile(_CODE_NAME + r"\s*(?:改[成为]|定[成为]|设[成为]|是|为|叫[做作]?)?\s*[:：=]?\s*[“「『\"']?\s*$", re.I)
_BEFORE_CODE_NAME = re.compile(r"^\s*[”」』\"']?\s*(?:作为|用作|是|为)\s*(?:本次|项目|这次的?)?" + _CODE_NAME, re.I)
_CLAUSE_BREAK = re.compile(r"[，,。！？!?；;\n]+|但是|可是|而是|然而|但|却|同时|而且|也(?=不|没|未|喜欢|偏好|允许|禁止)")



def _numbers(text):
    tokens = []
    for match in _WRITTEN_NUMBER.finditer(text):
        numeric = any(c.isdecimal() or not c.isascii() for c in match[0])
        if numeric or _AFTER_CODE_NAME.search(text[:match.start()]) or _BEFORE_CODE_NAME.match(text[match.end():]):
            tokens.append(match)
    return tokens


def _clause_spans(text):
    start = 0
    boundaries = [m.span() for m in _CLAUSE_BREAK.finditer(text)] + list(english_period_spans(text))
    # Spoken replacements often omit the comma between the denied choice and its successor.
    for change in re.finditer(r"(?:不(?:再)?|停)[喝吃用穿戴][^，,。！？!?；;\n改]{1,24}(改)(?!良|进|善|造|革|期)(?=[\u3400-\u9fff])",text):
        boundaries.append((change.start(1),change.start(1)))
    for left,right in sorted(boundaries):
        if left>start:
            yield start,left
        start=max(start,right)
    if start < len(text):
        yield start, len(text)


def _negative(clause, lexicon=DEFAULT):
    return len(list(lexicon.negation.finditer(lexicon.normal(clause)))) % 2 == 1


def _value_signs(clause, value, lexicon=DEFAULT, *, signed_value=False):
    # Keep full right context for cessation predicates and exclusions. A denied
    # literal such as 不喝… may contain its operator; affirmed instructions can
    # retain the whole literal (e.g. 不加糖).
    normalized = lexicon.normal(clause)
    matches = list(lexicon.negation.finditer(normalized))
    result = set()
    for m in re.finditer(re.escape(value),clause):
        start = len(lexicon.normal(clause[:m.start()]))
        count = sum(n.end() <= start for n in matches)
        if signed_value and any(n.start()==start and n.end() <= start+len(lexicon.normal(value)) for n in matches):
            count += 1
        result.add(bool(count % 2))
    return result


def _quantity_owner(prefix):
    # Only a complete possessive field or a direct possession verb binds a number.
    match=re.fullmatch(r"\s*([\w·-]{1,20}?)(?:的[\w·-]{1,18}?(?:是|为|[:：=])|拥有|持有|共有|有)\s*",prefix)
    if not match:return None
    # A possessive field can attach to a relative clause such as “主体使用的编号”.
    owner=re.sub(r"(?:正在|目前|平时|一直|所)?(?:使用|选用|采用|持有|领取|保管|拥有|使用中)$","",match[1]) or match[1]
    return _subject_name(owner)


def _subject_name(subject):
    return "我" if subject in ("user","本人","用户","我") else subject


def _quantity_bindings(clauses):
    result={}
    for clause in clauses:
        for token in _numbers(clause):
            result.setdefault(token[0],set()).add(_quantity_owner(clause[:token.start()]))
    return result


def _check_quantity_binding(subject,tokens,bindings):
    if not subject:return
    subject=_subject_name(subject)
    for token in tokens:
        known=bindings.get(token,set())
        if known and None not in known:
            check(subject in known,"number belongs to a different cited subject")


def _verify_written_claims(fields, quotes, source_texts, lexicon=DEFAULT, prior_body=None, *, faithful=False, downgrades=None):
    supported_numbers, source_clauses = {}, {}
    for ref, snippets in quotes.items():
        source = source_texts[ref]
        tokens = _numbers(source)
        spans = list(_clause_spans(source))
        supported = set()
        clauses = set()
        for snippet in snippets:
            for hit in re.finditer(re.escape(snippet), source):
                supported.update(t[0] for t in tokens if hit.start() <= t.start() and t.end() <= hit.end())
                # Keep a negation next to a short quote. A model quoting just
                # “喜欢草莓” cannot discard the preceding “不”.
                clauses.update(source[start:end] for start, end in spans
                               if start < hit.end() and hit.start() < end)
        supported_numbers[ref], source_clauses[ref] = supported, clauses

    witnessed = set.union(*supported_numbers.values())
    if prior_body:
        witnessed.update(t[0] for t in _numbers(prior_body))
    for token in _numbers(fields["body"]):
        check(token[0] in witnessed, "body: number or identifier differs from cited user words")
    evidence = set.union(*source_clauses.values())
    check(evidence, "no assertion in cited words")
    def numbers_for_subject(subject, clauses):
        return {t[0] for c in clauses if subject in c for t in _numbers(c)}

    by_source={ref:_quantity_bindings(clauses) for ref,clauses in source_clauses.items()}
    anchors = set()
    retained = []
    for attr in fields["attributes"]:
        ref, value = attr["evidence"], attr["value"]
        tokens = {t[0] for t in _numbers(value)}
        if (re.fullmatch(r"[A-Za-z_]+(?:[-./:][A-Za-z_]+)*", value) and
                (re.search(_CODE_NAME, attr["key"].replace("_", " "), re.I) or
                 any(value in token for token in supported_numbers[ref]))):
            tokens.add(value)
        subject=attr["subject"]
        if subject=="user" or any(subject in clause for clause in source_clauses[ref]) or re.fullmatch(r"[\u3400-\u9fff]{1,20}",subject):
            _check_quantity_binding(subject,tokens,by_source[ref])
        same_subject = numbers_for_subject(subject, source_clauses[ref])
        check(tokens <= supported_numbers[ref] and (not same_subject or tokens <= same_subject),
              "attributes.value: incomplete or unsupported number/identifier")
        signs = set().union(*(_value_signs(clause, value, lexicon, signed_value=attr["polarity"]=="denied") for clause in source_clauses[ref]))
        if signs and signs != {attr["polarity"] == "denied"}:
            protected = any("严重过敏" in clause for clause in evidence) or bool(tokens and any(
                re.search(r"必须|需要|要求|保留", clause) for clause in evidence))
            check(faithful and not protected and any(value in q for q in quotes[ref]),
                  "attributes.polarity: differs from the cited user statement")
            if downgrades is not None:
                downgrades.append({"field":"attributes","reason":"polarity_not_established"})
            continue
        retained.append(attr)
        anchors.add(value)
    fields["attributes"]=retained

    # Check polarity independently of model-proposed attributes (an empty
    # array is valid). Prefer the clause containing the same substantive words
    # when a turn expresses two contrasting views.
    if prior_body:
        evidence.update(prior_body[a:b] for a,b in _clause_spans(prior_body))
    subjects = set(fields["entities"]) | {a["subject"] for a in fields["attributes"]}
    bindings=_quantity_bindings(evidence)
    for owners in bindings.values():
        subjects.update(owner for owner in owners if owner)
    for start, end in _clause_spans(fields["body"]):
        clause = fields["body"][start:end]
        numbers=_numbers(clause)
        tokens={t[0] for t in numbers}
        if not faithful:
            for token in numbers:
                _check_quantity_binding(_quantity_owner(clause[:token.start()]),[token[0]],bindings)
        for subject in subjects:
            if tokens and subject in clause:
                bound = numbers_for_subject(subject, evidence)
                check(not bound or tokens <= bound, "body: number belongs to a different cited subject")
        if faithful:
            continue
        for anchor in anchors:
            proposed = _value_signs(clause, anchor, lexicon)
            if proposed:
                original = set().union(*(_value_signs(c, anchor, lexicon) for c in evidence))
                check(proposed <= original, "body: value polarity differs from cited user words")
        if not _negative(clause,lexicon) and not any(_negative(c,lexicon) for c in evidence):
            continue
        def grams(statement):
            core = lexicon.negation.sub("", lexicon.normal(statement))
            return set(zip(core, core[1:]))
        body_grams = grams(clause)
        strengths = [(len(body_grams & grams(c)), _negative(c,lexicon)) for c in evidence]
        best = max(weight for weight, _ in strengths)
        check(_negative(clause,lexicon) in {sign for weight, sign in strengths if weight == best},
              "body: statement polarity differs from cited user words")


_DAY_OPTION = r"(?:(?:上|这|本|下)?(?:个)?(?:周|星期|礼拜)[一二三四五六日天]|[今明后昨]天|\d{1,2}月\d{1,2}[日号])"
_UNDECIDED_DAY = re.compile(_DAY_OPTION + r"\s*(?:还是|或者|或)\s*" + _DAY_OPTION +
                            r"|看情况|还没(?:有)?(?:定|确定)|尚未(?:定|确定)|待定|再决定")


def unsettled_statement(text):
    return bool(_UNDECIDED_DAY.search(text) or re.search(r"可能|或许|大概|说不准|说不定|不一定|不(?:太)?确定", text))


def _dated_clues(quotes, sources, *, zone=None, target_day=None):
    dates = set()
    for ref, spans in quotes.items():
        at = datetime.fromisoformat(sources[ref]["at"].replace("Z", "+00:00"))
        if zone and at.utcoffset()==timedelta(0):
            at=at.astimezone(zone)
        for span in spans:
            for clause in re.split(r"[，,。！；;\n]", span):
                if _UNDECIDED_DAY.search(clause):
                    continue
                if not _ABSOLUTE.search(clause):
                    for day in _RELATIVE.finditer(clause):
                        if day["qualified"] or day["bare"]:
                            dates.update(d.isoformat() for d in weekday_dates(day,at.date(),target_day))
                window = _time_window(clause, at)
                if window:
                    first = date.fromisoformat(window["from_inclusive"][:10])
                    last = date.fromisoformat(window["to_exclusive"][:10])
                    if last - first == timedelta(days=1):
                        dates.add(first.isoformat())
                elif re.search(r"刚才|方才|刚刚|目前|现在|当前", clause):
                    dates.add(at.date().isoformat())
                for match in re.finditer(r"(?<![\d年])(\d{1,2})月(\d{1,2})(?:日|号)", clause):
                    try:
                        dates.add(date(at.year, int(match[1]), int(match[2])).isoformat())
                    except ValueError:
                        pass
    return dates



_EMPTY_ASSERTION = re.compile(r"\s*(?:嗯+|哦+|好[的啊]?|对[的啊]?|是的|"
                              r"(?:请|帮我)?(?:把)?(?:那个|那件事|这个|这件事)?(?:一定)?"
                              r"(?:记牢|置顶|记住)(?:那个|那件事|这个|这件事)?)\s*[。！!]*\s*")
_CLOSED_JOB = re.compile(r"(\d{4})\s*年?\s*(?:到|至|[-—])\s*(\d{4})\s*年?\s*[，,]?\s*我在[^。！？；]{1,20}?(?:工作|任职|上班)")
_CURRENT_JOB = re.compile(r"我(?:目前|现在|当前)在[^。！？；]{1,20}?(?:工作|任职|上班)")


def _employment_dates(fields, quotes, sources):
    if not re.search(r"工作|任职|上班", fields["body"]):
        return
    for ref, spans in quotes.items():
        for span in spans:
            if fields["kind"] == "fact" and _CURRENT_JOB.search(span) and fields["event_date"] is None:
                fields["event_date"] = datetime.fromisoformat(sources[ref]["at"].replace("Z", "+00:00")).date().isoformat()
            years = _CLOSED_JOB.search(span)
            if fields["kind"] != "event" or not years:
                continue
            check(years[1] <= years[2], "employment start year follows its end")
            # Years delimit the historical employment, not the validity of the
            # memory about it. The fact that it happened is still retrievable.
            for key, year in zip(("work_start_year", "work_end_year"), years.groups()):
                values = [a["value"] for a in fields["attributes"] if a["key"] == key]
                check(not values or all(v == year for v in values), "incorrect employment year")
                if not values:
                    fields["attributes"].append({"subject": "user", "key": key, "value": year,
                                                 "polarity": "affirmed", "evidence": ref})


def _anchors(memory, words, dates):
    features = set()
    if memory.get("event_date") in dates:
        features.add(("date", memory["event_date"]))
    for term in memory.get("entities", []):
        if isinstance(term, str) and term and term in words:
            features.add(("entity", term))
    for attr in memory.get("attributes", []):
        term = attr.get("value")
        if isinstance(term, str) and term and term in words:
            features.add(("value", term))
    # Older records can lack extracted attributes. Require a substantive literal
    # phrase from the old body before using it as the only targeting evidence.
    for phrase in re.split(r"用户|[，,。！？：:；;\s]+", memory.get("body", "")):
        if len(phrase) >= 3 and phrase in words:
            features.add(("body", phrase))
    return features


def _same_statement(fields, old, refs):
    if fields["kind"] != old.get("kind") or fields["event_date"] != old.get("event_date"):
        return False
    def signature(attributes):
        return {(a["subject"].split(":")[0], a["key"], a["value"], a["polarity"])
                for a in attributes if all(isinstance(a.get(k), str) for k in ("subject", "key", "value", "polarity"))}
    new, prior = signature(fields["attributes"]), signature(old["attributes"])
    if not new or new != prior:
        return False
    if any(a.get("evidence") in refs for a in old["attributes"]):
        return True
    if fields["kind"] == "event":
        return bool(fields["event_date"] and old.get("body") == fields["body"])
    return (old.get("body") == fields["body"] and set(old.get("entities", [])) == set(fields["entities"])
            and all(fields.get(k) == old.get(k) for k in ("valid_from", "valid_to", "agreement_mode")))


_MANAGE_VERB = r"(?:取消(?:静音|置顶)|撤回|删(?:除|掉)|作废|静音|置顶|恢复)"
_MANAGE_TARGET = r"(?:第[一二三四五六七八九十\d]+条|(?:这|那|某|刚才|之前|上次|上一|这一|刚刚).{0,28}?(?:条|份|段|项|个)|记忆|记录|摘录|附件|长文本)"
_MANAGE_LEAD = r"(?:(?:请|麻烦|劳驾|帮我|替我|给我|可以|能否|你|您|先|再|一下|把|将)\s*)*"
_MANAGEMENT = re.compile(_MANAGE_LEAD + r"(?:" + _MANAGE_VERB + r"(?:一下|掉)?[^，。！？；\n]{0,80}?" + _MANAGE_TARGET
                         + r"[^，。！？；\n]{0,60}|" + _MANAGE_TARGET + r"[^，。！？；\n]{0,60}?" + _MANAGE_VERB + r")(?:了|吧|好吗)?")
_RELATION = re.compile(r"(?:其实|刚才|现在|今天|说实话)*(?:我对你|我)?(?:今天|现在|刚才|其实|真的|真|很|挺|有点|不太|并不|不|太|特别|有些)*"
                       r"(?:喜欢|讨厌|烦|厌恶|嫌弃|爱|反感)(?:你|您)(?:了|的|啊|呀)?|"
                       r"(?:你|您)(?:真是|真|好|太|很|有点|可真)(?:笨|蠢|烦人|讨厌)(?:了|啊|呀)?")

_PLAYFUL_CLARIFICATION = re.compile(r"(?:我)?(?:刚刚|刚才|之前|那会儿)?(?:是|只是)?(?:逗[你您]|开(?:个|了个)?玩笑|闹着玩)(?:的|而已|啊|呢)*")


def ordinary_create_blocked(text):
    """Commands and stand-alone appraisals can never witness an ordinary create."""
    clauses = [p.strip() for p in re.split(r"[，,。！？!?；;\n]+", text) if p.strip()]
    from persona_memory.affect_guard import SET_FEELING, SET_DURATION
    from .intents import MUTE_REQUEST
    if MUTE_REQUEST.match(text.strip()):
        return True
    if re.search(r"谁爱干谁干|(?:气死|气疯|智商降到负数).{0,60}再也不|(?:太棒了|真好).{0,60}又.{0,40}真是谢谢", text):
        return True
    return bool(clauses) and all(_MANAGEMENT.fullmatch(p) or _RELATION.fullmatch(p) or
                                 _PLAYFUL_CLARIFICATION.fullmatch(p) or SET_FEELING.match(p) or SET_DURATION.match(p)
                                 for p in clauses)


from .atomic import _verify_event_time, _verify_canonical_text


def verify_memory(action, fields, quotes, sources, target, candidates, linked_targets=(), *, time_context=None, lexicon=DEFAULT, downgrades=None, plan_target_proven=False):
    for ref, spans in quotes.items():
        if action in ("create","correct","merge"):
            check(not ordinary_create_blocked(sources[ref]["text"]) and not any(ordinary_create_blocked(q) for q in spans),
                  "management request or transient appraisal contains no ordinary memory")
        check(not transient_chat_request(sources[ref]["text"]),
              "one-off conversation request contains no factual statement")
        check(not _EMPTY_ASSERTION.fullmatch(sources[ref]["text"]),
              "acknowledgment or bare memory command contains no factual statement")
        check(not greeting_only(sources[ref]["text"]), "greeting alone contains no factual statement")
        check(all(direct_statement(sources[ref]["text"], q) for q in spans),
              "quoted sentence is hypothetical, reported, uncertain or interrogative")
    if action in ("create", "merge", "correct"):
        from .fields import _quotation_context
        for ref, snippets in quotes.items():
            source = sources[ref]["text"]
            for snippet in snippets:
                sentence = _quotation_context(source, snippet)
                clauses = [sentence[a:b].strip() for a,b in _clause_spans(sentence)]
                values = [a["value"] for a in fields["attributes"] if a["evidence"] == ref]
                limits = [part.removeprefix("哪怕") for part in clauses if re.search(r"都不行|也不行|都不能|也不能", part)]
                allergy = re.search(r"对([^，,。；;！？\s]{1,25}严重过敏)", sentence)
                if allergy and limits and ("过敏" in snippet or any(part in snippet for part in limits)):
                    exact = [allergy[1], *limits]
                    check(fields["importance"] == 1 and all(part in fields["body"] and any(part in v for v in values)
                                                             for part in exact),
                          "body/attributes/importance: preserve the complete severe allergy restriction")
                if sources[ref].get("project_key") and len(clauses) == 1:
                    measure = re.search(r"(?:需要|必须用|要求|要有|要放|要加|要|保留)\s*"
                                        r"((?:[0-9]+|[一二两三四五六七八九十百]+)(?:个|枚|件|张|组|套|份)[\w·-]{1,24})$", clauses[0])
                    if measure and measure[1] in snippet:
                        check(measure[1] in fields["body"] and any(measure[1] in v for v in values),
                              "body/attributes: preserve the exact quantified requirement")
                if re.search(r"踩.{0,2}雷|难吃死了", sentence) and "再也不" in sentence:
                    check(fields["kind"] == "event" and "再也不" not in fields["body"],
                          "kind/body: a single bad experience cannot establish a permanent preference")
    from .atomic import CHANGE, CLOCK, DATE, _prior_text
    clock_target=linked_targets[0] if len(linked_targets)==1 else target
    words = "\n".join(q for spans in quotes.values() for q in spans)
    reschedule = (clock_target and clock_target.get("entry_role")=="plan" and fields.get("entry_role")=="plan"
                  and fields.get("event_time") and CHANGE.search(words))
    texts={ref:sources[ref]["text"] for ref in quotes}
    atomic_quotes = quotes
    if action == "create" and not reschedule and (linked_targets or fields.get("entry_role") == "plan"):
        body = fields["body"].strip().rstrip("。！？!?.")
        atomic_quotes = {ref: [body] for ref, spans in quotes.items() if body and any(body in span for span in spans)}
        if not atomic_quotes:
            atomic_quotes=literal_witnesses(body,quotes,sources,lexicon)
        check(atomic_quotes, "timed plan or linked create: body must be literal words inside the current quote")
    if fields.get("event_time") and any(unsettled_statement(q) for group in quotes.values() for q in group):
        raise TemporalProjection("event_time: source leaves schedule undecided")
    _verify_event_time(fields, atomic_quotes, sources, clock_target, time_context=time_context)
    support=[clock_target] if reschedule else linked_targets
    claims=fields
    prior_body=None
    if reschedule:
        for form in (fields["body"], fields.get("canonical_text")):
            if form and form.strip().rstrip("。") not in words:
                try:
                    _verify_canonical_text({**fields,"canonical_text":form},quotes,texts,support,sources=sources,
                                           lexicon=lexicon,reschedule=True)
                except ValueError as exc:
                    if form!=fields["body"] and literal_body(fields["body"],quotes,sources,lexicon):
                        raise TemporalProjection("canonical_text: unverified plan projection") from exc
                    raise
        # Dates and normalized clocks were reconciled above. For the rest of
        # the body, retain the written-token and subject-bound quantity checks.
        if fields["body"].strip().rstrip("。") not in words:
            claims={**fields,"body":CLOCK.sub(" ",DATE.sub(" ",fields["body"]))}
            prior_body=_prior_text(clock_target)
    faithful=literal_body(fields["body"],quotes,sources,lexicon)
    _verify_written_claims(claims, quotes, texts, lexicon, prior_body,faithful=faithful,downgrades=downgrades)
    if claims is not fields:
        fields["attributes"]=claims["attributes"]
    if fields.get("owner_role")=="third_party" and fields.get("canonical_text"):
        from .atomic import CONTRAST
        check(fields.get("owner_name") and fields["owner_name"] in CONTRAST.sub("",fields["canonical_text"]),
              "owner_name: absent from the present canonical_text")
    if fields.get("canonical_text") and not literal_body(fields["canonical_text"],quotes,sources,lexicon):
        try:
            _verify_canonical_text(fields, atomic_quotes, texts, support, sources=sources,lexicon=lexicon)
        except ValueError as exc:
            if faithful:
                raise TemporalProjection("canonical_text: unverified plan projection") from exc
            raise
    zone=datetime.fromisoformat(fields["event_time"]).tzinfo if fields.get("event_time") else None
    dates = _dated_clues(quotes, sources,zone=zone)
    _employment_dates(fields, quotes, sources)
    if (action == "create" and fields["kind"] in {"event","fact"} and fields["event_date"] is None
            and len(dates) == 1):
        # Only date a statement whose own literal body contains the temporal cue.
        # A date in a different clause or in the message timestamp alone cannot qualify.
        body = fields["body"].strip("。！？!?. ")
        if any(word in body for word in _DAYS) and any(
                body in span and direct_statement(sources[ref]["text"], body)
                for ref, spans in quotes.items() for span in spans):
            fields["event_date"] = next(iter(dates))
    event_date = fields.get("event_date")
    if event_date is not None:
        if not (event_date in dates or (target and event_date == target.get("event_date")) or
                (fields.get("event_time") and event_date==fields["event_time"][:10])):
            raise TemporalProjection("event_date lacks a matching date in the cited words or previous target")
    if action == "create":
        from .corrections import previous_field
        check(linked_targets or not any(previous_field(sentence) and any(q in sentence for q in spans)
                      for ref, spans in quotes.items() for left,right in sentence_spans(sources[ref]["text"])
                      for sentence in (sources[ref]["text"][left:right],)),
              "an explicit change to the preceding field needs correct with the old target and revision")
        check(not any(_same_statement(fields, old, quotes) for old in candidates),
              "create duplicates a scoped statement; distinguish mention, reaffirmation or new detail")
        return
    if plan_target_proven:
        return
    if action == "correct" and not lexicon.correction.search(words):
        raise TargetAmbiguity("correct needs a correction in the user's words")
    if not reschedule and target.get("kind") == "event" and target.get("event_date") and dates:
        check(target["event_date"] in dates, "dated evidence refers to a different prior event")
    anchors = _anchors(target, words, dates)
    if action == "correct":
        from .corrections import previous_field
        field = target.get("update_field")
        if field and any(previous_field(q) == field for spans in quotes.values() for q in spans):
            check(sum(old.get("update_field") == field for old in candidates) == 1,
                  "more than one preceding write identifies the changed field")
            anchors.add(("previous_field", field))
    if not anchors:
        raise TargetAmbiguity("no quoted clue identifies the proposed target")
    for other in candidates:
        if other["memory_id"] != target["memory_id"]:
            competing = _anchors(other, words, dates)
            if anchors.issubset(competing) or competing-anchors:
                raise TargetAmbiguity("target clues also identify a different candidate")
