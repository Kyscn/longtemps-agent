"""True v11/WAL fixture, service envelope and loopback HTTP integration."""
import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import asdict
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from persona_memory.app.service import Service
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.migrate_v1 import migrate_db, rollback_db, sha
from test_m3a_boundaries import fact, evidence


def populate(db):
    scripts = Path(__file__).resolve().parents[2] / "persona_memory/store/migrations"
    for sql in sorted(scripts.glob("*.sql"))[:11]:
        db.executescript(sql.read_text("utf8"))
    db.execute("PRAGMA user_version=11")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")
    def record(role, collection, key, value):
        db.execute("INSERT INTO heads VALUES(?,?,?,1,0)",(role,collection,key))
        db.execute("INSERT INTO versions VALUES(?,?,?,1,1,?)",(role,collection,key,json.dumps(value,ensure_ascii=False)))
    for role in ("roleA","roleB"):
        db.execute("INSERT INTO roles VALUES(?,1)",(role,))
        cards = [("fact","我去过🏞河口",{}), ("promise","以后问候前先轻声敲门",dict(kind="agreement",agreement_mode="standing")),
                 ("old","我去过旧港",dict(status="superseded")), ("mute","我去过静湾",{}),
                 ("revoke","我去过寒岛",dict(status="revoked")), ("red","我去过远礁",dict(graylist={"state":"red"})),
                 ("feedback","我去过石窟",{}),("private","我去过私园",{})]
        for i,(key,words,card) in enumerate(cards):
            ref="user-"+key
            row=dict(session_id="room",origin="main",completed=True,user_event_ref=ref,user_text=words,
                     assistant_event_ref="assistant-"+key,assistant_text="收到。",at=100+i,completed_at=100+i,
                     care_source=key=="private")
            record(role,"turns",key,row)
            record(role,"evidence",ref,dict(session_id="room",origin="main",ref=ref,text=words,speaker="user",at=100+i))
            record(role,"memories",key,dict(kind="fact",body=words,evidence_refs=[ref],owner_role="user") | card)
        record(role,"memories","summary",dict(body="经过编辑的改写",evidence_refs=["user-fact"]))
        record(role,"mutes","mute-action",dict(target_key="mute",active=True))
        record(role,"feedback","feedback-action",dict(target="user-feedback",mute=True))
        record(role,"attachments","photo",dict(media_id="attachment-7",caption="图片文字"))
        db.execute("INSERT INTO private_regression_cases VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (role,"case","local","room","t","m","active","unknown","100","100","{}"))
    db.commit()


def v1_rows(db):
    names=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'v2_%' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {n:sorted(db.execute('SELECT * FROM "'+n+'"').fetchall(),key=repr) for n in names}


class Interfaces(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"synthetic.sqlite3"

    def test_migration_wal_all_tables_idempotence_rollback(self):
        folder=self.root/"backups"
        with closing(sqlite3.connect(self.path)) as fixture:
            populate(fixture)
            before=v1_rows(fixture)
            self.assertGreater(Path(str(self.path)+"-wal").stat().st_size,0)
            dry=migrate_db(self.path,folder,dry_run=True)
            self.assertEqual(dry["source_version"],11)
            self.assertFalse(folder.exists())
            self.assertEqual(before,v1_rows(fixture))
            first=migrate_db(self.path,folder)
        self.assertEqual(first["roles"],["roleA","roleB"])
        self.assertEqual(first["added"]["v2_raw_spans"],32)
        self.assertEqual(first["added"]["v2_bitemporal_events"],14)
        self.assertEqual({(r["role"],r["key"]) for r in first["ungrounded_legacy_cards"]},
                         {(r,k) for r in ("roleA","roleB") for k in ("private","summary")})
        def views():
            with LedgerStore(self.path) as ledger, ledger._transaction() as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
                for role in first["roles"]:
                    rows=db.execute("SELECT full_text,session_id,speaker,created_at,auth_status FROM v2_raw_spans WHERE role=? AND turn_id=?",(role,"legacy:user-fact")).fetchone()
                    self.assertEqual(tuple(rows),("我去过🏞河口","room","user",100,"allowed"))
                    self.assertEqual(db.execute("SELECT auth_status FROM v2_raw_spans WHERE role=? AND turn_id='legacy:user-private'",(role,)).fetchone()[0],"denied")
                    frame=ReadFrame(db,role,1000,1000,audience_context="private",local_judgment="ok")
                    self.assertEqual([r["entity_key"] for r in frame.directives],["promise"])
                    self.assertEqual([e.entity_key for e in frame.current()],["fact"])
            with LedgerStore(self.path) as ledger:
                snap=ledger.read_snapshot("roleA",1000,1000,audience_context="private",local_judgment="ok")
                graph=ledger.project_star_graph("roleA",1000,1000,audience_context="private",local_judgment="ok")
                cue=StageManager(ledger).prepare("roleA","还记得吗？",1000,1000,session_id="room",audience_context="private",local_judgment="ok")
                for word in ("静湾","寒岛","远礁","私园","石窟","旧港"):
                    self.assertNotIn(word,repr((snap,graph,cue)))
                return dict(snapshot=hashlib.sha256(json.dumps(asdict(snap),sort_keys=True).encode()).hexdigest(),
                            graph=graph.watermark)
        hashes=views()
        again=migrate_db(self.path,folder)
        self.assertFalse(any(again["added"].values()))
        after_hashes=views()
        self.assertEqual(hashes,after_hashes)
        with closing(sqlite3.connect(self.path)) as db:self.assertEqual(before,v1_rows(db))
        restored=rollback_db(folder/"backup_manifest.json")
        self.assertEqual(first["backup_sha256"],restored["sha256"])
        self.assertEqual(restored["sha256"],sha(self.path))
        for ext in ("-wal","-shm"):self.assertFalse(Path(str(self.path)+ext).exists())
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],11)
            self.assertEqual(before,v1_rows(db))
        other=self.root/"restore.sqlite3"
        for suffix in ("-shm","-wal"):Path(str(other)+suffix).write_bytes(b"orphan")
        self.assertEqual(rollback_db(folder/"backup_manifest.json",other)["sha256"],restored["sha256"])
        for suffix in ("-shm","-wal"):self.assertFalse(Path(str(other)+suffix).exists())
        evidence("migration",dict(source_sha256=first["source_sha256"],backup_sha256=first["backup_sha256"],
            restored_sha256=restored["sha256"],source_version=11,upgraded=13,restored=11,roles=first["roles"],
            preserved_v1_table_count=len(before),v1_row_counts={k:len(v) for k,v in before.items()},
            first_added=first["added"],rerun_added=again["added"],before_retry=hashes,after_retry=after_hashes,
            ungrounded_legacy_cards=first["ungrounded_legacy_cards"],wal_integrated=True))

    def test_corrupt_backup_rejected_before_replace(self):
        with closing(sqlite3.connect(self.path)) as fixture:populate(fixture)
        run=migrate_db(self.path,self.root/"backups")
        manifest=json.loads(Path(run["manifest_path"]).read_text("utf8"))
        with Path(manifest["backup"]).open("ab") as f:f.write(b"altered")
        before=sha(self.path)
        with self.assertRaises(ValueError):rollback_db(run["manifest_path"])
        self.assertEqual(sha(self.path),before)

    def test_rpc_origins_idempotence_privacy_and_borrow(self):
        with Service(self.path,self.root/"work") as service:
            role="r"
            def call(method,p,origin="main"):
                return service.handle(dict(type="request",contract="1.0",request_id="id",method="ledger."+method,
                    context=dict(role_id=role,session_id="room",origin=origin,turn_id="t",audience_context="private",local_judgment="ok"),payload=p))
            with LedgerStore.from_store(service.store) as borrowed:self.assertIs(borrowed.store,service.store)
            word="我去过瓦市"
            ingest=dict(op_id="write",turn_id="p",text=word,claims=[asdict(fact(word,"瓦市"))],created_at=100)
            ext=dict(op_id="web",turn_id="e",source_domain="tool_output",text="外部工具的内容")
            forget=dict(op_id="erase",entity_key="瓦市")
            requests=[("star_graph",{},"worker"),("prepare_cue",{"text":"我去哪了？"},"main"),
                      ("ingest_turn",ingest,"main"),("record_external_tool",ext,"main"),("forget_entity",forget,"main")]
            for name,body,allowed in requests:
                for origin in {"main","worker","egg"}-{allowed}:
                    self.assertEqual(call(name,body,origin)["error"]["code"],"denied")
            self.assertFalse(call("record_external_tool",ext|{"speaker":"user"})["ok"])
            self.assertFalse(call("record_external_tool",ext|{"source_domain":"personal"})["ok"])
            self.assertFalse(call("ingest_turn",ingest|{"auth_status":"denied"})["ok"])
            self.assertEqual(call("ingest_turn",dict(op_id="skip",text="这段别记，秘密绰号"))["result"],
                            dict(recorded=False,diverted=True))
            for name,data in (("ingest_turn",ingest),("record_external_tool",ext)):
                out=call(name,data)
                self.assertTrue(out["result"]["recorded"])
                self.assertEqual(out,call(name,data))
                self.assertFalse(call(name,data|{"text":"其他内容"})["ok"])
            graph=call("star_graph",{"read_cap":1000},"worker")["result"]
            self.assertEqual(graph["read_cap"],128)
            self.assertIn(word,repr(graph))
            self.assertNotIn(ext["text"],repr(graph))
            n=service.store._db.total_changes
            cue=call("prepare_cue",dict(text="我去过哪里？",slot_key="trip.visit"))["result"]
            self.assertFalse(cue["zoom_used"])
            self.assertEqual(service.store._db.total_changes,n)
            self.assertEqual(call("forget_entity",forget)["result"]["affected_turns"],1)
            self.assertFalse(call("star_graph",{},"worker")["result"]["nodes"])
            self.assertNotIn("秘密绰号"," ".join(service.store._db.iterdump()))
        evidence("rpc",dict(methods=5,denied_origin_combinations=10,no_collect_persisted=0,borrowed_connection=True,read_only_changes=0))

    def test_http_real_snapshot_governed_graph(self):
        from visualizer import server
        root="/api/v2/star-graph"
        with LedgerStore(self.path) as ledger:
            for i,name in enumerate(("紫舟","白帆","红槐","青叶")):
                q="我到过"+name
                ledger.ingest_span("reader",RawSpanInput(f"t{i}","room",q,101+i,"write"+str(i)),[fact(q,name)],audience_context="private",local_judgment="ok")
            for i in range(10):
                ledger.ingest_external_span("reader",RawSpanInput("external"+str(i),"ext",f"网页独白{i}",120+i,"e"+str(i),"external","external_web"),audience_context="private",local_judgment="ok")
            ledger.ingest_external_span("reader",RawSpanInput("tool","ext","工具回显",150,"tool","external","tool_output"),audience_context="private",local_judgment="ok")
            ledger.record_decision("reader","DISABLE","t1",160,op_id="off")
            ledger.record_decision("reader","TOMBSTONE_DELETE","t2",161,op_id="del")
            ledger.record_decision("reader","SILENT_SCOPE","t3",162,op_id="silence")
            with patch.dict("os.environ", LONGTEMPS_VISUALIZER_AUDIENCE="private"), patch.object(server,"_EXPLICIT_DB_PATH",self.path), patch.object(server,"CACHE_DIR",self.root/"cache"),patch.object(server,"_REAL_STATE",dict(ready=False)):
                http=ThreadingHTTPServer(("127.0.0.1",0),server.WidgetHandler)
                thread=threading.Thread(target=http.serve_forever)
                thread.start()
                try:
                    client=build_opener(ProxyHandler({}))
                    def get(path):
                        with client.open(f"http://127.0.0.1:{http.server_port}"+path,timeout=10) as response:
                            self.assertEqual(response.headers["Cache-Control"],"no-store")
                            return json.load(response)
                    with patch.dict("os.environ", LONGTEMPS_VISUALIZER_AUDIENCE=""):
                        from urllib.error import HTTPError
                        with self.assertRaises(HTTPError) as ex:
                            get(root+"?audience_context=private")
                        ex.exception.close()
                        self.assertEqual(ex.exception.code,403)
                    visible=get(root+"?role=reader&cap=999")
                    self.assertEqual(visible["read_cap"],128)
                    self.assertEqual(visible["stats"]["event_nodes"],1)
                    self.assertIn("紫舟",repr(visible))
                    for label in ("白帆","红槐","青叶","网页独白","工具回显"):
                        self.assertNotIn(label,repr(visible))
                    self.assertFalse({"turn_id","session_id"} & {n["kind"] for n in visible["nodes"]})
                    self.assertEqual(get(root+"?cap=-3&refresh=1")["stats"]["nodes"],1)
                    self.assertTrue(get(root+"?role=empty")["empty_notice"])
                    self.assertEqual(get(root+"?source=demo")["source"],"demo")
                    self.assertEqual(get("/api/meta")["v2_star_graph_endpoint"],root)
                    old=self.root/"old.sqlite3"
                    with closing(sqlite3.connect(old)) as legacy:populate(legacy)
                    with patch.dict("os.environ", LONGTEMPS_VISUALIZER_AUDIENCE="private"), patch.object(server,"_EXPLICIT_DB_PATH",old):
                        empty=get(root+"?refresh=1")
                        self.assertFalse(empty["nodes"] or empty["links"])
                        self.assertTrue(empty["empty_notice"])
                    with closing(sqlite3.connect(old)) as legacy:
                        self.assertEqual(legacy.execute("PRAGMA user_version").fetchone()[0],11)
                    for path,status in ((root+"?cap=x",400),(root+"?bad=1",400),(root+"?cap=1&cap=2",400),("/api/v2/unknown",404)):
                        with self.assertRaises(HTTPError) as err:get(path)
                        self.assertEqual(err.exception.code,status)
                        err.exception.close()
                finally:
                    http.shutdown()
                    http.server_close()
                    thread.join(5)
                self.assertFalse(thread.is_alive())
        evidence("http",dict(endpoint=root,normal=200,web_tested=10,tool_tested=1,hidden_turns=3,visible_events=1,
            invalid_statuses=[400,400,400,404],cap_limits=[1,128],cache_control="no-store",source_v11_remained_v11=True,server_closed=True))
