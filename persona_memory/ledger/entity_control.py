"""Resolve role-local identity and dependency closures inside the ledger write transaction."""
from hashlib import sha256
import json

from . import governance as gov


ACTIONS = {"tombstone": "TOMBSTONE_DELETE", "disable": "DISABLE", "silent": "SILENT_SCOPE"}
IDENTITY_FIELDS = ("entity_key", "slot_owner", "subject", "alias_group_id")
RESERVED = {"self", "@proposal"}


def token(value):
    return sha256(value.strip().casefold().encode()).hexdigest()


def names(record):
    return {record[k] for k in IDENTITY_FIELDS if record.get(k) and record[k] not in RESERVED}


def blocked(db, role, span, events):
    denied, references, lengths = set(), set(), set()
    for decision in gov.decisions(db, role):
        rule = gov.rule(decision["scope_rule"])
        if rule.get("op") == "entity_block":
            denied.update(rule["keys"])
            references.update(rule["events"])
            lengths.update(rule["lengths"])
    if not denied:
        return False
    for event in events:
        if any(token(name) in denied for name in names(vars(event))):
            return True
        if any(edge.event_id in references for edge in getattr(event, "evidence", ())):
            return True
    text = span.full_text.casefold()
    return any(token(text[i:i+n]) in denied for n in lengths for i in range(len(text)-n+1))


def closure(db, role, identities):
    rows = [dict(row) for row in db.execute("""
        SELECT event_id,turn_id,entity_key,slot_owner,subject,alias_group_id
        FROM v2_bitemporal_events WHERE role=?""", (role,))]
    edges = list(db.execute("SELECT claim_event_id,evidence_event_id FROM v2_claim_evidence WHERE role=?", (role,)))
    turns, ids, tokens = set(), set(), set(identities)
    for row in rows:
        row["tokens"] = {token(name) for name in names(row)}
    while True:
        previous = len(turns), len(ids), len(tokens)
        for row in rows:
            if row["turn_id"] in turns or row["event_id"] in ids or row["tokens"] & tokens:
                turns.add(row["turn_id"])
                ids.add(row["event_id"])
                # A place visited by a subject is not itself an alias of that subject.
                if row["alias_group_id"]:
                    tokens.add(token(row["alias_group_id"]))
                    if row["entity_key"] and row["entity_key"] not in RESERVED:
                        tokens.add(token(row["entity_key"]))
        ids.update(child for child, parent in edges if parent in ids)
        if previous == (len(turns), len(ids), len(tokens)):
            return turns, ids, tokens, rows


def resolve_block(db, role, initial, lengths):
    turns, ids, tokens, rows = closure(db, role, initial)
    sizes = set(lengths)
    for row in rows:
        if row["event_id"] in ids:
            sizes.update(len(name.strip().casefold()) for name in names(row) if token(name) in tokens)
    sources = dict(db.execute("SELECT turn_id,full_text FROM v2_raw_spans WHERE role=?", (role,)))
    for turn, raw in sources.items():
        text = raw.casefold()
        if any(token(text[i:i+n]) in tokens for n in sizes for i in range(len(text)-n+1)):
            turns.add(turn)
    turns.update({t+"/assistant" for t in turns if t+"/assistant" in sources})
    return turns, ids, tokens, sizes


def forget(ledger, db, role, entity, aliases, mode, at, op, reason):
    if isinstance(aliases, str) or mode not in ACTIONS:
        raise ValueError("invalid entity governance request")
    labels = (entity, *aliases)
    if not op or any(not isinstance(n, str) or not n.strip() or n.strip().casefold() in RESERVED for n in labels):
        raise ValueError("invalid identity")
    initial = sorted({token(name) for name in labels})
    request = json.dumps([entity, initial, mode, at, reason], ensure_ascii=False)
    request_hash = sha256(request.encode()).hexdigest()
    previous = db.execute("SELECT * FROM v2_sovereignty_log WHERE role=? AND op_id=?", (role, op)).fetchone()
    if previous:
        rule = gov.rule(previous["scope_rule"])
        if rule.get("request_hash") != request_hash:
            raise ValueError("operation conflict")
        return dict(entity_key=entity, mode=mode, affected_turns=rule["turn_count"],
                    affected_events=len(rule["events"]), permission_version=previous["permission_version"])

    turns, ids, tokens, lengths = resolve_block(db, role, initial, (len(n.strip().casefold()) for n in labels))
    turn_rule = None if mode == "tombstone" else {"v": 2, "op": "entity_turn"}
    for turn in sorted(turns):
        ledger._govern(db, role, ACTIONS[mode], turn, at, op + ":turn:" + token(turn), None, turn_rule, None, physical=mode=="tombstone",defer=True)
    rule = dict(v=2, op="entity_block", mode=mode, initial=initial, keys=sorted(tokens), lengths=sorted(lengths),
                events=sorted(ids), turn_count=len(turns), request_hash=request_hash)
    marker = ledger._govern(db, role, "SILENT_SCOPE", "entity:" + token(op), at, op, None, rule, None,defer=True)
    return dict(entity_key=entity, mode=mode, affected_turns=len(turns),
                affected_events=len(ids), permission_version=marker.permission_version)
