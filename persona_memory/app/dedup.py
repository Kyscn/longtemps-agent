"""Authorize one older main event at a time for the offline extraction worker."""
from datetime import timedelta

from persona_memory.sessions.api import authorize, worker_binding

from .common import change, instant, require, stable_id


def _request(ctx, grant):
    return {**ctx, "scope": "worker_dedup", "purpose": "worker_dedup", "job_id": grant["job_id"],
            "grant_id": grant["grant_id"], "target_event_id": grant["target_event_id"]}


def _older(current, previous):
    left, right = instant(previous["at"]), instant(current["at"])
    return left < right or (left == right and previous["session_id"] == current["session_id"]
                            and previous.get("turn", 0) < current.get("turn", 0))


def _targets(turns, batch, specs):
    public = {t["user_event_ref"]: t for t in turns if t.get("origin") == "main"
              and t.get("completed") is True and t.get("role_id") == batch["role_id"]}
    writable = {row.get("user_event_ref", row.get("ref")): row for row in batch["writable_turns"]}
    result = {}
    for spec in specs:
        ref = spec.get("user_evidence_ref")
        current = public.get(ref)
        if not current or ref not in writable:
            continue
        # Exclude entities copied only from read-only overlap; the new user's own text must name one.
        utterance = current["user_text"]
        entities = {e for e in spec.get("entities", []) if isinstance(e, str) and 2 <= len(e) <= 64
                    and e in utterance and not e.startswith(("那家","这家","那次","这次","那个","这个"))
                    and e not in {"面馆","餐馆","公园","书店","餐厅","咖啡馆","工作","算法","观鸟点"}}
        if not entities:
            continue
        hits = []
        for old_ref, old in public.items():
            if old_ref in writable or old.get("user_id") != current.get("user_id") or not _older(current, old):
                continue
            named = {e for e in entities if e in old["user_text"]}
            if named:
                hits.append((len(named), old_ref, named))
        # A common name shared by several old events does not identify one target.
        if hits:
            best = max(hit[0] for hit in hits)
            matches = [(key,names) for count,key,names in hits if count == best]
            if len(matches) == 1:
                old_ref, terms = matches[0]
                result.setdefault(old_ref, set()).update(terms)
    return dict(list(result.items())[:8])


def grants_valid(ctx, snap, grant_ids):
    """Check a cached worker job before exposing its model messages; performs no archive read."""
    if ctx.get("origin") != "worker":
        return False
    for key in grant_ids:
        grant = snap["grants"].get(key)
        if (not grant or grant.get("status") == "revoked" or
                not authorize(grant, _request(ctx, grant), ctx["at"])["allowed"]):
            return False
    return True


def lookup_registered(service, ctx, snap, grant_ids):
    """Revalidate registered grants on completion, using only IDs retained with the internal job."""
    require(grants_valid(ctx,snap,grant_ids), "去重任务需重新领取", "conflict")
    rows = {}
    for key in dict.fromkeys(grant_ids):
        grant = snap["grants"].get(key)
        access = _request(ctx, grant)
        candidates = service.store.archive_candidates({**ctx,"access":access}, {}, ctx["at"])
        for candidate in candidates:
            memory = candidate["memory"]
            # A single event can support several statements. Keep statements about the identified entity.
            haystack = [memory.get("body", ""), *[str(e) for e in memory.get("entities", [])]]
            for attribute in memory.get("attributes", []):
                haystack.append(str(attribute.get("value", "")))
            if any(name in text for name in grant["matched_entities"] for text in haystack):
                rows.setdefault(memory["memory_id"], {**candidate, "worker_grant_id": key})
    return list(rows.values())


def lookup(service, ctx, snap, batch, specs):
    require(ctx.get("origin") == "worker" and batch["role_id"] == ctx["role_id"]
            and snap["role_id"] == ctx["role_id"] and batch["purpose"] == "extract",
            "后台定向查重身份不符", "denied")
    targets = _targets(service.store.records(ctx, "turns").values(), batch, specs)
    registry, pending, conditions, keys = snap["grants"], [], [], []
    for ref, entities in targets.items():
        key = stable_id("dedup",ctx["role_id"],ctx["session_id"],ctx["turn_id"],batch["batch_id"],ref,
                        sorted(entities))
        keys.append(key)
        old = registry.get(key)
        if old and old.get("status") != "revoked" and authorize(old,_request(ctx,old),ctx["at"])["allowed"]:
            continue
        grant = worker_binding({**ctx,"job_id":key,"target_event_id":ref,
                                "expires_at":(instant(ctx["at"])+timedelta(minutes=10)).isoformat()}, ctx["at"])
        grant.update(batch_id=batch["batch_id"], matched_entities=sorted(entities))
        conditions.append({"collection":"grants", "key":key, "revision":old["revision"] if old else None})
        pending.append(change("grants",key,grant))
    if pending:
        operation = stable_id("register-dedup",ctx.get("instance_id"),conditions,batch["batch_id"])
        receipt = service.store.commit(ctx, {"op_id":operation, "expected_epoch":snap["epoch"],
                                             "preconditions":conditions,"changes":pending,
                                             "export_keys":[], "evidence_refs":[]})
        # Keep the original evidence/memory snapshot. A concurrent writer still causes the enclosing
        # batch registration to fail its epoch check instead of blessing stale input as current.
        for row in pending:
            key = row["key"]
            registry[key] = {**row["value"],"revision":receipt["revisions"]["grants"][key]}
        snap["epoch"] = receipt["epoch"]
    return snap, lookup_registered(service,ctx,snap,keys)
