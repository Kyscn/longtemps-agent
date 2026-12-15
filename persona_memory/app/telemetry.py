"""Role-scoped counters. No free-form event payloads or role epoch writes."""
from .common import require

KEYS = ("guard_turns", "audit_hits", "light_edits", "yellow_retries", "yellow_retry_success",
        "red_cards", "protocol_strips", "empty_recall_notices", "false_refusals",
        "user_correction_memory_fault", "user_correction_model_fault", "validator_downgrades",
        "graylist_created_yellow", "graylist_promoted_green", "graylist_demoted_red",
        "graylist_conflict_detected", "graylist_ttl_expired")


def graylist_transition(db, ctx, before, after):
    from persona_memory.consolidation.graylist import state
    old, new = state(before or {}), state(after)
    if old != new:
        key = {"yellow":"graylist_created_yellow", "green":"graylist_promoted_green",
               "red":"graylist_demoted_red", "expired":"graylist_ttl_expired"}.get(new)
        if key:
            increment(db, ctx, key)
    prior = (before or {}).get("graylist", {}).get("conflict_targets", ())
    if set(after.get("graylist", {}).get("conflict_targets", ())) - set(prior):
        increment(db, ctx, "graylist_conflict_detected")


def increment(db, ctx, key, delta=1):
    require(isinstance(key, str) and key in KEYS and type(delta) is int and 1 <= delta <= 100,
            "运行统计参数无效")
    db.execute("""INSERT INTO runtime_telemetry(role, metric_key, count, updated_at) VALUES(?,?,?,?)
                 ON CONFLICT(role,metric_key) DO UPDATE SET count=count+excluded.count,
                 updated_at=excluded.updated_at""", (ctx["role_id"], key, delta, ctx["at"]))


def record(s, c, payload):
    require(set(payload) <= {"metric_key", "delta"} and c["origin"] == "main", "运行统计参数无效")
    require(not str(payload.get("metric_key", "")).startswith("graylist_"), "灰名单统计由记忆事务写入")
    with s.store._transaction(True) as db:
        increment(db, c, payload["metric_key"], payload.get("delta", 1))
    return {"recorded": True}


def summary(s, c, backlog):
    counts = dict.fromkeys(KEYS, 0)
    with s.store._transaction() as db:
        counts.update((k, n) for k, n in db.execute(
            "SELECT metric_key,count FROM runtime_telemetry WHERE role=?", (c["role_id"],)) if k in counts)
    for name, numerator, denominator in (("audit_hit_rate","audit_hits","guard_turns"),
                                         ("yellow_retry_success_rate","yellow_retry_success","yellow_retries"),
                                         ("red_card_rate","red_cards","guard_turns")):
        counts[name] = counts[numerator]/counts[denominator] if counts[denominator] else 0.0
    return {**counts, "quarantined_backlog": backlog}
