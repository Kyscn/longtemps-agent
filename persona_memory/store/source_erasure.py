"""Role-local physical cleanup. In-progress receipts contain identifiers only."""
import json
from .source_governance import resolve, references


def rebuild(db):
    for table in ("active_fts","archive_fts"):
        for command in ("rebuild","integrity-check"):
            db.execute(f"INSERT INTO {table}({table}) VALUES(?)",(command,))


def erase(db, role, turn):
    db.execute("PRAGMA secure_delete=ON")
    refs, objects = resolve(db,role,{turn})
    encoded = json.dumps(sorted(refs))
    for collection,key in objects:
        for table in ("heads","versions"):
            db.execute(f"DELETE FROM {table} WHERE role=? AND collection=? AND key=?", (role,collection,key))
    values = "(SELECT value FROM json_each(?))"
    args = role,encoded
    nodes = f"(SELECT node_id FROM memory_nodes WHERE role_id=? AND memory_id IN {values})"
    db.execute(f"DELETE FROM memory_links WHERE src_id IN {nodes} OR dst_id IN {nodes}", args+args)
    for table, columns in (
        ("host_events","turn_id event_ref"), ("memory_source_keys","key ref"),
        ("memory_speech_refs","ref"), ("memory_vectors","memory_id"), ("memory_lineage","memory_id"),
        ("confirmations","key source_turn"), ("reply_basis_index","turn_key turn_ref"),
        ("assistant_speech_drawer","turn_key turn_id assistant_event_ref"),
        ("private_regression_cases","turn_ref target_id"), ("care_records","source_event_ref"),
        ("persona_ledger","turn_id"), ("exports","object_id"),
        ("active_docs","key"), ("archive_docs","key"), ("active_terms","key"), ("archive_terms","key"),
        ("active_fts","key"), ("archive_fts","key"), ("memory_nodes","memory_id")
    ):
        scope = "role_id" if table=="memory_nodes" else "role"
        for column in columns.split():
            db.execute(f"DELETE FROM {table} WHERE {scope}=? AND {column} IN {values}",args)
    db.execute(f"""DELETE FROM persona_ledger WHERE role=? AND EXISTS
        (SELECT 1 FROM json_each(source_refs_json) WHERE value IN {values})""",args)
    for op, raw in list(db.execute("SELECT op_id,receipt FROM operations WHERE role=?", (role,))):
        receipt = json.loads(raw)
        if not receipt.get("erasure") and references(receipt,refs):
            db.execute("UPDATE operations SET receipt=? WHERE role=? AND op_id=?",
                       ('{"erased":true}',role,op))
    db.execute("DELETE FROM hot_memory_snapshots WHERE role=?", (role,))
    db.execute("UPDATE roles SET epoch=epoch+1 WHERE role=?", (role,))
    rebuild(db)
    return sorted({key for _,key in objects})


def cleanup(root, role, ids):
    from ..workspaces.disk import RoleDisk
    from ..workspaces.journal import load, refresh_indexes, Changes
    if not root or not ids:
        return
    disk=RoleDisk(root,role)
    if not disk.state.exists():
        return
    with disk.locked():
        owners = {}
        for path in disk.private("对象").glob("*.json"):
            state=load(disk.private("对象/"+path.name))
            if state["object_id"] in ids:
                owners[path.stem]=(path,state)
        for path in disk.private("归属").glob("*.json"):
            claim=load(disk.private("归属/"+path.name))
            if claim["owner"] not in owners:
                continue
            relative=claim["path"]
            disk.business(relative).unlink(missing_ok=True)
            for info in disk.private("冲突").glob("*/*/说明.json"):
                entry=disk.private(info.parent.relative_to(disk.state).as_posix())
                if load(entry/"说明.json")["relative_path"]==relative:
                    for name in ("外部改件","本次导出","差异.diff","说明.json"):
                        disk.private((entry/name).relative_to(disk.state).as_posix()).unlink(missing_ok=True)
            path.unlink()
        for path,state in owners.values():
            if state["kind"]=="memory" and disk.private("清单.json").exists():
                refresh_indexes(disk,Changes(disk,state["job_id"],state["revision"]),state["object_id"],None,None)
            path.unlink()


def pending(db,role,op,digest,ids,receipt):
    body = {**receipt,"in_progress":True,"erasure":sorted(set(ids))}
    db.execute("INSERT INTO operations VALUES (?,?,?,?,?)",(role,op,digest,digest,json.dumps(body)))


def finish(store,role,op):
    return _finish(store,role,[op])


def _finish(store,role,ops):
    import sqlite3
    todo={}
    with store._transaction() as db:
        for op in ops:
            row=db.execute("SELECT receipt FROM operations WHERE role=? AND op_id=?",(role,op)).fetchone()
            body=json.loads(row[0]) if row else {}
            if "erasure" in body:
                todo[op]=body
    if not todo:
        return
    ids={key for item in todo.values() for key in item["erasure"]}
    cleanup(getattr(store,"workspace",None),role,ids)
    try:
        with store.ledger_index.send_gate.hold(), store._transaction(reserve=True) as db:
            store.ledger_index.finish_erasure(db,role)
        store.checkpoint_truncate()
    except sqlite3.OperationalError as exc:
        # A logical decision may coexist with an older read snapshot. Never
        # complete its durable physical receipt until a retry drains both WALs.
        if str(exc)=="index contention deadline" and all(x.get("logical_ticket") for x in todo.values()):
            return
        raise
    with store._transaction(True) as db:
        if db.execute("""SELECT 1 FROM versions WHERE role=? AND key IN
                (SELECT value FROM json_each(?)) LIMIT 1""",(role,json.dumps(sorted(ids)))).fetchone():
            raise OSError("erasure incomplete")
        for op,body in todo.items():
            body.pop("erasure")
            body.pop("in_progress")
            db.execute("UPDATE operations SET receipt=? WHERE role=? AND op_id=?",
                       (json.dumps(body),role,op))


def finish_entity(store,role,op):
    from hashlib import sha256
    from ..ledger.entity_control import token
    with store._transaction() as db:
        actions=[key for key,turn in db.execute("""SELECT op_id,target_turn_id FROM v2_sovereignty_log
            WHERE role=? AND action_type='TOMBSTONE_DELETE'""",(role,))
            if key==op+":turn:"+token(turn)]
    _finish(store,role,["erase:"+sha256(key.encode()).hexdigest() for key in actions])
