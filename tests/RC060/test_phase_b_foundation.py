import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from persona_memory.app import reply_basis
from persona_memory.app.common import change
from persona_memory.app.role_catalog import FOUNDATION_TABLES, RoleCatalog, _role_tables
from persona_memory.app.service import Service
from persona_memory.store import api
from persona_memory.store.downgrade import HOST_COLUMNS, downgrade_database
from persona_memory.workspaces import layout


AT = "2026-12-04T10:30:00+08:00"
SPOKEN = "2026-12-04T10:24:13.015+08:00"
CTX = dict(role_id="r", user_id="u", session_id="chat", turn_id="first", origin="main", at=AT, instance_id="host",audience_context="private",local_judgment="ok")
RAW = "原话保留两行。\n第二行有两个空格  和引号「在这里」。"


def turn(ref, origin="main", **fields):
    return {**dict(session_id="chat", user_id="u", turn_id=ref, origin=origin, completed=True,
                   user_event_ref=ref, user_text="用户原话", assistant_event_ref=ref+"-reply",
                   assistant_text="角色原话", assistant_message_id=ref+"-message", turn_ref=ref+"-key",
                   at=SPOKEN, completed_at=AT, memory_basis=[]), **fields}


def historical_db(path, version):
    migrations = sorted(Path(api.__file__).with_name("migrations").glob("*.sql"))
    with closing(sqlite3.connect(path)) as db, db:
        for file in migrations[:version]:
            db.executescript(file.read_text(encoding="utf8"))
        db.execute(f"PRAGMA user_version={version}")
        for ref, collection, value, retired, state in (
                ("old", "turns", turn("old", assistant_text="旧回复"), 0, "finished"),
                ("egg", "egg_turns", turn("egg", "egg"), 0, "finished"),
                ("other-origin", "turns", turn("other-origin", "egg"), 0, "finished"),
                ("half", "turns", turn("half", completed=False, completed_at=None), 0, "superseded"),
                ("hidden", "turns", turn("hidden"), 1, "finished"),
                ("revoked", "turns", turn("revoked", status="revoked"), 0, "finished")):
            db.execute("INSERT INTO heads VALUES('r',?,?,2,?)", (collection,ref,retired))
            db.executemany("INSERT INTO versions VALUES('r',?,?,?,?,?)",
                           [(collection,ref,1,1,json.dumps({**value,"assistant_text":"obsolete"})),
                            (collection,ref,2,2,json.dumps(value))])
            db.execute("INSERT INTO host_events(role,session,origin,turn_id,event_ref,state) VALUES('r','chat',?,?,?,?)",
                       (value["origin"],ref,ref,state))
        for area in ("active", "archive"):
            memory = {"created_at":SPOKEN,"updated_at":AT} if area=="active" else {"updated_at":AT}
            db.execute(f"INSERT INTO {area}_docs VALUES('r',?,1,NULL,'current',?)",(area,json.dumps(memory)))


class FoundationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "memory.sqlite3"

    def service(self):
        service = Service(self.path, self.root/"workspace", clock=lambda:AT)
        self.addCleanup(service.close)
        return service

    def rpc(self, service, method, ctx, payload):
        return service.handle(dict(type="request", contract="1.0", request_id="rc060",
                                   method=method, context=ctx, payload=payload))

    def commit(self, store, changes, *, exports=(), ctx=CTX):
        epoch = store.current_epoch(ctx)
        return store.commit(ctx, dict(op_id=f"write-{epoch}",expected_epoch=epoch,
                                      changes=changes,export_keys=list(exports)))

    def test_upgrade_both_legacy_versions_and_idempotent_reopen(self):
        for version in (6,7):
            with self.subTest(version=version):
                path = self.root/f"v{version}.db"
                historical_db(path, version)
                snapshots = []
                for _ in range(2):
                    with api.open_store(path) as store:
                        db=store._db
                        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
                        old = store.raw_event(CTX,"old")
                        self.assertEqual([old[k] for k in ("user_id","user_text","received_at","completed_at","delivery_status")],
                                         ["u","用户原话",SPOKEN,AT,"completed"])
                        self.assertEqual([x["event_ref"] for x in store.pending_events(CTX)],["half"])
                        self.assertEqual(store.raw_event({**CTX,"origin":"egg"},"egg")["user_text"],"用户原话")
                        self.assertEqual([tuple(r) for r in db.execute(
                            "SELECT turn_key,turn_ref FROM reply_basis_index")],[("old","old")])
                        self.assertEqual([tuple(r) for r in db.execute(
                            "SELECT turn_key,assistant_text FROM assistant_speech_drawer")],[("old","旧回复")])
                        self.assertEqual([tuple(r) for r in db.execute(
                            "SELECT memory_id,owner_role,writer_version,source_memory_ids,birth_recorded_at,updated_at "
                            "FROM memory_lineage ORDER BY memory_id")],
                            [("active",None,"legacy","[]",SPOKEN,AT),("archive",None,"legacy","[]",AT,AT)])
                        self.assertIsNone(store.raw_event(CTX,"hidden"))
                        snapshots.append([[tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY 1,2")]
                                          for table in ("host_events",*FOUNDATION_TABLES,"heads","versions")])
                self.assertEqual(*snapshots)

    def test_backfill_failure_rolls_back_ddl_and_version(self):
        historical_db(self.path,7)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE active_docs SET value='{'")
        with self.assertRaises(sqlite3.OperationalError):
            api.open_store(self.path)
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],7)
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(host_events)")],list(HOST_COLUMNS))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_lineage'").fetchone())
            db.execute("UPDATE active_docs SET value='{}'")
        with api.open_store(self.path) as store:
            self.assertEqual(store._db.execute("PRAGMA user_version").fetchone()[0],13)

    def test_crash_supersede_and_replay_through_rpc(self):
        env = dict(type="request",contract="1.0",request_id="crash",method="turn.prepare",context=CTX,
                   payload=dict(user_event_ref="first",user_text=RAW,user_spoken_at=SPOKEN,recent_public=[]))
        child = ("import json,os,sys; from persona_memory.app.service import Service; "
                 "s=Service(sys.argv[1],sys.argv[2]); r=s.handle(json.load(sys.stdin)); "
                 "os._exit(59 if r['ok'] else 1)")
        result = subprocess.run([sys.executable,"-B","-c",child,str(self.path),str(self.root/"workspace")],
                                input=json.dumps(env).encode("ascii"),capture_output=True,timeout=45)
        self.assertEqual(result.returncode,59)
        s = self.service()
        store = s.store
        self.assertEqual(store._db.execute("PRAGMA journal_mode").fetchone()[0],"wal")
        pending, = store.pending_events(CTX,"chat")
        self.assertEqual((pending["user_text"],pending["received_at"],pending["completed_at"],pending["state"]),
                         (RAW,SPOKEN,None,"current"))
        self.assertEqual(store.records(CTX,"turns"),{})
        next_ctx = {**CTX,"turn_id":"next"}
        self.assertTrue(self.rpc(s,"turn.prepare",next_ctx,dict(user_event_ref="next",user_text="下一条",recent_public=[]))["ok"])
        old = store.raw_event(CTX,"first")
        self.assertEqual((old["state"],old["delivery_status"],old["user_text"],old["received_at"]),
                         ("superseded","pending",RAW,SPOKEN))
        self.assertEqual([r["event_ref"] for r in store.pending_events(CTX)],["next","first"])
        self.assertEqual(store.pending_events(CTX,session_id="unrelated"),[])
        self.assertEqual([r["event_ref"] for r in store.pending_events(CTX,limit=1)],["next"])
        complete = dict(op_id="replay-first",user_event_ref="first",user_text=RAW,assistant_event_ref="reply-first",
                        assistant_message_id="message-first",assistant_text="这里是补全的答复。",completed_at=AT)
        for foreign in ({"role_id":"elsewhere"},{"user_id":"elsewhere"},{"origin":"egg"}):
            c = {**CTX,**foreign}
            self.assertIsNone(store.raw_event(c,"first"))
            self.assertEqual(store.pending_events(c),[])
        self.assertEqual(self.rpc(s,"turn.append",{**CTX,"user_id":"elsewhere"},complete)["error"]["code"],"denied")
        for key, alter in (("egg",{"origin":"egg"}), ("other",{"user_id":"another","session_id":"another-chat"}),
                           ("role",{"role_id":"another-role"})):
            c = {**CTX,**alter}
            store.begin_event(c,"first",key)
            self.assertEqual(store.raw_event(c,"first")["user_text"],key)
        self.assertEqual(store.pending_events(CTX,origin="egg"),[])
        self.assertEqual(store.pending_events({**CTX,"origin":"worker"},origin="egg")[0]["user_text"],"egg")
        self.assertTrue(self.rpc(s,"turn.append",CTX,complete)["ok"])
        self.assertTrue(self.rpc(s,"turn.append",CTX,complete)["ok"])
        done = store.raw_event(CTX,"first")
        self.assertEqual((done["state"],done["delivery_status"],done["completed_at"],done["received_at"],done["user_text"]),
                         ("finished","completed",AT,SPOKEN,RAW))
        self.assertEqual(len(store.records(CTX,"turns")),1)
        self.assertEqual([r["event_ref"] for r in store.pending_events(CTX)],["next"])
        self.assertEqual(store.raw_event({**CTX,"origin":"egg"},"first")["delivery_status"],"pending")

    def test_indexed_panel_latency_feedback_replacement_and_retirement(self):
        s = self.service()
        store = s.store
        db = store._db
        witness = dict(user_event_ref="witness",user_text="蓝色收纳袋。",recent_public=[])
        self.assertTrue(self.rpc(s,"turn.prepare",CTX,witness)["ok"])
        self.assertTrue(self.rpc(s,"turn.append",CTX,{**witness,"op_id":"witness","assistant_event_ref":"aw",
                                                     "assistant_text":"收到。","completed_at":AT})["ok"])
        size = 1024
        turns = [change("turns",str(i),turn(str(i))) for i in range(size)]
        last = turns[-1]["value"]
        last["memory_basis"] = [dict(target="witness",ref="witness",kind="对话记录",interpretation="核对原话")]
        self.commit(store,turns)
        panel = dict(session="chat",message=last["assistant_message_id"])
        worker = {**CTX,"origin":"worker"}
        statements = []
        db.set_trace_callback(statements.append)
        try:
            start = time.perf_counter_ns()
            result = reply_basis.panel(s,worker,panel)
            elapsed = (time.perf_counter_ns()-start)/1e6
        finally:
            db.set_trace_callback(None)
        sql = next(q for q in statements if "FROM reply_basis_index" in q)
        plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN "+sql)]
        self.assertTrue(any("SEARCH reply_basis_index USING PRIMARY KEY" in v for v in plan),plan)
        self.assertFalse(any("SCAN " in v for v in plan))
        history = [q for q in statements if "h.collection='turns'" in q]
        self.assertTrue(history and all("h.key=" in q for q in history))
        self.assertLess(elapsed,20)
        print("PB1_PERF "+json.dumps(dict(history_turns=size+1,milliseconds=round(elapsed,4),plan=plan)))
        self.assertEqual(result["items"][0]["quote"],witness["user_text"])
        for act,flag,want in (("mute","muted",True),("unmute","muted",False),
                              ("wrong","wrong",True),("unwrong","wrong",False)):
            response = self.rpc(s,"reply.basis",worker,{**panel,"action":act,"target":"witness"})
            self.assertTrue(response["ok"],response)
            self.assertIs(response["result"]["items"][0][flag],want)
        self.assertEqual(reply_basis.panel(s,{**worker,"user_id":"other"},panel),{"tracked":False,"items":[],"attribution":"unknown"})
        key = turns[-1]["key"]
        self.assertIsNone(store.turn_by_assistant_message({**CTX,"origin":"egg"},"chat",panel["message"]))
        with store._transaction(True) as con:
            con.execute("UPDATE heads SET retired=1 WHERE role='r' AND collection='turns' AND key=?",(key,))
        self.assertIsNone(store.turn_by_assistant_message(worker,"chat",panel["message"]))
        with store._transaction(True) as con:
            con.execute("UPDATE heads SET retired=0 WHERE role='r' AND collection='turns' AND key=?",(key,))
        bad = change("memories","invalid",{"kind":"unknown"})
        revocation = {**change("turns",key,{}),"operation":"retire"}
        with self.assertRaises(ValueError):
            self.commit(store,[revocation,bad])
        self.assertIsNotNone(store.turn_by_assistant_message(worker,"chat",panel["message"]))
        self.commit(store,[change("turns",key,{**last,"assistant_message_id":"replacement","assistant_text":""})])
        self.assertIsNone(store.turn_by_assistant_message(worker,"chat",panel["message"]))
        self.assertFalse(db.execute("SELECT 1 FROM assistant_speech_drawer WHERE role='r' AND turn_key=?",(key,)).fetchone())
        self.commit(store,[revocation])
        self.assertIsNone(store.turn_by_assistant_message(worker,"chat","replacement"))
        self.assertFalse(db.execute("SELECT 1 FROM reply_basis_index WHERE role='r' AND turn_key=?",(key,)).fetchone())

    def test_lineage_drawer_and_markdown_roundtrip_in_six_areas(self):
        s = self.service()
        store = s.store
        db = store._db
        provenance = dict(owner_role="joint",owner_name="共同记录",writer_version="0.6.0-rc.1",
                          extractor_model="fixture",skill_rev="test",source_memory_ids=["旧一","旧二"],
                          birth_persona_rev="p2",birth_emotion_stamp="平静",birth_recorded_at=SPOKEN,
                          heat_score=2.5,last_mentioned_turn=3,cooldown_until_turn=4,updated_at=AT)
        card = dict(kind="fact",body='这是「共同笔记」。\n下一行保留冒号：和值。',score={"tier":"P1"})
        archived = {**card,"body":"较早的笔记。","storage":"archived","archived_at":AT}
        public = turn("main",persona_rev="p2",emotion_stamp="平静")
        egg = turn("egg","egg",assistant_text="单独的馆员答复。")
        changes = [change("memories","new",{**card,**provenance}),change("memories","old",archived),
                   change("profiles","current",dict(text="简短设定。",profile_version="p0001")),
                   change("policies","current",dict(policy_version="v0001",principle_summary="原则摘要。")),
                   change("turns","chat",public),change("egg_turns","private",egg)]
        exports = [dict(object_kind=kind,object_id=item["key"]) for item,kind in
                   zip(changes,("memory","memory","profile","policy","turn","egg_turn"),strict=True)]
        self.commit(store,changes,exports=exports)
        self.assertGreaterEqual(s.export("r"),6)
        row = dict(db.execute("SELECT * FROM memory_lineage WHERE memory_id='new'").fetchone())
        row["source_memory_ids"] = json.loads(row["source_memory_ids"])
        self.assertEqual({k:row[k] for k in provenance},provenance)
        self.assertEqual(tuple(db.execute("SELECT owner_role,writer_version FROM memory_lineage WHERE memory_id='old'").fetchone()),(None,"legacy"))
        self.assertEqual([tuple(r) for r in db.execute("SELECT turn_key,assistant_text,persona_rev,emotion_stamp FROM assistant_speech_drawer")],
                         [("chat",public["assistant_text"],"p2","平静")])
        self.assertEqual([r[0] for r in db.execute("SELECT assistant_message_id FROM reply_basis_index")],["main-message"])
        self.assertFalse(any(egg["assistant_text"] in r[0] for r in db.execute("SELECT value FROM active_docs")))
        directory = s.workspace/"角色资料/r"
        zones = {"长期记忆":"new.md","存封记忆":"old.md","人设":"短人设.md","最高意志":"原则摘要.md",
                 "临时记忆":"main.md","潜意识":"egg.md"}
        for zone, name in zones.items():
            with self.subTest(zone=zone):
                file, = (directory/zone).rglob(name)
                raw = file.read_bytes()
                prefix, front, body = raw.decode().split("---\n",2)
                self.assertEqual(prefix,"")
                meta = {key:json.loads(val) for key,val in (line.split(": ",1) for line in front.splitlines())}
                self.assertEqual((meta["role_id"],meta["revision"]),("r",1))
                self.assertEqual(layout._md(meta,body),raw)
                if zone=="长期记忆":
                    self.assertEqual({k:meta[k] for k in provenance},provenance)
                    self.assertEqual(body.rstrip("\n"),card["body"])
        self.commit(store,[change("memories","new",card)])
        self.assertEqual(tuple(db.execute("SELECT birth_recorded_at,owner_role,heat_score FROM memory_lineage WHERE memory_id='new'").fetchone()),
                         (SPOKEN,"joint",2.5))

    def test_wal_snapshot_downgrade_counts_history_and_reupgrade(self):
        s = self.service()
        store = s.store
        db = store._db
        RoleCatalog(s,"r")
        db.execute("PRAGMA wal_autocheckpoint=0")
        store.begin_event(CTX,"pending",RAW,received_at=SPOKEN)
        card = dict(kind="fact",body="旧版本记忆",created_at=SPOKEN)
        self.commit(store,[change("memories","a",card),change("memories","b",{**card,"storage":"archived"})])
        self.commit(store,[change("memories","a",{**card,"body":"新版本记忆"})])
        db.execute("INSERT INTO memory_vectors VALUES('p','m',1,1,'r','a',2,'hash',?)",(b'\0\0\x80?',))
        db.execute("""INSERT INTO memory_links(src_id,dst_id,vis_code,edge_code,created_at,updated_at)
                      SELECT a.node_id,b.node_id,1,1,?,? FROM memory_nodes a,memory_nodes b
                      WHERE a.memory_id='a' AND b.memory_id='b'""",(AT,AT))
        keys = ("versions","heads","active_docs","archive_docs","memory_vectors","memory_nodes","memory_links")
        expected = {table:[tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY 1,2,3")] for table in keys}
        # Reserve a sequence above the largest remaining receipt.
        store.begin_event({**CTX,"turn_id":"later"},"later","另一次消息")
        db.execute("DELETE FROM host_events WHERE event_ref='later'")
        self.assertTrue(Path(str(self.path)+"-wal").stat().st_size)
        with self.assertRaises(ValueError):
            downgrade_database(self.path,self.path)
        for version in (7,6):
            with self.subTest(version=version):
                dest = self.root/f"target-{version}.sqlite3"
                result = downgrade_database(self.path,dest,version)
                self.assertEqual((result["source_version"],result["target_version"],result["integrity_check"],
                                  result["foreign_key_check"],result["pending_events_exported"]),(13,version,"ok",[],1))
                pending, = result["pending_events"]
                self.assertEqual((pending["event_ref"],pending["received_at"],pending["user_text"],pending["state"]),
                                 ("pending",SPOKEN,RAW,"superseded"))
                self.assertTrue(all(v["before"]==v["after"] for v in result["counts"].values()))
                with closing(sqlite3.connect(dest)) as copy:
                    self.assertEqual(copy.execute("PRAGMA user_version").fetchone()[0],version)
                    self.assertEqual([r[1] for r in copy.execute("PRAGMA table_info(host_events)")],list(HOST_COLUMNS))
                    self.assertEqual(copy.execute("SELECT * FROM host_events").fetchall(),
                                     [tuple(r) for r in db.execute("SELECT "+",".join(HOST_COLUMNS)+" FROM host_events")])
                    self.assertEqual(copy.execute("SELECT seq FROM sqlite_sequence WHERE name='host_events'").fetchone(),(2,))
                    self.assertTrue(copy.execute("SELECT 1 FROM sqlite_master WHERE name='pm_fence_host_events'").fetchone())
                    for table,rows in expected.items():
                        if version==6 and table in ("memory_nodes","memory_links"):
                            self.assertFalse(copy.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone())
                        else:
                            self.assertEqual(copy.execute(f"SELECT * FROM {table} ORDER BY 1,2,3").fetchall(),rows)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
                self.assertEqual(store.raw_event(CTX,"pending")["user_text"],RAW)
                before = hashlib.sha256(dest.read_bytes()).digest()
                with self.assertRaises(FileExistsError):
                    downgrade_database(self.path,dest,version)
                self.assertEqual(hashlib.sha256(dest.read_bytes()).digest(),before)
                invalid = dest.with_suffix(".invalid")
                with self.assertRaises(ValueError):
                    downgrade_database(dest,invalid,version)
                self.assertFalse(invalid.exists())
                with api.open_store(dest) as reopened:
                    self.assertEqual(reopened._db.execute("PRAGMA user_version").fetchone()[0],13)
                    self.assertEqual(reopened._db.execute("SELECT count(*) FROM memory_lineage").fetchone()[0],2)

    def test_role_backup_and_fences_during_and_after_deletion(self):
        service = self.service()
        catalog = RoleCatalog(service,"r")
        current = catalog.call({"action":"list"})
        current = catalog.call(dict(action="create",name="另一角色",revision=current["revision"]))
        other = current["active"]
        samples = {
            "private_regression_cases": dict(case_id="case", user_id="u", session_id="s", turn_ref="t",
                                            target_id="a", created_at=AT, updated_at=AT, payload_json="{}"),
            "runtime_telemetry": dict(metric_key="guard_turns",count=3,updated_at=AT),
            "memory_lineage": {"memory_id":"a"},
            "reply_basis_index": dict(user_id="u",session_id="s",assistant_message_id="msg",turn_key="t",turn_ref="ref",completed_at=AT),
            "hot_memory_snapshots": dict(user_id="u",updated_at=AT),
            "care_records": dict(record_id="care",user_id="u",source_event_ref="ref",detected_by="hard_gate",severity="elevated",created_at=AT,updated_at=AT),
            "persona_ledger": dict(entry_id="entry",persona_rev="p2",change_source="user_edit",recorded_at=AT),
            "assistant_speech_drawer": dict(turn_key="t",user_id="u",session_id="s",turn_id="t",assistant_event_ref="reply",assistant_text="正文",completed_at=AT),
        }
        def insert(db,table,role):
            fields = {"role":role,**samples[table]}
            db.execute(f"INSERT INTO {table}({','.join(fields)}) VALUES({','.join('?' for _ in fields)})",tuple(fields.values()))
        self.assertEqual(set(samples),set(FOUNDATION_TABLES))
        with service.store._transaction(True) as db:
            self.assertLessEqual(set(samples),set(_role_tables(db)))
            for table in samples:
                cols = db.execute(f"PRAGMA table_info({table})").fetchall()
                self.assertEqual((cols[0]["name"],cols[0]["notnull"],cols[0]["pk"]),("role",1,1))
                self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",("pm_fence_"+table,)).fetchone())
                for role in ("r",other):
                    insert(db,table,role)
        backup = Path(catalog.call(dict(action="backup",id=other,revision=current["revision"]))["path"])/"memory.sqlite3"
        with closing(sqlite3.connect(backup)) as copy, service.store._transaction() as db:
            for table in samples:
                self.assertEqual(copy.execute(f"SELECT * FROM {table}").fetchall(),[tuple(r) for r in db.execute(
                    f"SELECT * FROM {table} WHERE role=?",(other,))])
        warning = catalog.call(dict(action="warn",id=other,revision=current["revision"]))
        request = dict(action="delete",id=other,name=warning["name"],token=warning["token"])
        with patch("persona_memory.app.role_catalog.shutil.rmtree",side_effect=PermissionError), self.assertRaises(PermissionError):
            catalog.call(request)
        with closing(sqlite3.connect(self.path,isolation_level=None)) as writer:
            for state in ("deleting","deleted"):
                self.assertEqual(writer.execute("SELECT state FROM pm_characters WHERE id=?",(other,)).fetchone(),(state,))
                for table in samples:
                    with self.subTest(table=table,state=state), self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                        insert(writer,table,other)
                if state=="deleting":
                    catalog.call(request)
            for table in _role_tables(service.store._db):
                self.assertEqual(writer.execute(f'SELECT count(*) FROM "{table}" WHERE role=?',(other,)).fetchone(),(0,))
            for table in samples:
                self.assertEqual(writer.execute(f"SELECT count(*) FROM {table} WHERE role='r'").fetchone(),(1,))
            self.assertEqual(writer.execute("PRAGMA foreign_key_check").fetchall(),[])
