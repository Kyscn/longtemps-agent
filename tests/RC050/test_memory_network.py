import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from persona_memory.app.common import change
from persona_memory.store.api import open_store
from persona_memory.store import network as net

NOW = "2026-12-04T07:45:00+08:00"
CTX = dict(role_id="r", user_id="u", session_id="worker", turn_id="turn", origin="worker", at=NOW)

def memory(i):
    return dict(role_id="r", memory_id=str(i), kind="fact", body="原始值"+str(i),
                storage="archived" if i % 3 == 2 else "active", status="current",
                source_user="u", source={"ref":"ref"+str(i),"user_id":"u"}, evidence_refs=["ref"+str(i)])

class NetworkTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"synthetic.sqlite3"
        self.store=open_store(str(self.path))
        self.addCleanup(lambda:self.store.close())
        self.epoch=0

    def commit(self, changes, links=()):
        self.epoch+=1
        return self.store.commit(CTX,dict(op_id="op"+str(self.epoch),expected_epoch=self.epoch-1,
                                          changes=changes,network_links=list(links)))

    def seed(self,n=3):
        self.commit([change("memories",str(i),memory(i)) for i in range(n)])

    def test_v6_migrates_54_without_touching_heads_or_indexed_documents(self):
        self.seed(54)
        db=self.store._db
        from persona_memory.retrieval.vector import embedding_text
        cache = [("fixture","cache",1,1,"r",str(i),1,hashlib.sha256(memory(i)["body"].encode()).hexdigest(),b"\0\0\x80?") for i in range(54)]
        db.executemany("INSERT INTO memory_vectors VALUES (?,?,?,?,?,?,?,?,?)",cache)
        def data(db):
            return [db.execute("SELECT * FROM "+table+" ORDER BY 1,2,3").fetchall()
                    for table in ("heads","versions","active_docs","archive_docs","memory_vectors")]
        before=data(db)
        db.execute("DROP TABLE memory_links")
        db.execute("DROP TABLE memory_nodes")
        db.execute("PRAGMA user_version=6")
        self.store.close()
        self.store=open_store(str(self.path))
        db=self.store._db
        self.assertEqual(11,db.execute("PRAGMA user_version").fetchone()[0])
        self.assertEqual(before,data(db))
        for i in range(54):
            key=hashlib.sha256(embedding_text(memory(i)).encode()).hexdigest()
            self.assertEqual((cache[i][-1],),tuple(db.execute("SELECT embedding FROM memory_vectors WHERE memory_id=? AND revision=1 AND text_sha256=?",(str(i),key)).fetchone()))
        nodes=db.execute("SELECT memory_id,net_zone,status FROM memory_nodes").fetchall()
        self.assertEqual({(str(i),2 if i%3==2 else 1,"current") for i in range(54)},set(map(tuple,nodes)))
        self.store.close()
        self.store=open_store(str(self.path))
        self.assertEqual(54,self.store._db.execute("SELECT count(*) FROM memory_nodes").fetchone()[0])

    def test_covering_indexes_for_real_bidirectional_walk(self):
        self.seed()
        self.commit([], [dict(src_mid="0",dst_mid="1",edge_type=net.ELABORATES,evidence_ref="ref0")])
        db=self.store._db
        reads=[]
        db.set_trace_callback(reads.append)
        hops=net.neighbors_1hop(db,"r",["0","1"])
        db.set_trace_callback(None)
        self.assertEqual({"补充细化","得到补充"},{h["relation"] for h in hops})
        walks=[q for q in reads if "FROM memory_links l JOIN" in q]
        self.assertEqual(4,len(walks))
        for q in walks:
            plan=" ".join(r[-1] for r in db.execute("EXPLAIN QUERY PLAN "+q))
            self.assertIn("COVERING INDEX idx_memory_links_"+("out" if "WHERE l.src_id" in q else "in"),plan)
            self.assertNotIn("SCAN l",plan)
            self.assertNotRegex(q,r"[&|]")
        for t in range(1,7):
            code=net.pack_edge_code(t,6,232)
            self.assertEqual((t,6,232),net.unpack_edge_code(code))

    def test_zone_mute_union_and_revocation_are_atomic(self):
        self.seed()
        links=[dict(src_mid=a,dst_mid=b,edge_type=net.RELATES_TO,evidence_ref="ref"+a) for a,b in (("0","1"),("1","2"))]
        self.commit([],links)
        def vis():
            return [r[0] for r in self.store._db.execute("SELECT vis_code FROM memory_links JOIN memory_nodes ON node_id=src_id ORDER BY memory_id")]
        self.assertEqual([1,2],vis())
        self.commit([change("memories","1",{**memory(1),"storage":"archived"})]);self.assertEqual([2,4],vis())
        self.commit([change("memories","1",memory(1))])
        def feedback(key,target,on):
            self.commit([change("feedback",key,{"target":target,"user_id":"u","mute":on})])
        feedback("self","1",True);feedback("source","ref1",True)
        self.assertEqual([0,0],vis())
        feedback("self","1",False);self.assertEqual([0,0],vis())
        feedback("source","ref1",False);self.assertEqual([1,2],vis())
        self.commit([{"collection":"memories","key":"1","operation":"retire"}]);self.assertEqual([0,0],vis())
        feedback("self","1",True);feedback("self","1",False);self.assertEqual([0,0],vis())

    def test_fts_and_embeddings_distinguish_new_fields_without_altering_old_text(self):
        from persona_memory.retrieval.vector import embedding_text
        docs = [memory(0),{**memory(1),"canonical_text":"我在河岸排练","tags":["排练"]}]
        self.commit([change("memories",m["memory_id"],m) for m in docs])
        db=self.store._db
        actual=dict(db.execute("SELECT key,body FROM active_fts"))
        self.assertEqual(docs[0]["body"],actual["0"])
        self.assertEqual(docs[0]["body"],embedding_text(docs[0]))
        self.assertEqual("原始值1 我在河岸排练 排练",actual["1"])
        self.assertNotEqual(embedding_text(docs[1]),embedding_text({**docs[1],"tags":["演出"]}))

    def test_invalid_edge_rolls_back_docs_nodes_and_epoch(self):
        with self.assertRaises(Exception):
            self.commit([change("memories","0",memory(0))],[dict(src_mid="0",dst_mid="missing",edge_type=net.CAUSES)])
        db=self.store._db
        self.assertEqual(0,db.execute("SELECT count(*) FROM memory_nodes").fetchone()[0])
        self.assertEqual(0,db.execute("SELECT count(*) FROM active_docs").fetchone()[0])
        self.assertEqual(0,self.store.current_epoch(CTX))
