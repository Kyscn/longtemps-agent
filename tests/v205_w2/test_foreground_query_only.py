from _fixtures import Fixture
from persona_memory.ledger.index_pipeline import QueryPlan, diagnostics
from types import SimpleNamespace


class Query(Fixture):
    def ready(self):
        self.fact()
        self.sync()
        self.calls.clear()
        pause = self.stop_at(None)
        def encode(batch):
            pause()
            return self.encode(batch)
        future = self.pool.submit(self.recall,"你还记得铬丝吗？",embedder=encode,online_query_only=True)
        self.reached(pause,future)
        self.unlocked(self.ledger.store)
        return pause,future

    def test_query_revoke(self):
        pause,future = self.ready()
        self.withdraw()
        pause.release.set()
        cue,t = future.result()
        self.assertFalse(cue.proof_ids)
        self.assertNotIn("我留存了",repr(cue))
        self.assertEqual((len(self.calls),t["passage_embed_calls"]),(1,0))

    def test_query_add(self):
        pause,future = self.ready()
        self.put("more","我的铬丝在柜子里。")
        pause.release.set()
        cue,t = future.result()
        self.assertEqual(cue.vector_coverage.pending,1)
        self.assertEqual((len(self.calls),t["passage_embed_calls"]),(1,0))

    def test_query_delete(self):
        catalog,delete = self.delete_request(self.service())
        pause,future = self.ready()
        catalog.call(delete)
        pause.release.set()
        with self.assertRaises(PermissionError):
            future.result()
        self.empty_index()

    def test_no_vector_in_current_candidates(self):
        self.fact()
        self.sync()
        self.put("new","临时项。")
        plan = QueryPlan(self.ledger,"r",self.encode,"fixture",diagnostics(),True)
        plan.discover()
        plan.snapshot(False)
        with self.index.connection(write=False) as c:
            sid = c.execute("SELECT span_id FROM indexed_spans WHERE turn_id='new'").fetchone()[0]
            self.assertEqual(plan.resolve(SimpleNamespace(index_db=c),[sid],self.encode,"东西呢？",plan.trace),({},None))
            self.assertEqual(plan.trace["query_embed_calls"],0)
            self.assertEqual(plan.counts.available,1)

    def test_lazy_backfill_lock_free(self):
        self.fact()
        pause,pending = self.stop_at("H3",lambda:self.recall("铬丝在哪？"))
        self.unlocked(self.ledger.store)
        pause.release.set()
        cue,t = pending.result()
        self.assertEqual((t["published"],t["passage_embed_calls"],cue.index_freshness),(1,1,"FRESH"))
