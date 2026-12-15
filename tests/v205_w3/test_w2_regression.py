from w3_fixture import Fixture, fact
from persona_memory.store.ledger_index import PRIVACY_POLICY_VERSION


class Online(Fixture):
    def test_no_additional_encodes_and_no_locks(self):
        self.put("q","理疗室几点开门？","assistant")
        self.put("a","早上七点。")
        self.put("x","值班人登记出勤。",claims=[fact("值班人登记出勤。","出勤","work","早班")])
        calls = []
        idx = self.db.ledger_index
        def encode(batch):
            calls.append(batch)
            self.assertFalse(self.db.store._db.in_transaction or idx.in_transaction())
            for lock in (self.db.store._lock,idx.side_gate.lock,idx.send_gate.lock):
                if hasattr(lock,"_is_owned"):
                    self.assertFalse(lock._is_owned())
            return [[1.,0.] for _ in batch]
        self.db.sync_index("r",encode,"monitor")
        self.assertNotIn("早班",str(calls))
        calls.clear()
        q = "理疗室几点开门？"
        self.assertIn("早上七点",self.ask(q,embedder=encode,model_space="monitor").text)
        self.assertEqual(calls,[[q]])
        self.assertEqual(self.trace["passage_embed_calls"],0)
        self.assertEqual(self.db.store._db.execute("PRAGMA user_version").fetchone()[0],13)
        self.assertEqual(PRIVACY_POLICY_VERSION,20501)
        with idx.connection() as conn:
            self.assertEqual(conn.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0],"1")
            for table in ("indexed_spans","span_vectors","span_fts","span_entities","span_slots","span_sessions"):
                conn.execute("SELECT count(*) FROM "+table)
