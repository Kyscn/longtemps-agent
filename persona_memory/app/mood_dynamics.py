"""Rules for one role's short-lived feelings. All times use the event clock."""
import math
import re
from datetime import timedelta

from .common import digest, instant


PERSONA_PERCENT = 70
PACE_MINUTES = {"较快": 60, "常规": 120, "较慢": 240}
THRESHOLD = 0.45
DEFAULT_POLICY = "随事调节"
POLICIES = {
    "随事调节": "一次互动采用常规速度。同类感受在另一轮再次出现时，可以保留得久一些。",
    "及时回稳": "单次感受倾向较快平复。连续发生的同类互动采用常规速度。",
    "保留余韵": "有明确依据的感受倾向保留得久一些。同一件事得到化解时及时更新。",
}
_OPPOSITES = (
    ({"安心"}, {"不安", "紧张", "担心", "害怕", "恐惧"}),
    ({"释然"}, {"委屈", "内疚", "生气", "愤怒"}),
    ({"开心", "高兴", "欣喜"}, {"难过", "低落", "伤心", "失落", "悲伤", "沮丧", "生气"}),
)


def oppose(first, second):
    return any((first in left and second in right) or (first in right and second in left)
               for left, right in _OPPOSITES)


def event_of(item):
    # Legacy feelings were stored with the original source ref alone.
    return item.get("event_ref") or item["ref"]


def decay_weights(feeling, profile, head, policy, repeated):
    """A non-default persona judgement must cite the published role, never a chat message."""
    pace = feeling.get("persona_pace")
    quote = feeling.get("persona_quote")
    quote = quote.strip() if isinstance(quote,str) else ""
    backed = (isinstance(pace, str) and pace in PACE_MINUTES and 2 <= len(quote) <= 160
              and quote in profile and not re.fullmatch(r"(?:我叫|名叫|我的名字是|姓名[：:]?)\s*[\w·]{1,12}[。.]?",quote))
    persona = pace if backed else "常规"
    if policy not in POLICIES:
        policy = DEFAULT_POLICY
    if policy == "及时回稳":
        governor = "常规" if repeated else "较快"
    elif policy == "保留余韵" or repeated:
        governor = "较慢"
    else:
        governor = "常规"
    weights = {"persona": persona, "persona_backed": backed, "will": governor, "policy": policy,
            "repeated": repeated, "half_life_minutes": round(
                (PERSONA_PERCENT * PACE_MINUTES[persona] + (100 - PERSONA_PERCENT) * PACE_MINUTES[governor]) / 100)}
    if backed and head.get("initial_ref"):
        start = head.get("initial_text","").find(quote)
        if start >= 0:
            weights["profile_span"] = {"ref":head["initial_ref"],"start":start,"size":len(quote),"hash":digest(quote)}
    return weights


def _minutes(item):
    return item.get("decay", {}).get("half_life_minutes", PACE_MINUTES["常规"])


def strength_at(item, at):
    now = instant(at)
    minutes = max(0, (now - instant(item["at"])).total_seconds() / 60)
    eased = sum(instant(t) <= now for t in item.get("eased_at", ()))
    return item["strength"] * 2 ** (-minutes / _minutes(item) - eased)


def fades_at(item, at):
    # With initial levels 1–3, neutral timing reproduces the old two-hour half-life.
    anchor = instant(item["at"])
    eased = sum(instant(t) <= instant(at) for t in item.get("eased_at", ()))
    span = max(0, math.log2(max(item["strength"], THRESHOLD) / THRESHOLD) - eased)
    return anchor + timedelta(minutes=_minutes(item) * span)


def live(items, at):
    now = instant(at)
    active = (item for item in items if instant(item["at"]) <= now < fades_at(item,now))
    ordered = sorted(active, key=lambda item:instant(item["at"]), reverse=True)
    return sorted(combine(ordered, []), key=lambda item:strength_at(item, now), reverse=True)


def degree(item, at):
    return ("轻微", "明显", "强烈")[min(3, max(1, math.ceil(strength_at(item, at)))) - 1]


def next_change(items, at):
    """The file needs rewriting only when a displayed level changes or a feeling expires."""
    now = instant(at)
    times = []
    for item in items:
        strength = strength_at(item, now)
        times.append(fades_at(item, now))
        lower = math.ceil(strength) - 1
        if lower >= 1:
            times.append(now + timedelta(minutes=_minutes(item) * math.log2(strength/lower)))
    return min((t for t in times if t > now),default=None)


def timing(item, at, head):
    weights = item.get("decay", {})
    result = {key:weights[key] for key in ("persona","persona_backed","will","policy","repeated") if key in weights}
    result.update(persona_percent=PERSONA_PERCENT,legacy="decay" not in item,half_life_minutes=_minutes(item),
                  remaining_strength=round(strength_at(item, at), 3),fades_at=fades_at(item, at).isoformat())
    span = weights.get("profile_span")
    if (span and span["ref"] == head.get("initial_ref") and span["ref"] not in head.get("revoked_refs",())
            and not head.get("suppressed_initial_clauses",{}).get(span["ref"])):
        passage = head.get("initial_text","")[span["start"]:span["start"]+span["size"]]
        if digest(passage) == span["hash"]:
            result["persona_quote"] = passage
    return result


def combine(incoming, previous):
    """Keep two distinct labels, with incoming feelings first and opposites scoped to their event."""
    kept = []
    for item in [*incoming, *previous]:
        if any(old["label"] == item["label"] or
               ((event_of(old) == event_of(item) or old["ref"] == item["ref"]) and
                oppose(old["label"], item["label"])) for old in kept):
            continue
        kept.append(item)
        if len(kept) == 2:
            break
    return kept


def ease(items, reviewed, at):
    result = []
    for item in items:
        if (item["ref"], item["label"]) not in reviewed:
            result.append(item)
            continue
        remaining = strength_at(item, at) * 0.5
        if remaining > THRESHOLD:
            result.append({**item, "eased_at": [*item.get("eased_at", ()), instant(at).isoformat()]})
    return result
