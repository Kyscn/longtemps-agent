"""M1 invariants exercised against real, independently reopened SQLite stores."""
import hashlib
import json
import random
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from persona_memory.app.role_catalog import LEDGER_TABLES, RoleCatalog
from persona_memory.ledger import EventAtomInput, LedgerStore, MoodEffectInput, RawSpanInput
from persona_memory.ledger.barrier import load_authorized_atoms
from persona_memory.ledger.projection import project_intervals, project_mood
from persona_memory.store.api import open_store


def fixture(turn, value, valid=100, recorded=None, mode="state", **kwargs):
    recorded = valid if recorded is None else recorded
    raw = RawSpanInput(turn, "session-" + turn, value, recorded, "op-" + turn)
    event = EventAtomInput(0, len(value), value, mode, "meeting", "place", value, valid, recorded, **kwargs)
    return raw, (event,)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf8")


def public_bytes(ledger, v=250, s=260):
    view = ledger.read_snapshot("r", v, s,audience_context="private",local_judgment="ok")
    timeline = ledger.query_state_timeline("r", "meeting", "place", v, s,audience_context="private",local_judgment="ok")
    return canonical(dict(snapshot=asdict(view), timeline=asdict(timeline),
                          count=asdict(ledger.query_distinct_count("r", "meeting", v, s,audience_context="private",local_judgment="ok")),
                          hops=[asdict(e) for e in ledger.query_two_hop_facts("r", ["place"], v, s,audience_context="private",local_judgment="ok")],
                          prompt=[{"role":"system","content":"\n".join(e.quote for e in view.facts)}]))


def ghost_cases():
    cases = []
    for mode in ("occurred", "preference", "detail", "commitment"):
        cases.append(("independent-" + mode, [fixture("other", "留存", mode="occurred", count_unit="kept"),
                                             fixture("remove", "已删", mode=mode, count_unit="unit")], "remove", 250, 260))
    east, north, south = fixture("east", "东门", 100), fixture("north", "北门", 120), fixture("south", "南门", 135)
    cases += [("delete-second", [east, north], "north", 250, 260),
              ("delete-middle", [east, north, south], "north", 250, 260),
              ("delete-last", [east, north, south], "south", 250, 260),
              ("retroactive", [fixture("east", "东门", 105, 110), fixture("north", "北门", 105, 130)],
               "north", 105, 150)]
    return cases


def sqlite_backup(source, dest):
    with closing(sqlite3.connect(dest)) as copy:
        source.backup(copy)


def committed_fixture(case_index, event_index, is_deleted_source):
    # Alternate a genuinely pending source with a source already covered by a
    # watermark. Some surviving siblings also stay hot across the cold restore.
    return case_index % 2 == 0 if is_deleted_source else (case_index + event_index) % 3 != 0


def run_ghosts(folder):
    results = []
    for index, (name, rows, removed, v, s) in enumerate(ghost_cases()):
        path, cold = folder / (name + ".db"), folder / (name + "-cold.db")
        cleanpath = folder / (name + "-clean.db")
        with LedgerStore(cleanpath) as clean, LedgerStore(path) as dirty:
            for pos, (raw, events) in enumerate(rows):
                effects = [MoodEffectInput(raw.turn_id + ".0", 0.5, 40, raw.created_at)]
                dirty.ingest_span("r", raw, events, effects,audience_context="private",local_judgment="ok")
                if raw.turn_id != removed:
                    clean.ingest_span("r", raw, events, effects,audience_context="private",local_judgment="ok")
                if committed_fixture(index, pos, raw.turn_id == removed):
                    assert dirty.commit_pending("r", raw.turn_id, raw.turn_id + ".0", 0)
                    if raw.turn_id != removed:
                        assert clean.commit_pending("r", raw.turn_id, raw.turn_id + ".0", 0)
            expected = public_bytes(clean, v, s)
            before = public_bytes(dirty, v, s)
            assert before != expected
            sqlite_backup(dirty.store._db, cold)
            dirty.record_decision("r", "TOMBSTONE_DELETE", removed, 140, op_id="erase")
            log = dirty.tombstones("r")
        for stage, file in (("restart", path), ("delayed", path), ("restore", cold)):
            with LedgerStore(file) as reopened:
                if stage == "restore":
                    assert public_bytes(reopened, v, s) == before
                    reopened.replay_tombstones_after_restore("r", log)
                    reopened.replay_tombstones_after_restore("r", log)
                if stage != "restart":
                    raw, events = next(row for row in rows if row[0].turn_id == removed)
                    assert not reopened.commit_pending("r", removed, removed + ".0", 0)
                    assert not reopened.ingest_span("r", raw, events,audience_context="private",local_judgment="ok")
                actual = public_bytes(reopened, v, s)
                results.append(dict(case=name, stage=stage, valid=v, recorded=s, equal=(actual == expected),
                                    clean=hashlib.sha256(expected).hexdigest(), actual=hashlib.sha256(actual).hexdigest(),
                                    before=hashlib.sha256(before).hexdigest(), byte_length=len(actual)))
    return results


class LedgerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "ledger.db"
        self.ledger = LedgerStore(self.path)
        self.addCleanup(self.ledger.close)

    def test_immutable_atomic_evidence_and_idempotency(self):
        l = self.ledger
        raw, (a,) = fixture("t", "猫🐈与树")
        for bad in (replace(a, char_start=-1), replace(a, char_end=20), replace(a, quote="别处"),
                    replace(a, char_start=1, char_end=1, quote="")):
            with self.assertRaises(ValueError):
                l.ingest_span("r", raw, (a, bad),audience_context="private",local_judgment="ok")
        self.assertFalse(l.store._db.execute("SELECT * FROM v2_raw_spans").fetchall())
        for _ in range(2):
            self.assertEqual(("t.0",), l.ingest_span("r", raw, (a,),audience_context="private",local_judgment="ok"))
        with self.assertRaises(ValueError):
            l.ingest_span("r", raw, (replace(a, value_text="changed"),),audience_context="private",local_judgment="ok")
        db = l.store._db
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            db.execute("UPDATE v2_bitemporal_events SET valid_to=200")
        self.assertEqual(1, db.execute("SELECT count(*) FROM v2_bitemporal_events").fetchone()[0])
        d = l.record_decision("r", "TOMBSTONE_DELETE", "t", 200, op_id="forget")
        self.assertEqual(d, l.record_decision("r", "TOMBSTONE_DELETE", "t", 200, op_id="forget"))
        for cmd in ("UPDATE v2_sovereignty_log SET created_at=0", "DELETE FROM v2_sovereignty_log"):
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(cmd)
        self.assertEqual(1, db.execute("PRAGMA secure_delete").fetchone()[0])
        self.assertEqual("wal", db.execute("PRAGMA journal_mode").fetchone()[0])

    def test_twenty_four_ghost_replays(self):
        audit = run_ghosts(self.root)
        self.assertEqual(24, len(audit))
        self.assertEqual([], [r for r in audit if not r["equal"]])

    def test_two_connections_hot_to_committed_and_targeted_tickets(self):
        l = self.ledger
        raw, events = fixture("A", "甲")
        l.ingest_span("r", raw, events,audience_context="private",local_judgment="ok")
        raw, (b,) = fixture("B", "乙", mode="detail")
        l.ingest_span("r", raw, [b, b],audience_context="private",local_judgment="ok")
        with LedgerStore(self.path) as reader:
            rows = reader.lookup_span_pointers("r", "B", 130, 130,audience_context="private",local_judgment="ok").events
            self.assertEqual(["L0 hot_uncommitted"] * 2, [x.layer for x in rows])
            self.assertEqual(0, reader.committed_seq("r"))
            with reader._transaction() as db:
                self.assertFalse(load_authorized_atoms(db, "r", 130, False,audience_context="private",local_judgment="ok"))
                l.record_decision("r", "TOMBSTONE_DELETE", "A", 141, op_id="del-a")
                l.record_decision("r", "DISABLE", "B", 142, op_id="off-b", target_event_id="B.0")
                self.assertFalse(l.commit_pending("r", "A", "A.0", 0))
                self.assertFalse(l.commit_pending("r", "B", "B.0", 0))
                self.assertTrue(l.commit_pending("r", "B", "B.1", 0))
                self.assertFalse(load_authorized_atoms(db, "r", 150, False,audience_context="private",local_judgment="ok"))
            self.assertTrue(l.commit_pending("r", "B", "B.1", 0))
            self.assertEqual(0, l.drain_pending("r"))
            self.assertEqual(1, reader.committed_seq("r"))
            late = reader.lookup_span_pointers("r", "B", 150, 150,audience_context="private",local_judgment="ok")
            self.assertEqual([("B.1","L2 committed")], [(x.event_id,x.layer) for x in late.events])
            self.assertIsNone(late.full_text)

    def test_drain_preserves_evidence_across_sessions_and_retries(self):
        l = self.ledger
        raw, events = fixture("A", "听雨", mode="occurred", count_unit="rain")
        l.ingest_span("r", raw, events, [MoodEffectInput("A.0", 1, 30, 100)],audience_context="private",local_judgment="ok")
        with LedgerStore(self.path) as other:
            hot = other.read_snapshot("r", 130, 130,audience_context="private",local_judgment="ok")
            self.assertEqual((1, "L0 hot_uncommitted", .5), (len(hot.facts), hot.facts[0].layer, hot.mood))
            self.assertFalse(l.commit_pending("r", "A", "A.0", 999))
            self.assertEqual((1, 0, 1), (l.drain_pending("r"), l.drain_pending("r"), other.committed_seq("r")))
            current = other.read_snapshot("r", 130, 130,audience_context="private",local_judgment="ok")
            self.assertEqual((replace(hot.facts[0], layer="L2 committed"),), current.facts)
            self.assertEqual((hot.graph, hot.mood, hot.counts), (current.graph, current.mood, current.counts))

    def test_replace_cannot_circumvent_immutable_rows_or_tombstone(self):
        l = self.ledger
        raw, events = fixture("a", "记录")
        l.ingest_span("r", raw, events,audience_context="private",local_judgment="ok")
        db = l.store._db
        for table in ("v2_raw_spans", "v2_bitemporal_events"):
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute(f"DELETE FROM {table}")
        original = tuple(db.execute("SELECT * FROM v2_raw_spans").fetchone())
        l.record_decision("r", "TOMBSTONE_DELETE", "a", 110, op_id="erase")
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT OR REPLACE INTO v2_sovereignty_log SELECT * FROM v2_sovereignty_log")
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO v2_raw_spans VALUES("+",".join("?" for _ in original)+")", original)

    def test_governance_rechecks_cached_mood_and_json_restore_is_atomic(self):
        l = self.ledger
        raw, events=fixture("a", "晴天")
        l.ingest_span("r", raw, events, [MoodEffectInput("a.0", 2, 30, 100)],audience_context="private",local_judgment="ok")
        events = l.read_snapshot("r", 110, 110,audience_context="private",local_judgment="ok").facts
        l.record_decision("r", "DISABLE", "a", 120, op_id="off")
        with l._transaction() as db:
            self.assertEqual(0, project_mood(db,"r",events,130,130,audience_context="private",local_judgment="ok"))
            self.assertGreater(project_mood(db,"r",events,110,110,audience_context="private",local_judgment="ok"),0)
        d = l.record_decision("r","TOMBSTONE_DELETE","other",121,op_id="remove")
        with LedgerStore(":memory:") as restore:
            serialized = json.loads(json.dumps(asdict(d)))
            with self.assertRaises(ValueError):
                restore.replay_tombstones_after_restore("r",[serialized,{**serialized,"role":"foreign"}])
            self.assertFalse(restore.tombstones("r"))
            for _ in range(2):
                restore.replay_tombstones_after_restore("r",[serialized])
            self.assertEqual((d,), restore.tombstones("r"))

    def test_random_overlays_match_independent_pointwise_winners(self):
        rng = random.Random(707)
        for i in range(75):
            start=rng.randrange(40)
            raw,events=fixture(str(i),str(i),start,rng.randrange(110,125),valid_to=start+rng.randint(1,12))
            self.ledger.ingest_span("r",raw,events,audience_context="private",local_judgment="ok")
        with self.ledger._transaction() as db:
            atoms=load_authorized_atoms(db,"r",130,audience_context="private",local_judgment="ok")
        history=project_intervals(atoms,0,include_history=True)
        for point in range(52):
            covering=[e for e in atoms if e.valid_from<=point<e.valid_to]
            winner=max(covering,key=lambda e:(e.recorded_from,e.turn_id,e.event_id),default=None)
            self.assertEqual([winner.event_id] if winner else [],
                             [e.event_id for e in history if e.valid_from<=point<e.valid_to])

    def test_two_concurrent_writers_and_correction_do_not_revive(self):
        l = self.ledger
        raw, events = fixture("working", "河岸")
        l.ingest_span("r", raw, events,audience_context="private",local_judgment="ok")
        gate, failures = threading.Barrier(2), []
        def work(delete):
            try:
                with LedgerStore(self.path) as other:
                    gate.wait(timeout=10)
                    if delete:
                        other.record_decision("r", "TOMBSTONE_DELETE", "working", 101, op_id="d")
                    else:
                        other.drain_pending("r")
            except Exception as exc:
                failures.append(str(exc))
        ts = [threading.Thread(target=work,args=(b,)) for b in (True,False)]
        for t in ts: t.start()
        for t in ts: t.join(15)
        self.assertFalse(failures)
        self.assertFalse(l.ingest_span("r", raw, events,audience_context="private",local_judgment="ok"))
        self.assertFalse(l.read_snapshot("r", 100, 100,audience_context="private",local_judgment="ok").facts)
        raw, events = fixture("another", "前天")
        l.ingest_span("r", raw, events,audience_context="private",local_judgment="ok")
        l.record_decision("r","CORRECTION","another",120,op_id="corr",target_event_id="another.0")
        self.assertTrue(l.lookup_span_pointers("r","another",110,119,audience_context="private",local_judgment="ok").events)
        self.assertFalse(l.lookup_span_pointers("r","another",110,120,audience_context="private",local_judgment="ok").events)
        self.assertFalse(l.commit_pending("r","another","another.0",1))

    def test_overlay_middle_split_ties_and_retroactive_visibility(self):
        l = self.ledger
        for raw, ev in [fixture("a","东",10,12,valid_to=90), fixture("c","西",35,50,valid_to=60),
                        fixture("b","北",35,50,valid_to=60)]:
            l.ingest_span("r",raw,ev,audience_context="private",local_judgment="ok")
        timeline=l.query_state_timeline("r","meeting","place",40,55,audience_context="private",local_judgment="ok")
        self.assertEqual([("a.0",10,35),("c.0",35,60),("a.0",60,90)],
                         [(e.event_id,e.valid_from,e.valid_to) for e in timeline.history])
        self.assertEqual("a.0",l.query_state_timeline("r","meeting","place",40,49,audience_context="private",local_judgment="ok").current[0].event_id)
        self.assertFalse(l.lookup_span_pointers("r","b",40,55,audience_context="private",local_judgment="ok").events)
        self.assertEqual("a.0",l.query_state_timeline("r","meeting","place",60,55,audience_context="private",local_judgment="ok").current[0].event_id)

    def test_source_fences_external_proof_and_complete_raw_context(self):
        l=self.ledger
        ext=RawSpanInput("web","x","来自网页的引文",100,"web","external","external_web")
        external = EventAtomInput(0,2,"来自","quote","reference","page","引文",100,100)
        l.ingest_span("r",ext,(external,replace(external,char_start=2,char_end=4,quote="网页")),audience_context="private",local_judgment="ok")
        text="开头☆"+"后续资料"*160+"尾声"
        raw=RawSpanInput("long","one",text,100,"long")
        a=EventAtomInput(0,2,"开头","occurred","visit","hall","抵达",100,100,
                         count_unit="hall",external_ref_span_id="web")
        b=replace(a,char_start=len(text)-2,char_end=len(text),quote="尾声",entity_key="exit")
        l.ingest_span("r",raw,(a,b),audience_context="private",local_judgment="ok")
        for i,(domain,speaker,auth,subject) in enumerate([("external_web","user","allowed","self"),
            ("tool_output","external","allowed","self"),("personal","assistant","allowed","self"),
            ("personal","user","pending","self"),("personal","user","denied","self"),("personal","user","allowed","other")]):
            l.ingest_span("r",replace(raw,turn_id=str(i),op_id=str(i),source_domain=domain,speaker=speaker,auth_status=auth),
                          [replace(a,subject=subject)],audience_context="private",local_judgment="ok")
        self.assertEqual(2,len(l.read_snapshot("r",100,100,audience_context="private",local_judgment="ok").facts))
        self.assertEqual(1,l.query_distinct_count("r","visit",100,100,audience_context="private",local_judgment="ok").max_count)
        pointers=l.lookup_span_pointers("r","long",100,100,audience_context="private",local_judgment="ok")
        self.assertEqual(text,pointers.full_text)
        self.assertEqual([e.quote for e in pointers.events],[text[e.char_start:e.char_end] for e in pointers.events])
        proof=l.read_external_ref("r","long.0",100,100,audience_context="private",local_judgment="ok")
        self.assertEqual((ext.full_text,"external_web","personal"),(proof.text,proof.entity_source,proof.experience_source))
        self.assertIsNone(l.read_external_ref("other","long.0",100,100,audience_context="private",local_judgment="ok"))
        l.record_decision("r","DISABLE","long",105,op_id="part",target_event_id="long.1")
        self.assertIsNone(l.lookup_span_pointers("r","long",110,110,audience_context="private",local_judgment="ok").full_text)
        self.assertIsNone(l.read_external_ref("r","long.1",110,110,audience_context="private",local_judgment="ok"))
        l.record_decision("r","DISABLE","web",115,op_id="private-appendix",target_event_id="web.1")
        self.assertIsNone(l.read_external_ref("r","long.0",116,116,audience_context="private",local_judgment="ok"))
        self.assertEqual(ext.full_text,l.read_external_ref("r","long.0",110,110,audience_context="private",local_judgment="ok").text)
        l.record_decision("r","TOMBSTONE_DELETE","web",120,op_id="end")
        self.assertIsNone(l.read_external_ref("r","long.0",110,110,audience_context="private",local_judgment="ok"))

    def test_count_alias_range_and_sql_hops_do_not_cross_hidden_bridge(self):
        l=self.ledger
        for t,session,entity,unit,alias in [("a","s1","seed","A",None),("b","s1","bridge","B","maybe"),
                    ("c","s2","far","C","maybe"),("d","s2","beyond","A",None)]:
            raw, atoms=fixture(t,t,mode="occurred",count_unit=unit,alias_group_id=alias)
            l.ingest_span("r",replace(raw,session_id=session),[replace(atoms[0],entity_key=entity)],audience_context="private",local_judgment="ok")
        hits=lambda: {e.turn_id for e in l.query_two_hop_facts("r",["seed"],120,120,audience_context="private",local_judgment="ok")}
        self.assertEqual({"a","b","c"},hits())
        count=l.query_distinct_count("r","meeting",120,120,audience_context="private",local_judgment="ok")
        self.assertEqual((2,3,(("B","C"),)),(count.min_count,count.max_count,count.ambiguous_pairs))
        before=l.store._db.total_changes
        self.assertEqual(l.project_star_graph("r",120,120,audience_context="private",local_judgment="ok"),l.project_star_graph("r",120,120,audience_context="private",local_judgment="ok"))
        self.assertEqual(before,l.store._db.total_changes)
        l.record_decision("r","DISABLE","b",115,op_id="off")
        self.assertEqual({"a"},hits())

    def test_catalog_backup_delete_and_all_seven_physical_fences(self):
        l=self.ledger
        cat=RoleCatalog(SimpleNamespace(store=l.store,workspace=self.root/"workspace"),"r")
        created=cat.call(dict(action="create",name="第二角色",revision=1))
        other=created["active"]
        def rows(role):
            return {t:[tuple(r) for r in l.store._db.execute("SELECT * FROM "+t+" WHERE role=?",(role,))]
                    for t in LEDGER_TABLES if t not in ('v2_cue_links','v2_claim_evidence')}
        for role in ("r",other):
            raw,ev=fixture("a","证据")
            l.ingest_span(role,raw,ev,[MoodEffectInput("a.0",1,20,100)],audience_context="private",local_judgment="ok")
            raw,ev=fixture("b","另存")
            l.ingest_span(role,raw,ev,enqueue_async=False,audience_context="private",local_judgment="ok")
            l.record_decision(role,"SILENT_SCOPE","b",101,op_id="quiet",scope_rule="proactive")
            self.assertFalse(l.commit_pending(role,"missing","missing.0",0))
        saved=rows(other)
        samples=rows("r")
        self.assertTrue(all(samples.values()) and all(saved.values()))
        dest=cat.call(dict(action="backup",id="r",revision=created["revision"]))["path"]
        with LedgerStore(Path(dest)/"memory.sqlite3") as portable:
            self.assertEqual(public_bytes(portable),public_bytes(l))
        warn=cat.call(dict(action="warn",id="r",revision=created["revision"]))
        cat.call(dict(action="delete",id="r",name=warn["name"],token=warn["token"]))
        self.assertFalse(any(rows("r").values()))
        self.assertEqual(saved,rows(other))
        for table,values in samples.items():
            with self.subTest(table=table), self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                l.store._db.execute(f"INSERT INTO {table} VALUES("+",".join("?" for _ in values[0])+")",values[0])
        self.assertFalse(l.store._db.execute("PRAGMA foreign_key_check").fetchall())

    def test_actual_v11_file_reopened_twice_preserves_every_legacy_row(self):
        src=self.root/"legacy.db"
        migrations=Path(__file__).resolve().parents[2]/"persona_memory/store/migrations"
        with closing(sqlite3.connect(src)) as db:
            for script in sorted(migrations.glob("*.sql"))[:11]:
                db.executescript(script.read_text("utf8"))
            db.execute("PRAGMA user_version=11")
            db.execute("INSERT INTO roles(role,epoch) VALUES('legacy',7)")
            db.commit()
            tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            def inventory(conn):
                return {t:sorted(map(tuple,conn.execute('SELECT * FROM "'+t+'"')),key=repr) for t in tables}
            expected=inventory(db)
        dest=self.root/"upgrade.db"
        shutil.copyfile(src,dest)
        for _ in range(2):
            with open_store(dest) as s:
                self.assertEqual(13,s._db.execute("PRAGMA user_version").fetchone()[0])
                self.assertEqual(expected,inventory(s._db))
                self.assertFalse(s._db.execute("PRAGMA foreign_key_check").fetchall())
