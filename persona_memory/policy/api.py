"""Pure, clock-injected calculations. No database or model calls."""

import math
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal


def high_risk(memory):
    return bool(memory.get("high_risk") or float(memory.get("importance") or 0) >= .9
                or re.search(r"过敏|禁忌", str(memory.get("body", ""))))


HALF_LIVES = {"event": 45, "preference": 240, "fact": 365, "agreement": 365}
TOKENIZER = "han-word-v1"
SUMMARY = "body-v1"
_TOKEN = re.compile(r"[A-Za-z]+|[0-9]+|[^\s]")
_TICK = timedelta(microseconds=1)


def _instant(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if not isinstance(result, datetime) or result.utcoffset() is None:
        raise ValueError(f"an RFC 3339 instant with timezone is required: {value!r}")
    return result.astimezone(timezone.utc)


def _valid_bound(value, local_zone, *, end=False):
    if not value:
        return None
    if isinstance(value, str) and len(value) == 10:
        day = date.fromisoformat(value) + timedelta(days=int(end))
        return datetime.combine(day, time.min, local_zone).astimezone(timezone.utc)
    return _instant(value)


def _num(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return Decimal(str(value))


def _integer(value, name, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def _iso(value):
    return value.isoformat() if value is not None else None


def classify(raw):
    """Return display and bins from the original, unrounded score."""
    if not math.isfinite(raw) or not 0 <= raw <= 100:
        raise ValueError("score is outside [0, 100]")
    whole = math.floor(raw)
    return {"raw": raw, "display": whole + int(raw - whole >= 0.5),
            "tier": "P0" if raw >= 90 else "P1" if raw >= 60 else "P2",
            "archive_candidate": raw < 30}


def _base(memory, policy):
    importance = _num(memory["importance"], "importance")
    if importance not in {Decimal(i) / 5 for i in range(1, 6)}:
        raise ValueError("importance must be one of 0.2, 0.4, 0.6, 0.8, 1")
    strengths = policy.get("directions", {})
    products = [Decimal(0), Decimal(0)]
    for direction, match in memory.get("trait_matches", {}).items():
        strength = strengths.get(direction, 0)
        if isinstance(strength, dict):
            strength = strength.get("strength", strength.get("r"))
        strength = _num(strength, "direction strength")
        match = _num(match, "trait match")
        if not 0 <= strength <= 1 or match not in (0, Decimal("0.5"), 1):
            raise ValueError("invalid direction strength or trait match")
        products.append(strength * match)
    strongest, second = sorted(products, reverse=True)[:2]
    affinity = strongest + Decimal("0.25") * (1 - strongest) * second
    base = 65 * importance + 35 * affinity
    variant = policy.get("variant", "pure_decay")
    if variant not in {"pure_decay", "capped_floor"}:
        raise ValueError(f"unknown scoring variant: {variant}")
    floor = min(Decimal("0.4") * affinity * base, Decimal("29.5")) if variant == "capped_floor" else 0
    return float(affinity), float(base), float(floor)


def _half_life(memory, policy):
    lives = {**HALF_LIVES, **policy.get("half_lives", {})}
    kind = memory["kind"]
    if kind not in HALF_LIVES:
        raise ValueError(f"unknown memory kind: {kind}")
    half_life = float(_num(lives[kind], "half-life"))
    if (memory.get("kind_status", "resolved") != "resolved"
            and set(memory.get("kind_candidates", [])) == {"event", "fact"}):
        half_life = math.sqrt(float(_num(lives["fact"], "fact half-life"))
                              * float(_num(lives["event"], "event half-life")))
    if half_life <= 0:
        raise ValueError("half-life must be positive")
    confirmations = _integer(memory.get("confirmations_after_creation", 0), "confirmations", 0)
    return half_life * (1 + 0.5 * min(confirmations, 4))


def _decayed(anchor, at, base, floor, half_life):
    days = max(0.0, (at - anchor).total_seconds() / 86400)
    return floor + (base - floor) * 2 ** (-days / half_life)


def _crossing(anchor, base, floor, half_life, threshold, now):
    """First representable microsecond strictly below an inclusive boundary."""
    if not floor < threshold <= base:
        return None
    us = half_life * 86_400_000_000 * math.log2((base - floor) / (threshold - floor))
    due = max(now + _TICK, anchor + timedelta(microseconds=math.floor(us) + 1))
    # The logarithm and the published binary64 score can differ by a few ticks near a tie.
    while _decayed(anchor, due, base, floor, half_life) >= threshold:
        due += _TICK
    while due - _TICK > now and _decayed(anchor, due - _TICK, base, floor, half_life) < threshold:
        due -= _TICK
    return due


def score(memory, policy, at):
    """Compute one current Score. Inactive rows have no tier or archive eligibility."""
    local_date = datetime.fromisoformat(at.replace("Z", "+00:00")) if isinstance(at, str) else at
    now = _instant(local_date)
    first_at = memory.get("first_user_evidence_at")
    if isinstance(first_at, str):
        first_at = datetime.fromisoformat(first_at.replace("Z", "+00:00"))
    zone = first_at.tzinfo if first_at else local_date.tzinfo
    since = _valid_bound(memory.get("valid_from"), zone)
    until = _valid_bound(memory.get("valid_to"), zone, end=True)
    if first_at:
        since = max(since, _instant(first_at)) if since else _instant(first_at)
    inactive = (memory.get("status", "current") != "current" or (until and now >= until)
                or (since and now < since))
    if inactive:
        return {"current": False, "affinity": None, "base": None, "effective_half_life": None,
                "raw": 0.0, "display": 0, "tier": None, "archive_candidate": False,
                "next_check_at": _iso(since if since and now < since and memory.get("status", "current") == "current" else None),
                "below_30_at": None}
    affinity, base, floor = _base(memory, policy)
    half_life = _half_life(memory, policy)
    anchor = _instant(memory.get("last_reconfirmed_at") or memory["first_user_evidence_at"])
    days = max(0.0, (now - anchor).total_seconds() / 86400)
    pinned = memory.get("pinned", False)
    standing = memory["kind"] == "agreement" and memory.get("agreement_mode") == "standing"
    below_30 = None
    checks = [until] if until else []
    if pinned or standing:
        raw = 100.0 if pinned else base
    else:
        raw = _decayed(anchor, now, base, floor, half_life)
        for threshold in (30, 60, 90):
            if raw >= threshold:
                crossing = _crossing(anchor, base, floor, half_life, threshold, now)
                if crossing is not None:
                    checks.append(crossing)
                    if threshold == 30:
                        below_30 = crossing
    return {**classify(raw), "current": True, "affinity": affinity, "base": base,
            "floor": floor, "effective_half_life": half_life, "age_days": days,
            "next_check_at": _iso(min(checks, default=None)), "below_30_at": _iso(below_30),
            "valid_until": _iso(until)}


def _policy_windows(policy):
    recent = float(_num(policy.get("recent_protection_days", 30), "recent protection"))
    restore = float(_num(policy.get("restore_protection_days", 7), "restore protection"))
    if recent < 0 or restore < 0:
        raise ValueError("protection days must be nonnegative")
    return recent, restore


def _protection_end(memory, anchor, windows):
    ends = []
    recent, restore = windows
    if recent:
        ends.append(anchor + timedelta(days=recent) + _TICK)
    if restore and memory.get("last_manual_restore_at"):
        ends.append(_instant(memory["last_manual_restore_at"]) + timedelta(days=restore) + _TICK)
    return max(ends, default=anchor)


def _capacity(policy):
    mode = policy.get("capacity_mode", "count")
    if mode not in {"count", "tokens"}:
        raise ValueError("capacity_mode must be count or tokens")
    if mode == "tokens":
        tokenizer = policy.get("tokenizer_version", TOKENIZER)
        if tokenizer != TOKENIZER:
            raise ValueError(f"unsupported tokenizer: {tokenizer}")
        high = policy["token_high_water"]
        low = policy["token_low_water"]
    else:
        high = policy.get("high_water", 1000)
        low = policy.get("low_water", 900)
    high = _integer(high, "high water", 1)
    low = _integer(low, "low water", 0)
    if low >= high:
        raise ValueError("low water must be strictly below high water")
    return mode, high, low


def summary_token_count(text, tokenizer_version=TOKENIZER):
    """Count a fixed summary using the same offline tokenizer as the capacity planner."""
    if tokenizer_version != TOKENIZER:
        raise ValueError(f"unsupported tokenizer: {tokenizer_version}")
    return len(_TOKEN.findall(unicodedata.normalize("NFC", text)))


def _units(memory, mode, policy):
    if mode == "count":
        return 1
    version = policy.get("summary_version", SUMMARY)
    if version == SUMMARY:
        source = memory["body"]
    elif memory.get("summary_version") == version:
        source = memory["summary"]
    else:
        raise ValueError(f"missing summary with fixed version {version}")
    return summary_token_count(source, policy.get("tokenizer_version", TOKENIZER))


def _active(active_rows):
    latest = {}
    roles = set()
    for row in active_rows:
        memory = row.get("memory", row)
        if memory is not row:
            memory = {**memory, **{flag: row[flag] for flag in _BUSY_FLAGS if flag in row}}
        roles.add(memory.get("role_id"))
        key = memory["memory_id"]
        if key in latest:
            previous = latest[key]
            if previous.get("revision", 0) > memory.get("revision", 0):
                continue
            if previous.get("revision", 0) == memory.get("revision", 0) and previous != memory:
                raise ValueError(f"inconsistent snapshot for {key}")
        latest[key] = memory
    if len(roles) > 1:
        raise ValueError("plan_archive requires a single role snapshot")
    return [row for row in latest.values() if row.get("storage", "active") == "active"]


def _trusted_entities(memory):
    source = memory.get("source") or {}
    if (source.get("origin", "main") != "main" or source.get("speaker", "user") != "user"
            or memory.get("evidence_mode") in {"hypothetical", "reported", "inferred"}):
        return set()
    sourced = (source.get("user_event_seq") is not None or source.get("user_event_ref")
               or memory.get("evidence_refs") or any(a.get("evidence") for a in memory.get("attributes", [])))
    return set(memory.get("entities", [])) if sourced else set()


_BUSY_FLAGS = ("in_use", "in_answer", "answer_in_use", "being_corrected", "correcting", "in_correction")


def plan_archive(active_rows, policy, at, pressure_pending=False):
    """Plan one batch from a complete single-role active snapshot; never mutate it.

    Feed pressure_state into the following call when using the optional unique-source policy.
    A Boolean pressure flag remains sufficient for the baseline.
    """
    now = _instant(at)
    mode, high, low = _capacity(policy)
    windows = _policy_windows(policy)
    batch_limit = min(50, _integer(policy.get("max_moves", 50), "max_moves", 1))
    state = pressure_pending if isinstance(pressure_pending, dict) else {"pending": pressure_pending}
    postponed = set(state.get("deferred_ids", ())) if state.get("pending") else set()
    candidates = []
    future = []
    sources = Counter()
    total = 0
    defer_sources = policy.get("defer_unique_source", False)
    for memory in _active(active_rows):
        result = score(memory, policy, at)
        if not result["current"]:
            continue
        if result.get("valid_until"):
            future.append(_instant(result["valid_until"]))
        units = _units(memory, mode, policy)
        total += units
        entities = _trusted_entities(memory) if defer_sources else set()
        sources.update(entities)
        if (memory.get("pinned") or memory.get("agreement_mode") == "standing"
                or any(memory.get(flag) for flag in _BUSY_FLAGS)):
            continue
        anchor = _instant(memory.get("last_reconfirmed_at") or memory["first_user_evidence_at"])
        ready_at = _protection_end(memory, anchor, windows)
        if result["below_30_at"]:
            ready_at = max(ready_at, _instant(result["below_30_at"]))
        if ready_at > now:
            future.append(ready_at)
        elif result["archive_candidate"] and units > 0:
            candidates.append((result["raw"], anchor, memory["memory_id"], units, entities))
    pressure = total > high or (bool(state.get("pending")) and total > low)
    selected, deferred = [], []
    remaining = total
    if pressure:
        candidates.sort(key=lambda entry: entry[:3])
        later_units = sum(row[3] for row in candidates)
        for index, (_, _, key, units, entities) in enumerate(candidates):
            if remaining <= low or len(selected) >= batch_limit:
                break
            later_units -= units
            other_count = len(candidates) - index - 1
            alternative = later_units >= remaining - low or other_count >= batch_limit - len(selected)
            if (defer_sources and alternative and key not in postponed
                    and any(sources[entity] == 1 for entity in entities)):
                postponed.add(key)
                deferred.append(key)
                continue
            selected.append(key)
            remaining -= units
            sources.subtract(entities)
    pending = pressure and remaining > low
    another_batch = pending and (len(selected) < len(candidates))
    next_check = (now if another_batch else min(future, default=None)) if pending else None
    return {"move_ids": selected, "pressure_pending": pending, "next_check_at": _iso(next_check),
            "pressure_state": {"pending": pending, "deferred_ids": sorted(postponed) if pending else []},
            "deferred_ids": deferred, "capacity_mode": mode, "active_units": total,
            "remaining_units": remaining, "shortfall_units": max(0, remaining - low) if pending else 0,
            "tokenizer_version": TOKENIZER if mode == "tokens" else None,
            "summary_version": policy.get("summary_version", SUMMARY) if mode == "tokens" else None}
