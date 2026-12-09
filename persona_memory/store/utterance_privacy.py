"""Source-scoped lifecycle rules for literal user records, inside the store transaction."""
import json

from .index import _source_refs


def source_rows(db, role, ref):
    rows = db.execute("""SELECT v.value FROM memory_source_keys k JOIN heads h
        ON h.role=k.role AND h.collection='memories' AND h.key=k.key
        JOIN versions v USING(role,collection,key,revision)
        WHERE k.role=? AND k.ref=?""", (role, ref))
    return [json.loads(raw) for raw, in rows]


def retirement(row):
    source = row.get("source") or {}
    if (row.get("assistant_record") or row.get("speaker") in ("assistant", "third_party")
            or isinstance(source, dict) and source.get("speaker") in ("assistant", "third_party")):
        return None
    if row.get("status") in ("revoked", "superseded"):
        return row["status"]
    if any(action.get("action") == "correct" for action in row.get("action_history", ())):
        return "superseded"
    return None


def related_slices(db, role, targets):
    """Expand from each original target, never through an unrelated formal sibling."""
    if not targets:
        return set()
    rows = db.execute("""WITH targets(id) AS (SELECT value FROM json_each(?)),
        refs(ref) AS (
          SELECT id FROM targets UNION
          SELECT k.ref FROM targets t JOIN memory_source_keys k ON k.role=? AND k.key=t.id
        )
        SELECT DISTINCT k.key FROM refs JOIN memory_source_keys k ON k.role=? AND k.ref=refs.ref
        JOIN heads h ON h.role=k.role AND h.collection='memories' AND h.key=k.key
        JOIN versions v USING(role,collection,key,revision)
        WHERE json_extract(v.value,'$.user_record')=1""", (json.dumps(sorted(targets)), role, role))
    return {key for key, in rows}


def cascade(store, db, role, changes, exports):
    """Expand retirements before the first write, including overlapping changes in this request."""
    pending = {item["key"]: item for item in changes if item.get("collection") == "memories"}
    retired = {}
    for key, item in pending.items():
        row = item.get("value", {})
        if item.get("operation") == "retire":
            row = {**(store._current(db, role, "memories", key) or {}), **row, "status": "revoked"}
        status = retirement(row)
        if not status:
            continue
        refs = set(_source_refs(row))
        refs.update(ref for ref, in db.execute(
            "SELECT ref FROM memory_source_keys WHERE role=? AND key=?", (role, key)))
        for ref in refs:
            if retired.get(ref) != "revoked":
                retired[ref] = status
    candidates = {k: item["value"] for k, item in pending.items() if item.get("value", {}).get("user_record")}
    for ref in retired:
        candidates.update((row["memory_id"], row) for row in source_rows(db, role, ref)
                          if row.get("user_record") and row["memory_id"] not in candidates)
    result = list(changes)
    for key, row in candidates.items():
        if row.get("status", "current") != "current":
            continue
        ref = row["source"]["ref"]
        status = retired.get(ref)
        if not status and key in pending:
            statuses = {retirement(other) for other in source_rows(db, role, ref)}
            status = "revoked" if "revoked" in statuses else "superseded" if "superseded" in statuses else None
        if not status:
            continue
        edit = {"collection": "memories", "key": key, "operation": "upsert", "value": {**row, "status": status}}
        if key in pending:
            result[result.index(pending[key])] = edit
        else:
            result.append(edit)
        job = {"object_kind": "memory", "object_id": key}
        if job not in exports:
            exports.append(job)
    return result


def visible(store, db, ctx, memory):
    from ..app.user_records import eligible_turn
    source = memory.get("source") or {}
    role, ref = ctx["role_id"], source.get("ref")
    turn = store._current(db, role, "turns", source.get("turn_ref"), live_only=True) or {}
    if (not ref or not eligible_turn(turn) or turn.get("public") is False
            or ctx.get("origin") == "worker" or source.get("origin") != "main"
            or source.get("role_id") != role or source.get("user_id") != ctx.get("user_id", "local-user")
            or any(turn.get(k) != source.get(k) for k in ("turn_ref", "session_id", "turn_id", "user_id", "project_id"))
            or (turn.get("project_id") and ctx.get("project_id") != turn["project_id"])
            or turn.get("user_event_ref") != ref or source.get("user_event_ref") != ref
            or memory.get("evidence_refs") != [ref] or not memory.get("body") or memory["body"] not in turn.get("user_text", "")):
        return False
    return not any(retirement(row) for row in source_rows(db, role, ref))
