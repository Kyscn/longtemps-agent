"""Recognize an undated first-person planning statement in an authorized literal user turn."""
from datetime import datetime,timedelta
import re

from .lexical import terms
from ..consolidation.atomic import CHANGE, CLOCK, DESTINATION
from ..consolidation.grounding import direct_statement, unsettled_statement
from ..consolidation.sources import _ABSOLUTE, _RELATIVE, _time_window


def agenda_witness(spec,memory,full_text):
    if (not memory.get("user_record") or memory.get("owner_role") not in ("user","joint")
            or memory.get("event_date") or not spec.get("working_plan_query")):
        return False
    body=memory["body"]
    if unsettled_statement(body) or not direct_statement(full_text,body):
        return False
    # Public user speech about somebody else's schedule is not the user's plan.
    # An omitted subject is accepted only in a day- or change-led scheduling statement.
    if re.search(r"(?:我(?:的)?(?:朋友|同事|同学|家人|邻居|老板|客户|父亲|母亲|爸爸|妈妈)|他|她|你|别人)(?:们)?(?:的)?[^，。！？]{0,16}(?:要去|约|打算|计划|安排|改期|挪到|改到|周[一二三四五六日天]|星期|礼拜)",body):
        return False
    if not (re.match(r"\s*(?:我(?!的)|咱|我们|咱们)",body) or
            re.match(r"\s*(?:(?:[这本上下]?(?:周|星期|礼拜)[一二三四五六日天]|[今明后]天)(?:临时|又|要)?(?:改|挪|推迟|提前)|改期|改到|挪到|推迟到|提前到)",body)):
        return False
    temporal=CLOCK.search(body) or _RELATIVE.search(body) or _ABSOLUTE.search(body)
    if not (temporal or CHANGE.search(body) or re.search(r"预约|约了|计划|安排",body)):
        return False
    # Remove question scaffolding before testing real lexical overlap.
    focus=re.sub(r"(?:[这本上下]?(?:周|星期|礼拜)[一二三四五六日天末]?|[今明后昨]天|上午|下午|晚上|改成|改到|改期|几点|计划|安排|我的|我要|我去)", " ",spec.get("query_text",""))
    anchor=any(t in body for t in terms(focus))
    window=spec.get("time_window")
    if not window:
        return anchor
    try:
        start,end=(datetime.fromisoformat(window[k]) for k in ("from_inclusive","to_exclusive"))
        spoken=datetime.fromisoformat(memory["source"]["at"]).astimezone(start.tzinfo)
    except (KeyError,TypeError,ValueError):
        return False
    destination=DESTINATION.split(body)[-1]
    dates=_time_window(destination,spoken) or _time_window(body,spoken)
    if dates:
        begin,until=(datetime.fromisoformat(dates[k]) for k in ("from_inclusive","to_exclusive"))
        if begin>=end or until<=start:
            return False
    return anchor or bool(temporal and start-timedelta(days=7)<=spoken<end)

