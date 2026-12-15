"""Resolve source identities before filtering a projection or deleting its inputs."""
import json
from ..ledger.governance import decisions, rule


def version(db, role):
    return db.execute("SELECT coalesce(max(permission_version),0) FROM v2_sovereignty_log WHERE role=?",
                      (role,)).fetchone()[0]


def references(value, refs):
    if isinstance(value, str):
        return value in refs
    if isinstance(value, list):
        return any(references(v, refs) for v in value)
    if isinstance(value, dict):
        return any(k in refs or references(v, refs) for k,v in value.items())
    return False


def resolve(db, role, turns):
    refs = set(turns)
    objects = set()
    for turn, event in db.execute("SELECT turn_id,event_ref FROM host_events WHERE role=?", (role,)):
        if turn in turns:
            refs.add(event)
    rows = [(collection,key,json.loads(value)) for collection,key,value in db.execute(
        "SELECT collection,key,value FROM versions WHERE role=?", (role,))]
    edges = list(db.execute("SELECT ref,key FROM memory_source_keys WHERE role=?", (role,)))
    while True:
        before = len(refs)
        for ref, key in edges:
            if ref in refs:
                refs.add(key)
        for collection,key,value in rows:
            if (collection,key) in objects or not (key in refs or references(value, refs)):
                continue
            objects.add((collection,key))
            if key not in ("current","active","default"):
                refs.add(key)
            if collection == "turns":
                refs.update(value[k] for k in ("user_event_ref","assistant_event_ref","turn_ref","turn_id")
                            if value.get(k))
        if len(refs) == before:
            return refs, objects


def restrictions(db, role):
    turns = set()
    for d in decisions(db, role):
        kind = d["action_type"]
        op = rule(d["scope_rule"]).get("op")
        if kind in ("DISABLE","TOMBSTONE_DELETE") or kind=="SILENT_SCOPE" and op in (
                "turn_privacy","entity_turn",None):
            turns.add(d["target_turn_id"])
    if not turns:
        return frozenset(), frozenset()
    # A v2-only marked source cannot have v1 derivatives. Avoid a full history
    # traversal on every later turn when the restricted turn was never mirrored.
    existing = {r[0] for r in db.execute("""SELECT turn_id FROM host_events
                WHERE role=? AND turn_id IN (SELECT value FROM json_each(?))""",(role,json.dumps(sorted(turns))))}
    if not existing:
        return frozenset(turns), frozenset()
    refs, objects = resolve(db,role,turns)
    return frozenset(refs), frozenset(objects)
