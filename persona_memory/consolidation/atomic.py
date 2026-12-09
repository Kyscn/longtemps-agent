"""Ground local clock readings and self-contained text in a specific writable clause."""
import re
from collections import Counter
from datetime import datetime, timedelta
from .fields import _quotation_context
from .jobs import check
from .lexicon import DEFAULT
from .projection import TemporalProjection

NUM=r"(?:[0-9]{1,2}|[零〇一二两三四五六七八九十]{1,3})"
CLOCK=re.compile(rf"(?P<part>凌晨|清晨|早晨|早上|上午|中午|下午|傍晚|晚上|深夜|[今明昨][晨早晚夜])?\s*(?<![0-9])(?P<h>{NUM})(?:[ \t]*[点时](?:[ \t]*(?P<quarter>半|一刻|三刻)|[ \t]*(?P<m>{NUM})(?:[ \t]*分)?)?|[ \t]*[:：][ \t]*(?P<digits>[0-9]{{2}})(?![0-9]))")
DAY_WORD=re.compile(r"今天|今日|明天|明日|后天|昨天|前天|大后天|今[早晨晚夜]|明[早晨晚夜]|昨[早晚]|下周|下个|下月|下旬|以后|过几天|周末|星期|礼拜|周[一二三四五六日天]|[年月日号]")
DATE=re.compile(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)")
CONTRAST=re.compile(r"[（(](?:原定|原本|原先|此前|原计划)[^()（）]*[）)]")

def numeral(s):
    if not s:return 0
    if s.isascii():return int(s)
    digits=str.maketrans("零〇一二两三四五六七八九","001223456789")
    s=s.translate(digits)
    if "十" in s:
        a,b=s.split("十",1)
        return 10*int(a or 1)+int(b or 0)
    return int(s)

def clocks(text,prior=None):
    result=set()
    from .sources import _RELATIVE
    text=_RELATIVE.sub(" ",text)
    for m in CLOCK.finditer(text):
        try:h=numeral(m["h"]);minute={"半":30,"一刻":15,"三刻":45}.get(m["quarter"],numeral(m["m"] or m["digits"]))
        except ValueError:continue
        part = m["part"]
        if minute > 59 or h > 23:
            continue
        if part and part[0] in "今明昨":
            part = "晚上" if part[-1] in "晚夜" else "早上"
        if part in ("下午", "傍晚", "晚上", "深夜"):
            if h == 0 and part in ("下午", "傍晚"):
                continue
            if 0 < h < 12:
                h += 12
            elif h == 12 and part in ("晚上", "深夜") and m["digits"] is None:
                h = 0
        elif part == "中午":
            if 1 <= h <= 5:
                h += 12
            elif not 11 <= h <= 14:
                continue
        elif part:
            if h > 12:
                continue
            if part == "凌晨" and h == 12:
                h = 0
        elif m["digits"] is None and prior and 0 < h < 12 and prior.hour >= 12:
            h += 12
        result.add((h,minute))
    return result

_TIME_FRAME = (r"大后天|今天|今日|明天|明日|后天|昨天|前天|[今明昨][早晚晨夜]|"
               r"凌晨|清晨|早晨|早上|上午|中午|下午|傍晚|晚上|深夜|"
               r"(?:下|本|上)?(?:周|星期|礼拜)[一二三四五六日天末]")
DESTINATION = re.compile(r"挪[到至]|推迟到|延后到|提前到|换[到成]|改[成为到在]|调整[为到]|更改[为到]")
CHANGE = re.compile(r"算了|鸽了|挪到|挪至|搬到|搬去|改[成为到期口在]|换[到成]|推迟|延后|提前|取消|不去了|不打算|不用去|"
                    rf"已经|完成|其实|不是|再去|晚点|早点|改(?=\s*(?:{_TIME_FRAME}|{DATE.pattern}|{NUM}\s*[:：点时月日号]))")
_TIME_PREFIX = re.compile(rf"(?:{_TIME_FRAME}|{DATE.pattern})\s*")


def time_fragment(text):
    """Recognize a complete day/clock fragment without classifying the speaker or action."""
    if not isinstance(text, str) or not (CLOCK.search(text) or _TIME_PREFIX.search(text) or DATE.search(text)):
        return False
    rest = _TIME_PREFIX.sub("", CLOCK.sub("", DATE.sub("", text)))
    return not rest.strip(" ，,。.!！")


def preceding_frame(ref, sources, zone=None):
    """Use only consecutive time-only turns from this registered session and project."""
    ids = list(sources)
    if ref not in ids:
        return None
    current = sources[ref]
    if not current.get("session_id"):
        return None
    at = datetime.fromisoformat(current["at"].replace("Z", "+00:00"))
    if zone and at.utcoffset()==timedelta(0):
        at=at.astimezone(zone)
    later, later_turn = at, current.get("turn")
    prior = []
    for key in reversed(ids[:ids.index(ref)]):
        row = sources[key]
        text = row["text"].strip()
        if (not time_fragment(text)
                or row.get("project_key") != current.get("project_key")
                or row.get("session_id") != current.get("session_id")):
            break
        stamp = datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
        turn = row.get("turn")
        if (stamp > later or at - stamp > timedelta(minutes=10)
                or (isinstance(later_turn, int) and isinstance(turn, int) and turn + 1 != later_turn)):
            break
        later, later_turn = stamp, turn
        prior.append((key, text))
    if not prior:
        return None
    from .grounding import _dated_clues
    day, hour, minute = at.date(), 0, 0
    for key, text in reversed(prior):
        dates = _dated_clues({key: [text]}, sources, zone=zone)
        if len(dates) == 1:
            day = datetime.fromisoformat(next(iter(dates))).date()
        points = clocks(text)
        if len(points) == 1:
            hour, minute = next(iter(points))
    return datetime.combine(day, at.time()).replace(hour=hour, minute=minute, second=0, microsecond=0, tzinfo=at.tzinfo)


def plan_clues(text):
    """Return action terms after removing the clock, day and grammatical framing."""
    from persona_memory.retrieval.lexical import terms
    text = CLOCK.sub(" ", DATE.sub(" ", CHANGE.sub(" ", text)))
    text = _TIME_PREFIX.sub(" ", text)
    text = re.sub(r"打算|本来|原定|计划|我们|决定|准备|[我去的将在于要吧了]", " ", text)
    return set(terms(text))


def independent_plan_witness(memory, ref, witness):
    """Recheck just this public plan when a retired sibling restricts its complete source turn."""
    from .grounding import _clause_spans, direct_statement
    if (memory.get("entry_role") != "plan" or memory.get("plan_state") != "active"
            or memory.get("owner_role") in ("third_party", "uncertain")
            or memory.get("evidence_refs") != [ref] or not memory.get("event_time")
            or any(a.get("action") == "correct" for a in memory.get("action_history", ()))):
        return False
    body, text = memory.get("body", "").strip(), witness["text"]
    parts = [text[start:end].strip() for start, end in _clause_spans(text)]
    if (len(parts) < 2 or parts.count(body) != 1
            or not direct_statement(text, body)
            or any(str(attr.get("value", "")) not in body for attr in memory.get("attributes", ()))):
        return False
    quotes = {ref: [body]}
    try:
        if not isinstance(witness["at"], str) or not isinstance(memory["event_time"], str):
            return False
        at = datetime.fromisoformat(witness["at"].replace("Z", "+00:00"))
        event_dt = datetime.fromisoformat(memory["event_time"].replace("Z", "+00:00"))
        if at.utcoffset() is None or event_dt.utcoffset() is None:
            return False
        if at.utcoffset() == timedelta(0):
            # Desktop evidence is an instant. Recheck relative days in the plan's recorded zone.
            witness = {**witness, "at": at.astimezone(event_dt.tzinfo).isoformat()}
        _verify_event_time(memory, quotes, {ref: witness}, None)
        _verify_canonical_text(memory, quotes, {ref: text}, [], sources={ref: witness})
    except (ValueError, TypeError, KeyError, OverflowError):
        return False
    return True


def plan_mentions(text, target):
    words = " ".join([target.get("canonical_text") or target.get("body", ""), *target.get("tags", [])])
    return bool(plan_clues(text) & plan_clues(words))


def options(ref,span,sources,target=None,*,frame=None,zone=None):
    from .grounding import _dated_clues
    src=sources[ref]
    at=datetime.fromisoformat(src["at"].replace("Z", "+00:00"))
    sentence=_quotation_context(src["text"],span)
    prior=datetime.fromisoformat(target["event_time"]) if target and target.get("event_time") else frame
    target_day = datetime.fromisoformat(target["event_date"]).date() if target and target.get("event_date") else None
    if target and prior and prior.utcoffset() is not None:
        zone=prior.tzinfo
        target_day=prior.date()
    if at.utcoffset()==timedelta(0) and zone:
        at=at.astimezone(zone)
    def cited_days(words):
        return _dated_clues({ref:[words]},sources,zone=at.tzinfo,target_day=target_day)
    # In a reschedule, the old date before the destination verb cannot inherit the new clock.
    changing=CHANGE.search(span)
    if target:
        tail=DESTINATION.split(span)[-1]
        if tail!=span and (cited_days(tail) or clocks(tail)):
            span=tail
    # An adjacent time-only clause scopes the next explicit action across a spoken pause.
    preceding=re.split(r"[，,]",sentence.split(span,1)[0].rstrip("，, "))[-1]
    clock_span=span
    if not CLOCK.search(span) and CLOCK.search(preceding):
        residue=CLOCK.sub("",preceding)
        if not re.sub(r"今天|明天|后天|昨天|今日|明日|届时|就|在|的|大约|大概|\s","",residue):
            clock_span=preceding+"，"+span
    dates=cited_days(span)
    if not dates:
        # Later clauses of one schedule may inherit its explicit day, never an unrelated later clause.
        prefix=sentence.split(span,1)[0]
        dates=cited_days(prefix) if prefix else set()
        if not dates and not DAY_WORD.search(prefix+span):
            dates={prior.date().isoformat() if prior else (target or {}).get("event_date") or at.date().isoformat()}
    readings = clocks(clock_span, prior)
    # A date-only postponement can retain a registered target's clock when its spoken daypart agrees.
    if not readings and target and prior and dates and changing:
        days = cited_days(span)
        if len(days) == 1:
            evening = re.search(r"晚上|[今明昨]晚|傍晚|下午", span)
            morning = re.search(r"上午|早上|[今明昨]早|凌晨", span)
            if (not evening or prior.hour >= 12) and (not morning or prior.hour < 12):
                dates, readings = days, {(prior.hour, prior.minute)}
    return {datetime.fromisoformat(f"{day}T{h:02}:{m:02}").replace(tzinfo=at.tzinfo).isoformat(timespec="minutes")
            for day in dates for h,m in readings}

def _verify_event_time(fields,quotes,sources,target,*,time_context=None):
    val=fields.get("event_time")
    if not val:return
    dt=datetime.fromisoformat(val)
    allowed = set()
    for ref, spans in quotes.items():
        frame = preceding_frame(ref, sources, dt.tzinfo)
        readings = {t for span in spans for t in options(ref, span, sources, target, frame=frame, zone=dt.tzinfo)}
        if time_context and not target:
            # Overlap may disprove a default clock, but cannot supply evidence for a date.
            known = preceding_frame(ref, time_context, dt.tzinfo)
            if known is not None and known != frame:
                contextual = {t for span in spans for t in options(ref, span, sources, frame=known, zone=dt.tzinfo)}
                readings.intersection_update(contextual)
        allowed.update(readings)
    if dt.isoformat(timespec="minutes") not in allowed:
        raise TemporalProjection("event_time: local date, zone or clock not supported by cited words")
    if fields.get("event_date") not in (None,dt.date().isoformat()):
        raise TemporalProjection("event_time: event_date differs from local day")

def _prior_text(row):
    return " ".join(str(x) for x in [row.get("canonical_text") or "",row.get("body") or "",*row.get("entities",[]),
           *(v for a in row.get("attributes",[]) for v in (a["subject"],a["value"]))])

# Only function words and conventional, non-entity framing may be supplied by a paraphrase.
GRAMMAR=re.compile(r"用户|本人|原计划|原定|原本|原先|当前|打算|计划|安排|决定|调整为|更改为|改为|将于|时间为|准备|届时|目前|[我将在于要去的了把，。！？：、；（）()\s]+")
def _witnessed_word(word, support):
    """Keep identifiers literal. Reordered Chinese constituents need a witnessed lexical root."""
    if any(word in clause for clause in support):
        return True
    if not re.fullmatch(r"[\u3400-\u9fff]+", word):
        return False
    # Only attested, conventional verb stems can stand alone during reordering.
    verbs = {full: stem for full, stem in (("办理", "办"), ("提交", "交")) if full in word}
    stemmed = word
    for full, stem in verbs.items():
        stemmed = stemmed.replace(full, stem)
    for clause in support:
        if not Counter(stemmed) <= Counter(clause):
            continue
        reached = {0}
        for end in range(1, len(stemmed)+1):
            for start in tuple(reached):
                piece = stemmed[start:end]
                if (len(piece) >= 2 or piece in verbs.values()) and piece in clause:
                    reached.add(end)
                    break
        if len(stemmed) in reached:
            return True
    return False


def _verify_canonical_text(fields,quotes,source_texts,linked_targets,*,sources,lexicon=DEFAULT,reschedule=False):
    from .grounding import _numbers,_negative
    value=fields.get("canonical_text")
    if not value:
        return
    from .grounding import _clause_spans
    literal = [q for snippets in quotes.values() for q in snippets]
    clauses = []
    for ref, snippets in quotes.items():
        source = source_texts[ref]
        hits = [m.span() for q in snippets for m in re.finditer(re.escape(q), source)]
        clauses.extend(source[a:b] for a, b in _clause_spans(source)
                       if any(a < end and start < b for start, end in hits))
    if reschedule:
        clauses=[q[a:b] for q in literal for a,b in _clause_spans(q)]
    old=[_prior_text(r) for r in linked_targets]
    target=linked_targets[0] if len(linked_targets)==1 else None
    zone = datetime.fromisoformat(fields["event_time"]).tzinfo if fields.get("event_time") else None
    frames = {ref:preceding_frame(ref,sources,zone) for ref in quotes}
    times={v for ref,spans in quotes.items() for q in spans for v in options(ref,q,sources,target,frame=frames[ref])}
    if fields.get("event_time"):
        times={datetime.fromisoformat(fields["event_time"]).isoformat(timespec="minutes")}
    allowed_clocks={tuple(map(int,v[11:16].split(":"))) for v in times}
    allowed_days={v[:10] for v in times}
    from .grounding import _dated_clues
    allowed_days.update(_dated_clues(quotes,sources,zone=zone))
    allowed_days.update(frame.date().isoformat() for frame in frames.values() if frame is not None)
    def verify(part,history):
        support=clauses+old
        clock_set=set(allowed_clocks);days=set(allowed_days)
        if history:
            for r in linked_targets:
                if r.get("event_time"):
                    t=datetime.fromisoformat(r["event_time"]);clock_set.add((t.hour,t.minute));days.add(t.date().isoformat())
        if reschedule and not history:
            from .sources import _RELATIVE
            current=datetime.fromisoformat(fields["event_time"]).date()
            days={current.isoformat()}
            for match in _RELATIVE.finditer(part):
                day=match["qualified"] or match["bare"]
                if day:
                    check("一二三四五六日".index(day.replace("天","日"))==current.weekday(),
                          "plan body: weekday differs from new event date")
            part=_RELATIVE.sub(" ",part)
        check(all(m[0] in days for m in DATE.finditer(part)),"canonical_text: unsupported date")
        part=DATE.sub(" ",part)
        for match in CLOCK.finditer(part):
            check(bool(clocks(match[0]) & clock_set),"canonical_text: unsupported clock")
        part=CLOCK.sub(" ",part)
        numbers={m[0] for t in literal+old for m in _numbers(t)}
        for token in _numbers(part):
            check(token[0] in numbers,"canonical_text: unsupported number or identifier")
        witnesses=" ".join(support)
        reduced = [GRAMMAR.sub("", clause) for clause in support]
        lexical_part = part
        if (target and fields.get("plan_state") == "cancelled"
                and any(re.search(r"鸽了|取消", q) for q in literal)):
            # A linked cancellation can name the explicitly spoken change of state.
            lexical_part = re.sub(r"^取消", "", lexical_part.strip())
        for chunk in GRAMMAR.split(lexical_part):
            for word in re.findall(r"[\w·-]+",chunk):
                check(_witnessed_word(word, [*support, *reduced]),
                      "canonical_text: unsupported subject, entity or action")
        if not history:
            expected=clauses if not target or CHANGE.search(" ".join(literal)) else clauses+old
            def evidence_terms(text):
                from persona_memory.retrieval.lexical import terms
                clean = lexicon.negation.sub("", lexicon.normal(CLOCK.sub("", DATE.sub("", text))))
                return {token for atom in GRAMMAR.split(clean) for token in terms(atom)}
            polarity = {_negative(t,lexicon) for t in expected}
            if len(polarity)>1:
                anchors = evidence_terms(part)
                votes = [(len(anchors & evidence_terms(t)), _negative(t,lexicon)) for t in expected]
                best = max(score for score, _ in votes)
                polarity = {sign for score, sign in votes if score == best}
            check(polarity == {_negative(part,lexicon)}, "canonical_text: unsupported polarity")
            if "我" in part and "我" not in witnesses:
                check(not any(p in witnesses for p in ("你", "他", "她")), "canonical_text: unsupported subject")
            for pronoun in ("你","他","她","我们","他们","你们","她们"):
                if pronoun in part:check(any(pronoun in t for t in support),"canonical_text: unsupported subject")
    for m in CONTRAST.finditer(value):
        check(linked_targets,"canonical_text: comparison requires a linked target")
        verify(m[0],True)
    main = CONTRAST.sub("",value).strip()
    check(main, "canonical_text: missing present statement")
    if fields.get("owner_role") == "third_party":
        check(fields.get("entry_role") != "plan", "owner_role: third_party cannot be a plan")
        check(fields.get("owner_name") and fields["owner_name"] in main,
              "owner_name: absent from the present canonical_text")
    verify(main,False)
