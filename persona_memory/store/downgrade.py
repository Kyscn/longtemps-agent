"""Create an independently usable v7 or v6 database from a consistent v8–v13 snapshot."""
import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from persona_memory.app.role_catalog import FOUNDATION_TABLES, LEDGER_TABLES, _fence_role_inserts, _fence_network_links


HOST_COLUMNS = ("sequence", "role", "session", "origin", "turn_id", "event_ref", "text_hash",
                "instance", "state", "project_id", "project_name")


def _counts(db):
    tables = db.execute("""SELECT name FROM pragma_table_list WHERE schema='main'
                           AND type IN ('table','virtual','shadow') AND name NOT GLOB 'sqlite_*'
                           ORDER BY name""")
    return {name: db.execute('SELECT count(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0]
            for (name,) in tables}


def _restore_host_table(db, has_catalog):
    sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name='host_events'").fetchone()
    db.execute("DROP TRIGGER IF EXISTS pm_fence_host_events")
    db.execute("DROP INDEX host_event_current")
    db.execute("ALTER TABLE host_events RENAME TO host_events_v8")
    db.execute("""CREATE TABLE host_events (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, session TEXT NOT NULL,
        origin TEXT NOT NULL, turn_id TEXT NOT NULL, event_ref TEXT NOT NULL, text_hash TEXT,
        instance TEXT, state TEXT NOT NULL, project_id TEXT, project_name TEXT,
        UNIQUE (role,session,origin,turn_id), UNIQUE (role,session,origin,event_ref))""")
    columns = ",".join(HOST_COLUMNS)
    db.execute(f"INSERT INTO host_events({columns}) SELECT {columns} FROM host_events_v8")
    db.execute("DROP TABLE host_events_v8")
    if sequence:
        db.execute("UPDATE sqlite_sequence SET seq=? WHERE name='host_events'", (sequence[0],))
    db.execute("CREATE INDEX host_event_current ON host_events(role,session,origin,state)")
    if has_catalog:
        _fence_role_inserts(db, "host_events")


def _restore_v7_links(db, has_catalog):
    # The v7 runtime owns the earlier FK actions and original covering indexes.
    db.execute("CREATE TEMP TABLE saved_links AS SELECT * FROM memory_links")
    db.execute("DROP TABLE memory_links")
    script = Path(__file__).with_name("migrations") / "007_memory_network.sql"
    statement = ""
    for line in script.read_text("utf8").splitlines(True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    db.execute("INSERT INTO memory_links SELECT * FROM saved_links")
    db.execute("DROP TABLE temp.saved_links")
    if has_catalog:
        _fence_network_links(db)


def _convert(db, target):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (8, 9, 10, 11, 12, 13):
        raise ValueError(f"降级需要 v8 至 v13 源库，当前版本为 v{version}")
    before = _counts(db)
    pending = [dict(row) for row in db.execute("""SELECT sequence,role,user_id,session AS session_id,
               origin,turn_id,event_ref,state,delivery_status,received_at,user_text,text_hash
               FROM host_events WHERE delivery_status='pending' ORDER BY sequence""")]
    removed = [t for t in FOUNDATION_TABLES if t in before]
    removed.extend(t for t in reversed(LEDGER_TABLES) if t in before)
    if target == 6:
        removed.extend(("memory_links", "memory_nodes"))
    with db:
        db.execute("BEGIN IMMEDIATE")
        for table in removed:
            db.execute(f"DROP TABLE {table}")
        if version >= 9 and target == 7:
            _restore_v7_links(db, "pm_characters" in before)
        _restore_host_table(db, "pm_characters" in before)
        db.execute(f"PRAGMA user_version={target}")
    after = _counts(db)
    if after != {name: count for name, count in before.items() if name not in removed}:
        raise ValueError("降级前后保留表的记录数不一致")
    integrity = [row[0] for row in db.execute("PRAGMA integrity_check")]
    foreign_keys = [tuple(row) for row in db.execute("PRAGMA foreign_key_check")]
    if integrity != ["ok"] or foreign_keys:
        raise ValueError("降级副本未通过完整性或外键检查")
    return {"source_version": version, "target_version": target, "pending_events_exported": len(pending),
            "pending_events": pending, "integrity_check": integrity[0], "foreign_key_check": foreign_keys,
            "counts": {name: {"before": before[name], "after": count} for name, count in after.items()},
            "removed_table_counts": {name: before[name] for name in removed}}


def downgrade_database(src_path, dst_path, target_version=6):
    """Keep the source (including pending text) intact and publish a verified new destination."""
    if type(target_version) is not int or target_version not in (6, 7):
        raise ValueError("目标版本只支持 6 或 7")
    src, dst = Path(src_path).resolve(strict=True), Path(dst_path).absolute()
    if src == dst.resolve() or (dst.exists() and src.samefile(dst)):
        raise ValueError("源库与目标库必须不同")
    if dst.exists() or dst.is_symlink():
        raise FileExistsError("请指定尚不存在的目标库")
    dst.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pm-downgrade-", dir=dst.parent) as staging:
        snapshot = Path(staging) / "snapshot.sqlite3"
        with closing(sqlite3.connect(snapshot)) as db:
            # Online backup includes committed WAL frames without a write/checkpoint on the source.
            with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as source:
                source.backup(db)
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA foreign_keys=ON")
            db.row_factory = sqlite3.Row
            report = _convert(db, target_version)
        # Both operations fail if a competing publisher created the destination first.
        if os.name == "nt":
            snapshot.rename(dst)
        else:
            os.link(snapshot, dst)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src")
    parser.add_argument("dst")
    parser.add_argument("--target", type=int, choices=(6, 7), default=6)
    args = parser.parse_args()
    report = downgrade_database(args.src, args.dst, args.target)
    # The API returns recoverable text. The terminal only needs a locator and a fingerprint.
    for event in report["pending_events"]:
        text = event.pop("user_text")
        event["text_bytes"] = len(text.encode("utf-8")) if text is not None else None
        if text is not None:
            event["text_hash"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    report["pending_source"] = str(Path(args.src).resolve())
    print(json.dumps(report, ensure_ascii=True))


if __name__ == "__main__":
    main()
