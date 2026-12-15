import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing

from persona_memory.app.role_catalog import _role_tables
from persona_memory.app.service import Service
from persona_memory.store import network


AT = "2026-12-04T04:00:00+00:00"


def graph_snapshot(db, role):
    nodes = [tuple(row) for row in db.execute(
        "SELECT * FROM memory_nodes WHERE role_id=? ORDER BY node_id", (role,))]
    links = [tuple(row) for row in db.execute(
        """SELECT l.* FROM memory_links l
           JOIN memory_nodes a ON a.node_id=l.src_id JOIN memory_nodes b ON b.node_id=l.dst_id
           WHERE a.role_id=? AND b.role_id=? ORDER BY src_id,dst_id,edge_code""", (role,role))]
    neighbors = network.neighbors_1hop(db, role, [r[2] for r in nodes], vis_codes=range(5), limit=50)
    return nodes, links, neighbors


def insert_test_link(db, src, dst):
    db.execute("""INSERT INTO memory_links(src_id,dst_id,vis_code,edge_code,created_at,updated_at)
                  VALUES(?,?,1,?,?,?)""", (src,dst,network.RELATES_TO,AT,AT))


class RoleManagement(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.db=self.root/"memory.sqlite3"
        self.open()

    def open(self):
        self.s=Service(self.db,self.root/"roles")
        self.addCleanup(self.s.close)

    def rpc(self,method,p,role="role-a",sid="settings-panel",origin="worker",error=None):
        ctx={"audience_context":"private","local_judgment":"ok","role_id":role,"session_id":sid,"turn_id":sid+"/turn","origin":origin}
        r=self.s.handle({"type":"request","contract":"1.0","request_id":"probe","method":method,"context":ctx,"payload":p})
        if error:
            self.assertEqual(r["error"]["code"],error);return
        self.assertTrue(r["ok"],r)
        return r["result"]

    def manage(self,action,**params):
        return self.rpc("role.manage",{"action":action,**params})

    def chat(self,role,sid,marker):
        p={"user_event_ref":sid+"/ask","user_text":marker,"recent_public":[]}
        self.rpc("turn.prepare",p,role,sid,"main")
        self.rpc("turn.append",{**p,"op_id":sid+"/append","assistant_event_ref":sid+"/answer",
                 "assistant_text":"记下了","completed_at":"2026-12-01T20:00:00+08:00"},role,sid,"main")

    def test_portable_backup_delete_and_restart_preserve_other_character(self):
        # 0.2.x public history already exists before the catalog is installed.
        self.chat("role-a","old-chat","砂杉角色独有记录")
        old=self.manage("list")
        roles=self.manage("create",revision=old["revision"],name="盐沙客")
        other=roles["active"]
        self.assertFalse(self.manage("bind",id=other,session="old-chat",has_history=True)["allowed"])
        self.assertFalse(self.manage("bind",id=other,session="unknown-legacy",has_history=True)["allowed"])
        self.assertTrue(self.manage("bind",id=other,session="own-new-chat",has_history=False)["allowed"])
        self.chat(other,"own-new-chat","盐沙客独有记录")
        with self.s.store._transaction(True) as db:
            for table in ("active_fts","archive_fts"):
                db.executemany(f"INSERT INTO {table} VALUES(?,?,?)",[("role-a","sample","砂杉全文"),
                                                                     (other,"sample","盐沙独有全文")])
        root=Path(roles["roles"][1]["path"])
        (root/"附件").mkdir()
        (root/"附件"/"野外记录.txt").write_text("盐沙客附件",encoding="utf8")
        config=self.root/"plugin-settings"/(other+".json")
        config.parent.mkdir(exist_ok=True);config.write_text("{}",encoding="utf8")
        backup=Path(self.manage("backup",id=other,revision=roles["revision"])["path"])
        self.assertTrue((backup/"roles"/"角色资料"/other/"附件"/"野外记录.txt").exists())
        with closing(sqlite3.connect(backup/"memory.sqlite3")) as copy:
            self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(copy.execute("SELECT DISTINCT role FROM versions").fetchall(),[(other,)])
            self.assertEqual(copy.execute("SELECT role,body FROM archive_fts").fetchall(),[(other,"盐沙独有全文")])
            self.assertEqual(copy.execute("SELECT active,legacy FROM pm_role_selection").fetchone(),(other,other))
        self.s.close();self.open()
        self.assertEqual(self.manage("list")["active"],other)
        roles=self.manage("switch",id="role-a",revision=roles["revision"])
        self.assertTrue(self.manage("bind",id="role-a",session="old-chat",has_history=True)["allowed"])
        warning=self.manage("warn",id=other,revision=roles["revision"])
        self.assertEqual(Path(warning["path"]),root)
        delete={"action":"delete","id":other,"token":warning["token"],"name":"盐沙客"}
        self.rpc("role.manage",{**delete,"name":"无法匹配"} ,error="denied")
        self.assertTrue(root.exists())
        with self.assertLogs(level="ERROR"), patch("persona_memory.app.role_catalog.shutil.rmtree",side_effect=PermissionError("folder in use")):
            self.rpc("role.manage",delete,error="unavailable")
        self.assertEqual(self.manage("list")["active"],"role-a")
        self.rpc("turn.prepare",{"user_event_ref":"x","user_text":"late output","recent_public":[]},other,"late","main",error="denied")
        result=self.rpc("role.manage",delete)
        self.assertEqual(self.rpc("role.manage",delete),result)
        self.assertEqual([r["id"] for r in result["roles"]],["role-a"])
        self.assertFalse(root.exists());self.assertFalse(config.exists())
        with closing(sqlite3.connect(self.db)) as current:
            self.assertFalse(current.execute("SELECT 1 FROM versions WHERE role=?",(other,)).fetchone())
            self.assertEqual(current.execute("SELECT role,body FROM active_fts").fetchall(),[("role-a","砂杉全文")])
            self.assertTrue(current.execute("SELECT 1 FROM versions WHERE role='role-a' AND value LIKE '%砂杉角色独有记录%'").fetchone())
        self.assertTrue(backup.exists())
        self.assertFalse(self.manage("bind",id="role-a",session="own-new-chat",has_history=True)["allowed"])
        # Start another DSH service with just the portable backup as its data directory.
        current_service=self.s
        with Service(backup/"memory.sqlite3", backup/"roles") as restored:
            self.s=restored
            try:
                state=self.manage("list")
                self.assertEqual([(r["id"],r["name"]) for r in state["roles"]],[(other,"盐沙客")])
                self.assertTrue(self.manage("bind",id=other,session="own-new-chat",has_history=True)["allowed"])
                with restored.store._transaction() as db:
                    self.assertTrue(db.execute("SELECT 1 FROM versions WHERE value LIKE '%盐沙客独有记录%'").fetchone())
                    self.assertFalse(db.execute("SELECT 1 FROM versions WHERE value LIKE '%砂杉角色独有记录%'").fetchone())
                self.assertEqual((backup/"plugin-settings"/(other+".json")).read_text("utf8"),"{}")
                self.assertEqual((Path(state["roles"][0]["path"])/"附件"/"野外记录.txt").read_text("utf8"),"盐沙客附件")
                self.chat(other,"chat-after-restore","恢复后产生的新记录")
            finally:
                self.s=current_service

    def test_stale_confirmation_name_and_final_character(self):
        state=self.manage("list")
        warning=self.manage("warn",id="role-a",revision=state["revision"])
        second=self.manage("create",name="另一个角色",revision=state["revision"])
        self.rpc("role.manage",{"action":"delete","id":"role-a","token":warning["token"],"name":"原有角色"},error="conflict")
        self.rpc("role.manage",{"action":"folder","id":"../../outside","revision":second["revision"]},error="not_found")
        for _ in range(2):
            state=self.manage("list");r=next(r for r in state["roles"] if r["id"]==state["active"])
            token=self.manage("warn",id=r["id"],revision=state["revision"])["token"]
            self.manage("delete",id=r["id"],name=r["name"],token=token)
        clean=self.manage("list")
        self.assertEqual(len(clean["roles"]),1)
        self.assertNotIn(clean["active"],["role-a",second["active"]])

    def make_graphs(self):
        state = self.manage("create", name="图谱角色", revision=self.manage("list")["revision"])
        other = state["active"]
        ids = {}
        with self.s.store._transaction(True) as db:
            # Interleave the roles and reuse memory IDs to check portable node IDs as well as ownership.
            for mid,area,status in (("plan","active","current"),("sibling","active","current"),
                                    ("prior","active","superseded"),("detail","archived","current")):
                for role in ("role-a",other):
                    ids[role,mid] = network.ensure_node(db,role,mid,area,status)
            for role in ("role-a",other):
                network.upsert_link(db,role,"plan","sibling",network.SAME_EPISODE,at=AT,weight=.91)
                network.upsert_link(db,role,"plan","prior",network.SUPERSEDES,at=AT,evidence_ref="change")
                network.upsert_link(db,role,"sibling","detail",network.ELABORATES,at=AT,weight=.63,
                                    boundary=1,flags=2,valid_from=AT,valid_to="2027-01-01T00:00:00Z")
                prior = {"kind":"event","memory_id":"prior","status":"superseded","body":"原安排",
                         "source":{"ref":"source-before-change"},"evidence_refs":["source-before-change"]}
                db.execute("INSERT INTO heads VALUES(?,'memories','prior',1,0)",(role,))
                db.execute("INSERT INTO versions VALUES(?,'memories','prior',1,1,?)",(role,json.dumps(prior)))
        return state, other, ids

    def test_portable_network_restore_and_append(self):
        state,other,_ = self.make_graphs()
        with self.s.store._transaction() as db:
            nodes,links,neighbors = graph_snapshot(db,other)
            self.assertEqual((len(nodes),len(links),len(neighbors)),(4,3,6))
            expected_source_ids = network.affected_ids(db,other,["source-before-change"])
            self.assertIn("prior",expected_source_ids)
        backup = Path(self.manage("backup",id=other,revision=state["revision"])["path"])
        with closing(sqlite3.connect(backup/"memory.sqlite3")) as copied:
            self.assertEqual(copied.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
            self.assertEqual(copied.execute("PRAGMA foreign_key_check").fetchall(),[])
            self.assertEqual(copied.execute("SELECT * FROM memory_nodes ORDER BY node_id").fetchall(),nodes)
            self.assertEqual(copied.execute("SELECT * FROM memory_links ORDER BY src_id,dst_id,edge_code").fetchall(),links)
        with Service(backup/"memory.sqlite3",backup/"roles") as restored, patch.object(self,"s",restored):
            self.assertEqual([row["id"] for row in self.manage("list")["roles"]],[other])
            with restored.store._transaction(True) as db:
                self.assertEqual(graph_snapshot(db,other),(nodes,links,neighbors))
                self.assertEqual(network.affected_ids(db,other,["source-before-change"]),expected_source_ids)
                highest = max(row[0] for row in nodes)
                self.assertGreaterEqual(db.execute("SELECT seq FROM sqlite_sequence WHERE name='memory_nodes'").fetchone()[0],highest)
                self.assertGreater(network.ensure_node(db,other,"follow-up","active","current"),highest)
                network.upsert_link(db,other,"follow-up","plan",network.ELABORATES,at=AT)
            with restored.store._transaction() as db:
                all_nodes,all_links,all_neighbors = graph_snapshot(db,other)
                self.assertEqual(all_nodes[:-1],nodes)
                self.assertTrue(set(links) < set(all_links))
                self.assertEqual([r for r in all_neighbors if "follow-up" not in (r["seed"],r["memory_id"])],neighbors)
                self.assertEqual(network.neighbors_1hop(db,other,["follow-up"])[0]["memory_id"],"plan")
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_portable_network_omits_foreign_endpoints(self):
        state,other,ids = self.make_graphs()
        with self.s.store._transaction(True) as db:
            nodes,links,_ = graph_snapshot(db,other)
            # Model legacy inconsistent rows within this test fixture, in both directions.
            insert_test_link(db,ids[other,"plan"],ids["role-a","detail"])
            insert_test_link(db,ids["role-a","plan"],ids[other,"detail"])
            self.assertEqual(db.execute("SELECT count(*) FROM memory_links").fetchone()[0],8)
        backup = Path(self.manage("backup",id=other,revision=state["revision"])["path"])
        with closing(sqlite3.connect(backup/"memory.sqlite3")) as copied:
            self.assertEqual(copied.execute("SELECT * FROM memory_nodes ORDER BY node_id").fetchall(),nodes)
            self.assertEqual(copied.execute("SELECT * FROM memory_links ORDER BY src_id,dst_id,edge_code").fetchall(),links)
            self.assertEqual(copied.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_network_delete_with_fk_enforcement_preserves_other_role(self):
        self.s.store._db.execute("PRAGMA foreign_keys=ON")
        state,other,ids = self.make_graphs()
        self.assertTrue(self.manage("bind",id=other,session="retired-chat",has_history=False)["allowed"])
        with self.s.store._transaction(True) as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0],1)
            original = graph_snapshot(db,"role-a")
            self.assertEqual(tuple(map(len,original)),(4,3,6))
            insert_test_link(db,ids[other,"plan"],ids["role-a","detail"])
            insert_test_link(db,ids["role-a","plan"],ids[other,"detail"])
        warning = self.manage("warn",id=other,revision=state["revision"])
        self.manage("delete",id=other,token=warning["token"],name=warning["name"])
        with self.s.store._transaction() as db:
            self.assertEqual(graph_snapshot(db,"role-a"),original)
            self.assertEqual(graph_snapshot(db,other),([],[],[]))
            self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM memory_links ORDER BY src_id,dst_id,edge_code")],original[1])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
            self.assertEqual(db.execute("SELECT owner_id FROM pm_chat_owners WHERE session='retired-chat'").fetchone()[0],other)
        self.assertFalse(self.manage("bind",id="role-a",session="retired-chat",has_history=True)["allowed"])

    def test_network_insert_fences_during_and_after_retirement(self):
        state,other,ids = self.make_graphs()
        warning = self.manage("warn",id=other,revision=state["revision"])
        confirm = {"id":other,"name":warning["name"],"token":warning["token"]}
        with self.assertLogs(level="ERROR"), patch("persona_memory.app.role_catalog.shutil.rmtree",side_effect=PermissionError("busy")):
            self.rpc("role.manage",{"action":"delete",**confirm},error="unavailable")
        # A separate normal connection sees the committed lifecycle state.
        with closing(sqlite3.connect(self.db,isolation_level=None)) as writer:
            writer.execute("PRAGMA foreign_keys=ON")
            fences = {row[0] for row in writer.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
            self.assertTrue({"pm_fence_"+table for table in
                             ("roles","operations","versions","host_events","memory_nodes","memory_links")} <= fences)
            def assert_state(expected):
                self.assertEqual(writer.execute("SELECT state FROM pm_characters WHERE id=?",(other,)).fetchone(),(expected,))
            def assert_rejects_node():
                with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                    writer.execute("INSERT INTO memory_nodes(role_id,memory_id) VALUES(?,?)",(other,"delayed"))
            assert_state("deleting")
            assert_rejects_node()
            for src,dst in ((ids[other,"plan"],ids["role-a","plan"]),(ids["role-a","plan"],ids[other,"plan"])):
                with self.subTest(src=src,dst=dst), self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                    insert_test_link(writer,src,dst)
            live = network.ensure_node(writer,"role-a","live-write","active","current")
            insert_test_link(writer,live,ids["role-a","plan"])
            self.assertEqual(network.neighbors_1hop(writer,"role-a",["live-write"])[0]["memory_id"],"plan")
            self.manage("delete",**confirm)
            assert_state("deleted")
            assert_rejects_node()
            self.assertEqual(writer.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_all_user_tables_have_role_partition_coverage(self):
        self.manage("list")
        with self.s.store._transaction() as db:
            # FTS shadow tables are tagged 'shadow' by table_list; the two virtual FTS tables are user data.
            user_tables = {row["name"] for row in db.execute("PRAGMA table_list")
                           if row["schema"]=="main" and row["type"] in ("table","virtual")
                           and not row["name"].startswith(("sqlite_","pm_"))}
            self.assertTrue({"active_fts","archive_fts","memory_nodes","memory_links"} <= user_tables)
            self.assertEqual(user_tables,set(_role_tables(db)) | {"memory_nodes","memory_links"})
