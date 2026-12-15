import re
from unittest.mock import patch
from _fixtures import Fixture, TABLES
from persona_memory.ledger.index_status import VectorCoverage


class Delta(Fixture):
    def rows(self):
        with self.index.connection() as c:
            n = c.execute("SELECT count(*) FROM indexed_spans").fetchone()[0]
            vectors = dict(c.execute("""SELECT span_id,norm_vec_blob FROM span_vectors
                JOIN indexed_spans USING(role,span_id,text_hash,auth_epoch)"""))
            return n,vectors

    def test_retained_sql_and_binaries(self):
        for i in range(36):
            self.put(str(i),f"铜牌编号是第{i}号。")
        self.ledger.sync_index("r",self.encode,"fixture")
        before = self.rows()
        self.assertEqual((before[0],len(before[1])),(36,36))
        self.put("new","我把铜牌藏在茶柜。")
        self.assertEqual(self.rows(),before)
        self.calls.clear()
        sql = []
        original = self.index._open
        def audited():
            db = original()
            db.set_trace_callback(sql.append)
            return db
        with patch.object(self.index,"_open",audited):
            cue,t = self.recall("铜牌藏在哪里？",online_query_only=True)
        self.assertEqual(self.rows(),(37,before[1]))
        self.assertEqual(cue.vector_coverage,VectorCoverage(37,36,1))
        self.assertEqual((cue.provider_status,cue.index_freshness,cue.retrieval_status),("HEALTHY","PARTIAL","OK"))
        self.assertEqual((t["query_embed_calls"],t["passage_embed_calls"],len(self.calls)),(1,0,1))
        self.assertFalse(t["index_rebuilt"])
        self.assertEqual(t["index_delta"],dict(added=1,removed=0,changed=0,metadata_changed=0,unchanged=36))
        for table in TABLES:
            self.assertFalse(any(re.fullmatch(f"DELETE FROM {table} WHERE role='r'",s,re.I) for s in sql))
        self.assertEqual(sum(s.startswith("INSERT INTO indexed_spans ") for s in sql),1)
        self.assertEqual(self.sync()["vector_coverage"],dict(eligible=37,available=37,pending=0))
        self.assertEqual(self.calls[1:],["我把铜牌藏在茶柜。"])

    def test_additions_during_compute_do_not_discard(self):
        self.fact()
        pause,pending = self.stop_at("H3",self.sync)
        self.put("new","书架上有水杯。")
        self.put("more","我的水杯是蓝色。")
        pause.release.set()
        result = pending.result()
        self.assertEqual((result["published"],result["retrieval_status"]),(1,"OK"))
        self.assertEqual(result["vector_coverage"],dict(eligible=3,available=1,pending=2))
        self.assertEqual(self.sync()["vector_coverage"],dict(eligible=3,available=3,pending=0))
        self.assertEqual(len(self.calls),3)

    def test_changed_identity_is_not_a_provider_failure(self):
        self.fact()
        pause,pending = self.stop_at("H4",self.sync)
        with patch("persona_memory.ledger.index_pipeline.source_hash",return_value="different"):
            pause.release.set()
            result = pending.result()
        self.assertEqual((result["discarded_changed"],result["published"],result["provider_status"]),(1,0,"HEALTHY"))
