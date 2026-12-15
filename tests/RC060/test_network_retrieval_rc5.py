"""Phase B retrieval regressions at the store, RPC and public-material boundaries."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import test_fast_route_and_hot_memory as fixtures
from test_phase_b_foundation import historical_db
from persona_memory.app import hot_memory, speech_recall
from persona_memory.app.common import change, stable_id
from persona_memory.app.role_catalog import RoleCatalog
from persona_memory.app.service import Service
from persona_memory.retrieval.query import build_query, prefetchable
from persona_memory.retrieval.relevance import blend_neighbors, fuse
from persona_memory.retrieval.selection import select
from persona_memory.store import network
from persona_memory.store.api import Store
from persona_memory.store.downgrade import downgrade_database


class PublicRetrieval(unittest.TestCase):
    open_service = fixtures.FastMemoryTests.open_service
    rpc = fixtures.FastMemoryTests.rpc
    prepare = fixtures.FastMemoryTests.prepare
    finish = fixtures.FastMemoryTests.finish
    def memory(self, mid, body=None, **fields):
        fields.setdefault("score", {"raw":75, "tier":"P1", "current":True})
        fixtures.FastMemoryTests.memory(self, mid, body, **fields)

    def setUp(self):
        fixtures.FastMemoryTests.setUp(self)
        self.fg.retrieval_arm = self.bg.retrieval_arm = "fts5"

    def write(self, changes, links=()):
        store = self.bg.store
        epoch = store.current_epoch(self.worker)
        return store.commit(self.worker, dict(op_id=f"rc5-{epoch}", expected_epoch=epoch,
                            changes=changes, network_links=list(links)))

    def flag(self, key, **values):
        return change("feedback", stable_id("feedback", self.ctx["user_id"], key),
                      dict(user_id=self.ctx["user_id"], target=key, **values))

    def test_calendar_queries_and_exact_speech(self):
        for q, day in [("同事明天什么时候出差？","05"), ("明天几点体检？","05"), ("我同事周三去哪？","02"),
                       ("下周三几点出发？","09"), ("2026-12-11什么时候开会？","11"), ("后天什么时候动身？","06"),
                       ("我明天有哪些自己要办的事？","05"), ("今天有啥个人要处理的事情？","04"),
                       ("有什么明天要做的安排？","05")]:
            with self.subTest(q=q):
                spec = build_query(q, {"at":self.now})
                self.assertTrue(all(spec.get(k) for k in ("natural_recall","working_plan_query","prefetch_eligible")))
                self.assertIsNone(spec["asked_key"])
                self.assertEqual(spec["time_window"]["from_inclusive"][:10], "2026-12-"+day)
        for q in ("上次去清和桥面馆是哪一天？","上次去清和桥面馆是什么时候？"):
            spec = build_query(q, {"at":self.now})
            self.assertEqual(spec["asked_key"],"event_date")
            self.assertFalse(prefetchable(spec))
        text = "我什么时候说过银杏书签？"
        self.assertFalse(build_query(text, {"at":self.now}).get("working_plan_query"))
        self.assertTrue(speech_recall.speech_question({"text":text,"at":self.now}, self.ctx))

    def test_named_legacy_plan_and_event_vs_private_agenda(self):
        rows = [("a","我同事明天早上八点去出差","third_party","我同事","plan"),
                ("b","我的搭档明天下午去展馆","third_party","我的搭档",None),
                ("c","我明天下午两点去验收公寓","user",None,"plan"),
                ("d","也许同事明天去车站","uncertain","同事","plan"),
                ("e","我后天去剧院","user",None,"plan")]
        for key,body,owner,name,entry in rows:
            fields = dict(kind="event",event_date="2026-12-06" if key=="e" else "2026-12-05",
                          owner_role=owner,owner_name=name)
            if entry: fields.update(entry_role=entry,plan_state="active")
            self.memory(key, body, **fields)
        for index,(q,expected) in enumerate([("同事明天什么时候出差？","早上八点"), ("我同事明天去哪？","早上八点"),
                           ("搭档明天去哪？","展馆"), ("我明天有什么安排？","验收公寓"), ("我明天有哪些自己要办的事？","验收公寓")]):
            with self.subTest(q=q):
                _,result = self.prepare(f"q-{index}", q, session_id=f"fresh-{index}")
                text = json.dumps(result["public_items"],ensure_ascii=False)
                self.assertIn(expected,text)
                for excluded in {"早上八点","展馆","验收公寓","车站","剧院"}-{expected}:
                    self.assertNotIn(excluded,text)
        self.assertEqual({m["memory_id"] for m in self.fg.store.active_plans(self.ctx,self.now)}, {"c","e"})

    def test_every_graph_vertex_is_checked_before_expansion(self):
        for key in ("A","C","B","revoked","foreign","expired"):
            owner = {"user_id":"other","session_id":"other"} if key=="foreign" else None
            self.memory(key, owner=owner, **({"expires_at":"2026-12-01"} if key=="expired" else {}))
        self.write([change("memories","revoked",dict(self.fg.store.records(self.ctx,"memories")["revoked"],status="revoked"))])
        links = [dict(src_mid=a,dst_mid=b,edge_type=network.RELATES_TO,weight=.8)
                 for via in ("B","revoked","foreign","expired") for a,b in (("A",via),(via,"C"))]
        self.write([],links)
        def paths(seed):
            return {h["memory_id"]:h for h in self.fg.store.visible_neighbors(self.ctx,[seed],limit=6,max_hops=2)}
        self.assertEqual(paths("A")["C"]["hop"],2)
        self.assertAlmostEqual(paths("A")["C"]["weight"],.8*.8*.7)
        self.write([self.flag("source-B",mute=True)])
        self.assertEqual(paths("A"),{})
        # Stale or foreign VIS_ACTIVE rows must still fail the dynamic checks.
        with self.bg.store._transaction(True) as db: db.execute("UPDATE memory_links SET vis_code=1")
        for seed in ("A","B","revoked","foreign","expired"):
            self.assertFalse(paths(seed),seed)
        self.assertEqual(paths("C"),{})

    def test_profile_revoked_source_is_a_wall_and_epoch_cache_is_scoped(self):
        for key in ("A","B","C"): self.memory(key)
        self.write([], [dict(src_mid=a,dst_mid=b,edge_type=network.RELATES_TO) for a,b in (("A","B"),("B","C"))])
        a = self.fg.store
        empty = a.hidden_targets(self.ctx)
        with patch.object(network,"affected_ids",side_effect=AssertionError("cache rescan")):
            self.assertIs(a.hidden_targets(self.ctx),empty)
        self.write([self.flag("source-B",wrong=True)])
        self.assertLessEqual({"B","source-B"},a.hidden_targets(self.ctx))
        self.assertFalse(a.hidden_targets(dict(self.ctx,user_id="other")))
        self.write([self.flag("source-B",wrong=False)])
        self.assertEqual([h["hop"] for h in a.visible_neighbors(self.ctx,["A"],max_hops=2)],[1,2])
        self.write([change("profiles","current",{"revoked_refs":["source-B"]})])
        self.assertLessEqual({"B","source-B"},a.hidden_targets(self.ctx))
        self.assertEqual(a.visible_neighbors(self.ctx,["A"],max_hops=2),[])

    def test_cross_connection_feedback_and_persona_actions_clear_hot_material(self):
        self.memory("书签","我的银杏书签在藤编盒。",importance=1)
        hot_memory.refresh_snapshot(self.bg,self.worker)
        def check_routes(label, present, forbidden=()):
            for route,query in (("fast","早安"),("slow","我之前把银杏书签收在哪里？")):
                _,result = self.prepare(label+route,query,session_id=label+route)
                self.assertEqual(result["route"],route)
                materials = json.dumps([result["hot_memory"]["top_memories"],result["public_items"]],ensure_ascii=False)
                if present:self.assertIn(present,materials)
                for term in forbidden:self.assertNotIn(term,materials)
        for field in ("mute","wrong"):
            self.write([self.flag("source-书签",**{field:True})])
            check_routes(field,None,["藤编盒"])
            self.write([self.flag("source-书签",**{field:False})])
            check_routes("restore-"+field,"藤编盒")
        store = self.bg.store
        before = store.records(self.ctx,"memories")["书签"]
        self.write([change("memories","书签",{**before,"storage":"archived"})])
        check_routes("after-archive",None,["藤编盒"])
        self.write([change("memories","书签",{**before,"storage":"active","last_manual_restore_at":self.now})])
        check_routes("after-restore","藤编盒")
        action_ctx,_ = self.prepare("edit","请更正银杏书签的记录。我的银杏书签在青色抽屉。")
        result = self.rpc(self.fg,"memory.action",action_ctx,op_id="correct-card",user_event_ref="edit",
                 action="correct",target_hint="银杏书签",value="我的银杏书签在青色抽屉。")
        self.assertEqual(result["state"],"ready")
        self.finish(action_ctx,"请更正银杏书签的记录。我的银杏书签在青色抽屉。")
        check_routes("after-edit","青色抽屉",["藤编盒"])
        action_ctx,_ = self.prepare("remove","请撤回「我的银杏书签在青色抽屉」这条记录。")
        result = self.rpc(self.fg,"memory.action",action_ctx,op_id="revoke-card",user_event_ref="remove",
                 action="revoke",target_hint="银杏书签")
        self.assertEqual(result["state"],"ready")
        check_routes("after-revoke",None,["青色抽屉","藤编盒"])


class NetworkMigration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.db=self.folder/"migration.sqlite3"

    def test_cascade_v7_preserves_every_edge_and_v6_removes_network(self):
        historical_db(self.db,8)
        with closing(sqlite3.connect(self.db)) as db,db:
            for m in ("A","B","C"):network.ensure_node(db,"r",m,"active","current")
            for a,b in (("A","B"),("C","A")):network.upsert_link(db,"r",a,b,network.RELATES_TO,at=fixtures.NOW)
            edges=db.execute("SELECT * FROM memory_links ORDER BY 1,2").fetchall()
        for dest in (6,7):
            downgrade_database(self.db,self.folder/f"from8-{dest}.db",dest)
        store=Store(self.db)
        try:
            db=store._db
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0],1)
            self.assertEqual([r[6] for r in db.execute("PRAGMA foreign_key_list(memory_links)")],["CASCADE"]*2)
            self.assertEqual([tuple(r) for r in db.execute("SELECT * FROM memory_links ORDER BY 1,2")],edges)
            for dest in (6,7):
                output=self.folder/f"from9-{dest}.db"
                downgrade_database(self.db,output,dest)
                with closing(sqlite3.connect(output)) as copy:
                    self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0],"ok")
                    self.assertEqual(copy.execute("PRAGMA foreign_key_check").fetchall(),[])
                    tables={r[0] for r in copy.execute("select name from sqlite_master where type='table'")}
                    self.assertNotIn("hot_memory_snapshots",tables)
                    if dest==7:
                        self.assertEqual(copy.execute("SELECT * FROM memory_links ORDER BY 1,2").fetchall(),edges)
                        self.assertEqual({r[6] for r in copy.execute("PRAGMA foreign_key_list(memory_links)")},{"NO ACTION"})
                    else:self.assertTrue({"memory_nodes","memory_links"}.isdisjoint(tables))
            db.execute("DELETE FROM memory_nodes WHERE memory_id='A'")
            self.assertEqual(db.execute("SELECT count(*) FROM memory_links").fetchone()[0],0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
        finally:store.close()

    def test_orphan_rolls_back_and_existing_catalog_fence_survives(self):
        historical_db(self.db,8)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("INSERT INTO memory_links VALUES(70,80,1,1,.8,NULL,NULL,NULL,'old','old')")
        with self.assertRaisesRegex(Exception,"缺失端点"):Store(self.db)
        with closing(sqlite3.connect(self.db)) as db,db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],8)
            self.assertEqual(db.execute("SELECT count(*) FROM memory_links").fetchone()[0],1)
            db.execute("DELETE FROM memory_links")
            db.execute("CREATE TABLE pm_characters(id TEXT PRIMARY KEY,state TEXT)")
            db.execute("INSERT INTO pm_characters VALUES('r','deleted')")
        store=Store(self.db)
        try:
            db=store._db
            for key in ("A","B"):network.ensure_node(db,"r",key,"active","current")
            with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                network.upsert_link(db,"r","A","B",network.RELATES_TO,at=fixtures.NOW)
        finally:store.close()

    def test_v6_with_catalog_immediately_fences_new_network(self):
        historical_db(self.db,6)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("CREATE TABLE pm_characters(id TEXT PRIMARY KEY,state TEXT)")
            db.execute("INSERT INTO pm_characters VALUES('r','deleted')")
        store=Store(self.db)
        try:
            db=store._db
            for key in ("A","B"):network.ensure_node(db,"r",key,"active","current")
            with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                network.upsert_link(db,"r","A","B",network.RELATES_TO,at=fixtures.NOW)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
        finally:store.close()

    def test_role_backup_delete_with_cascading_keys(self):
        historical_db(self.db,6)
        with Service(self.db,self.folder/"workspace",clock=lambda:fixtures.NOW) as svc:
            cat=RoleCatalog(svc,"r")
            state=cat.call({"action":"list"})
            state=cat.call(dict(action="create",name="新角色",revision=state["revision"]))
            role=state["active"];db=svc.store._db
            for key in ("a","b"):network.ensure_node(db,role,key,"active","current")
            network.upsert_link(db,role,"a","b",network.RELATES_TO,at=fixtures.NOW)
            backup=cat.call(dict(action="backup",id=role,revision=state["revision"]))
            with closing(sqlite3.connect(Path(backup["path"])/"memory.sqlite3")) as copy:
                self.assertEqual(copy.execute("SELECT count(*) FROM memory_links").fetchone()[0],1)
                self.assertEqual(copy.execute("PRAGMA foreign_key_check").fetchall(),[])
            warning=cat.call(dict(action="warn",id=role,revision=state["revision"]))
            cat.call(dict(action="delete",id=role,name=warning["name"],token=warning["token"]))
            self.assertEqual(db.execute("SELECT count(*) FROM memory_nodes WHERE role_id=?",(role,)).fetchone()[0],0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])


class DiverseMaterial(unittest.TestCase):
    def row(self, key, body, **fields):
        memory=dict(memory_id=key,revision=1,role_id="r",body=body,kind="fact",status="current",storage="active",
                    source={"ref":"src-"+key,"speaker":"user"},evidence_refs=["src-"+key],speaker="user",
                    first_user_evidence_at=fixtures.NOW,importance=.5)
        memory.update(fields)
        return dict(memory=memory,score={"raw":75,"tier":"P1","current":True},bm25=1.0)

    def pack(self, rows, hits, *, vectors=None, limit=3):
        spec=dict(natural_recall=True, intent="exact", query_text="银杏书签收在哪里", keywords=["银杏书签"])
        options=dict(at=fixtures.NOW,role_id="r",phase="tool",mode="main",hybrid_hits=hits,document_vectors=vectors or {})
        result=select(spec,rows,[],[],dict(max_items=limit,max_tokens=600),options)
        self.assertLessEqual(result["token_count"],600)
        return [r["memory_id"] for r in result["seen_updates"]]

    def test_redundancy_and_tie_breaks_in_both_vector_spaces(self):
        rows=[self.row(k,t) for k,t in [("a","银杏书签在青色抽屉里"),("b","银杏书签在青色抽屉里。"),
              ("c","银杏书签在青色抽屉里面"),("d","银杏书签折断时可以用薄纸接好")]]
        hits={r["memory"]["memory_id"]:{"rrf":1-.005*i} for i,r in enumerate(rows)}
        for vec in ({},{"a":(1.,0.),"b":(1.,0.),"c":(1.,0.),"d":(0.,1.)}):
            self.assertEqual(self.pack(rows,hits,vectors=vec,limit=2),["a","d"])
            self.assertEqual(self.pack(list(reversed(rows)),hits,vectors=vec,limit=2),["a","d"])

    def test_similar_embeddings_with_distinct_evidenced_details_keep_their_rank(self):
        prefix="我给图书馆做书签的时候喜欢"
        rows=[self.row(k,prefix+body) for k,body in [("a","把丝带固定在背面"),("b","先压平干花"),("c","用蜡纸包住边缘")]]
        vectors={"a":(1.,0.),"b":(.94,.3412),"c":(.82,-.5724)}
        hits={key:{"rrf":value} for key,value in (("a",1.),("b",.995),("c",.98))}
        self.assertEqual(self.pack(rows,hits,vectors=vectors,limit=2),["a","b"])

    def test_only_relevant_protected_seats_fit_budget(self):
        for attr in (dict(high_risk=True),dict(kind="agreement",agreement_mode="ordinary"),
                     dict(entry_role="plan",plan_state="active",owner_role="user",event_date="2026-12-05"),
                     dict(action_history=[dict(action="correct",at=fixtures.NOW)])):
            rows=[self.row(k,"材料"+k) for k in "abc"]
            rows.extend([self.row("x","银杏书签的注意事项",**attr),self.row("z","没有关联的高危噪声",high_risk=True)])
            hits={k:{"rrf":v} for k,v in zip("abcx",(1,.9,.8,.5))}
            self.assertEqual(self.pack(rows,hits,limit=2),["a","x"])
            rows[3]["memory"]["body"]="很长的内容"*500
            self.assertNotIn("z",self.pack(rows,hits))

    def test_graph_and_recency_cannot_manufacture_a_hit(self):
        rows=[self.row("a","银杏书签在青色抽屉里"),self.row("b","银杏书签可以修补"),
              self.row("c","银杏书签的尺寸"),self.row("x","梨花开了",high_risk=True)]
        for r,v in zip(rows,(10,.6,.6,0)):r["bm25"]=v
        links=[dict(memory_id=k,hop=h,weight=w,seed="a") for k,h,w in [("b",1,.9),("c",2,.56),("x",1,1.)]]
        spec=dict(natural_recall=True,intent="exact",query_text="银杏书签")
        hits=fuse(spec,rows,{},"disabled")
        self.assertEqual(set(hits),{"a"})
        blend_neighbors(spec,rows,{},"disabled",hits,links,fixtures.NOW)
        self.assertEqual(set(hits),{"a","b","c"})
        self.assertGreater(hits["a"]["rrf"],hits["b"]["rrf"])
        self.assertGreater(hits["b"]["rrf"],hits["c"]["rrf"])
