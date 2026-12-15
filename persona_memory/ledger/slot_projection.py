"""Resolve valid-time intervals using private candidates. Mask rows never become public events."""
from collections import defaultdict
from dataclasses import dataclass
import re
from .lexicon import refinement
from .registry import FREQUENCY, REGISTRY


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    mode: str
    ids: tuple


_MEASURE = r"(?:[一二三四五六七八九十两\d]+\s*(?:次|回|遍|小时|分钟)|[一二三四五六日天])"
_FREQUENCY_UNIT = re.compile(
    r"每(?:星期|[天周年月晚])|隔周|频率|作息|\b(?:daily|weekly|every (?:day|week|month)|frequency)\b",
    re.I)


def frequency_activity(quote):
    """Use the activity beside a frequency expression, never an extractor key."""
    match = _FREQUENCY_UNIT.search(quote)
    if not match:
        return ""
    before = re.split(r"[，,。；;！？!?]", quote[:match.start()])[-1]
    after = re.split(r"[，,。；;！？!?]", quote[match.end():])[0]
    after = re.sub(r"^(?:的|是|都|会|要|我|每|[一二三四五六日天](?!次|回|遍)|\s)+", "", after)
    after = re.sub(_MEASURE + r"$|(?:once|twice|\d+ times?)$", "", after, flags=re.I)
    before = re.sub(r"^(?:我|以前|最近|现在|原来|平时|通常|一般|改成|改为|改到|\s)+|的$", "", before)
    for fragment in (after, before):
        fragment = fragment.strip(" 的是为：:，,。；;")
        if fragment and not re.fullmatch(_MEASURE + r"|once|twice|不定|规律", fragment, re.I):
            return fragment.casefold()
    return ""


def legacy_frequency(event):
    return event["slot_key"] == "routine.frequency" and not FREQUENCY.search(event["quote"])


def key_for(e):
    key=(e["subject"],e["slot_key"],e["slot_owner"],e["scope_key"])
    if e["scope_key"]=="scoped_unparsed":key+=(e["event_id"],)
    if REGISTRY[2][e["slot_key"]].cardinality_mode=="multi_set":key+=(e["value_key"],)
    if e["slot_key"] == "routine.frequency":
        key += (frequency_activity(e["quote"]),)
    return key


def record_order(e):
    return e["recorded_from"],e["char_start"],int(e["event_id"].rsplit(".",1)[1])


def resolve(covering):
    mode="empty"; members=[]
    for row,visibility in covering:
        if visibility=="mask":
            mode="mask";members=[];continue
        if row["polarity"]=="negate":
            mode="negative";members=[row];continue
        previous=members[-1] if members else None
        if (row["update_intent"] in ("update","correct","revoke") or mode in ("empty","negative")
                or (previous and mode=="single" and refinement(previous["value_key"],row["value_key"]))):
            mode="single";members=[row]
        elif mode!="mask":
            by_value={m["value_key"]:m for m in members}
            by_value[row["value_key"]]=row
            members=sorted(by_value.values(),key=record_order)
            mode="single" if len(members)==1 else "conflict"
    return mode,tuple(e["event_id"] for e in members)


def overlay(candidates):
    groups=defaultdict(list)
    for e,visibility in candidates:groups[key_for(e)].append((e,visibility))
    result={}
    for key,rows in groups.items():
        ordered=sorted(rows,key=lambda r:record_order(r[0]))
        bounds=sorted({e[k] for e,_ in rows for k in ("valid_from","valid_to")})
        pieces=[]
        for a,b in zip(bounds,bounds[1:]):
            mode,ids=resolve((e,status) for e,status in ordered if e["valid_from"]<=a<e["valid_to"])
            if mode=="empty":continue
            if pieces and (pieces[-1].mode,pieces[-1].ids,pieces[-1].end)==(mode,ids,a):
                a=pieces.pop().start
            pieces.append(Segment(a,b,mode,ids))
        result[key]=pieces
    return result
