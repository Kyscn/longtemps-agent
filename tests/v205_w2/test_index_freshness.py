from dataclasses import asdict, FrozenInstanceError
from _fixtures import Fixture
from persona_memory.ledger.index_status import VectorCoverage


class Status(Fixture):
    def test_empty_and_cold(self):
        result = self.sync()
        self.assertEqual(result["index_freshness"],"FRESH")
        self.assertEqual(result["vector_coverage"],dict(eligible=0,available=0,pending=0))
        self.assertIsNone(result["evidence_status"])
        with self.assertRaises(ValueError):
            VectorCoverage(1,2,-1)
        self.fact()
        cue,t = self.recall("铬丝在哪？",online_query_only=True)
        self.assertEqual(asdict(cue)["vector_coverage"],t["vector_coverage"])
        self.assertEqual(cue.vector_coverage,VectorCoverage(1,0,1))
        with self.assertRaises(FrozenInstanceError):
            cue.vector_coverage.pending = 0
        self.assertEqual((cue.provider_status,cue.index_freshness,cue.retrieval_status),
                         ("HEALTHY","COLD","DEGRADED_LEXICAL"))
        self.assertEqual((t["query_embed_calls"],t["passage_embed_calls"],self.calls),(0,0,[]))

    def test_invalid_outputs_and_timeout(self):
        self.fact()
        self.put("z","我的大衣放在门口。")
        def timeout(batch):
            raise TimeoutError("offline")
        for fn in [timeout,lambda _:[],lambda _:[[0.,0.]]*2,lambda _:[[float("nan")]]*2,lambda _:[[1.],[2.,3.]]]:
            result = self.ledger.sync_index("r",fn,"bad")
            self.assertEqual(result["provider_status"],"DEGRADED_LEXICAL")
            self.assertEqual(result["published"],0)
        self.sync()
        for options in (dict(model_space="other"),dict(embedder=lambda batch:[[1.]]*len(batch))):
            cue,_ = self.recall("铬丝在哪？",online_query_only=True,**options)
            self.assertEqual((cue.provider_status,cue.index_freshness),("DEGRADED_LEXICAL","INVALID"))
        self.put("c","我的小衣放在房间。")
        result = self.ledger.sync_index("r",lambda batch:[[1.]]*len(batch),"fixture")
        self.assertEqual((result["index_freshness"],result["discarded_space_changed"]),("INVALID",1))

    def test_bad_certificate_and_old_policy(self):
        self.fact()
        self.sync()
        with self.index.connection() as c:
            c.execute("UPDATE span_vectors SET auth_epoch='untrusted'")
        self.put("c","信封在窗台。")
        self.calls.clear()
        cue,_ = self.recall("铬丝在哪？",online_query_only=True)
        self.assertEqual(cue.vector_coverage,VectorCoverage(2,0,2))
        self.assertEqual(self.sync()["published"],2)
        with self.index.connection() as c:
            c.execute("UPDATE idx_meta SET value='[12]' WHERE key='role_epoch:r'")
        self.calls.clear()
        result = self.sync()
        self.assertTrue(result["index_rebuilt"])
        self.assertEqual(len(self.calls),2)

    def test_rpc_wire_status(self):
        s = self.service()
        self.fact()
        s.store.model_space,s.store.embedder = "fixture",self.encode
        result = self.rpc(s,"ledger.sync_index",{},origin="worker")["result"]
        query = dict(text="铬丝在哪？",recall_mode="hybrid",force_recall=True,online_query_only=True,
                     valid_at=self.now,recorded_at=self.now)
        cue = self.rpc(s,"ledger.prepare_cue",query)["result"]
        for key in ("provider_status","index_freshness","vector_coverage","retrieval_status"):
            self.assertEqual(result[key],cue[key])
        self.assertEqual(cue["vector_coverage"],dict(eligible=1,available=1,pending=0))
