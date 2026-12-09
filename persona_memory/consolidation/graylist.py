"""Clock-injected Beta-Bernoulli evidence for persisted memory cards."""
import math
from datetime import datetime, timedelta
from urllib.parse import quote

from persona_memory.policy.api import high_risk

DAYS = {"low": 7, "medium": 14, "high": 30}
SINGLE_KEYS = {"name", "full_name", "birthday", "birth_date", "current_address", "residence",
               "identifier", "serial_number", "姓名", "名字", "生日", "编号", "现住址", "首选", "偏好"}


def instant(value):
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(dt, datetime) or dt.utcoffset() is None:
        raise ValueError("graylist requires a timezone-aware clock")
    return dt


def state(memory):
    return memory.get("graylist", {}).get("state", "green")


def expired(memory, now):
    gray = memory.get("graylist", {})
    if gray.get("state") != "yellow":
        return False
    try:
        return instant(now) >= instant(gray["ttl_expires_at"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return True


def available(memory, now):
    return state(memory) in ("green", "yellow") and not expired(memory, now)


def consequence(memory, conflict=False):
    risk_keys = {"medical_restriction", "allergy", "contraindication", "medical_limit", "用药禁忌", "医疗限制"}
    if (high_risk(memory) or memory.get("importance", 0) >= .8 or memory.get("agreement_mode") == "standing"
            or any(a.get("key") in risk_keys for a in memory.get("attributes", ()))):
        return "high"
    if conflict or memory.get("entry_role") == "plan" or memory.get("kind") == "preference":
        return "medium"
    return "low" if memory.get("importance", 0) <= .4 else "medium"


def source_key(session, ref):
    return quote(session, safe="") + "::" + quote(ref, safe="")


def known_sources(card, evidence):
    return [event_source(evidence.get(ref) or card.get("source") or {}, ref) for ref in card.get("evidence_refs", ())]


def event_source(event, ref):
    return source_key(event.get("session_id", ""), event.get("user_event_ref") or ref)


def _odds(alpha, beta):
    for n in (alpha, beta):
        if type(n) not in (int, float) or not 1e-100 <= n <= 1e100 or not math.isfinite(n):
            raise ValueError("invalid Beta evidence count")
    return round(math.log(alpha / beta), 4)


def _deadline(at, tier):
    return (instant(at) + timedelta(days=DAYS[tier])).isoformat()


def initial(memory, now, sources=(), *, reason="", conflicts=()):
    tier = consequence(memory, bool(conflicts) or reason == "validator_downgrade:attributes")
    alpha = 1.2 if reason else (9.0 if tier == "high" else 4.0)
    at = instant(now).isoformat()
    return dict(state="yellow" if reason else "green", consequence_tier=tier, alpha=alpha, beta=1.0,
                log_odds=_odds(alpha, 1.0), evidence_sources=list(dict.fromkeys(sources)), reason=reason,
                conflict_targets=sorted(set(conflicts)), created_at=at, updated_at=at,
                ttl_expires_at=_deadline(at, tier))


def update(gray, action, sources, now):
    """Apply each independent event once. Explicit withdrawals remain red until undone."""
    weights = {"confirm": 2.0, "merge": 1.0, "negative": 1.0, "wrong": 3.0, "revoke": 3.0}
    weight = weights[action]
    known = set(gray["evidence_sources"])
    fresh = [k for k in dict.fromkeys(sources) if k not in known]
    forced = action in ("wrong", "revoke")
    if not fresh and not forced:
        return gray
    alpha, beta = gray["alpha"], gray["beta"]
    _odds(alpha, beta)
    current = gray["state"]
    if not fresh and current == "red":
        return gray
    at = instant(now).isoformat()
    new = {**gray, "updated_at": at, "evidence_sources": [*gray["evidence_sources"], *fresh]}
    tier = gray["consequence_tier"]
    if forced:
        beta = max(beta + weight * bool(fresh), alpha * 4)
        current = "red"
        new["reason"] = action
    elif action == "negative":
        beta += weight * len(fresh)
    else:
        alpha += weight * len(fresh)
        new["ttl_expires_at"] = _deadline(at, tier)
        if action == "confirm":
            new["conflict_targets"] = []
    odds = _odds(alpha, beta)
    if odds <= -1.0986:
        current = "red"
    elif current == "green" and odds < .4055:
        current = "yellow"
    elif (current in ("yellow", "expired") and action in ("confirm", "merge")
          and not new["conflict_targets"]):
        current = "green" if (odds >= (2.1972 if tier == "high" else 1.3863)
                              or tier == "high" and action == "confirm") else "yellow"
    if not forced and current != gray["state"]:
        new["reason"] = "independent_" + action
    return {**new, "state": current, "alpha": round(alpha, 4), "beta": round(beta, 4), "log_odds": odds}


def retier(gray, memory):
    tier = consequence(memory, bool(gray["conflict_targets"]) or gray["reason"] == "validator_downgrade:attributes")
    previous = gray["consequence_tier"]
    if tier == previous:
        return gray
    expiry = instant(gray["ttl_expires_at"]) + timedelta(days=DAYS[tier] - DAYS[previous])
    return {**gray, "consequence_tier":tier, "ttl_expires_at":expiry.isoformat()}


def _single(key):
    key = key.casefold()
    return (key in SINGLE_KEYS or key.endswith(("_preference", "_identifier", "偏好"))
            or key.startswith(("preferred_", "favorite_", "favourite_", "首选", "最喜欢")) or key == "preference")


def conflicts(left, right):
    if left.get("owner_role", "user") != right.get("owner_role", "user") or left.get("owner_name") != right.get("owner_name"):
        return False
    for a in left.get("attributes", ()):
        for b in right.get("attributes", ()):
            if (a["subject"], a["key"]) != (b["subject"], b["key"]):
                continue
            if a["value"] == b["value"]:
                if a["polarity"] != b["polarity"]:
                    return True
            elif _single(a["key"]) and a["polarity"] == b["polarity"] == "affirmed":
                return True
    return False


def same_topic(left, right):
    if right["memory_id"] in left.get("graylist", {}).get("conflict_targets", ()):
        return True
    if any((set(left.get(k, ())) & set(right.get(k, ()))) - {"未归类"} for k in ("topics", "tags")):
        return True
    slots = {(v["subject"], v["key"]) for v in left.get("attributes", ())}
    return (any((v["subject"], v["key"]) in slots for v in right.get("attributes", ()))
            or bool(set(x for x in left.get("entities", ()) if isinstance(x, str))
                    & {x for x in right.get("entities", ()) if isinstance(x, str)}))
