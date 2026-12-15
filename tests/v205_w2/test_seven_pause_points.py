from array import array
from _fixtures import Fixture, OPEN
from persona_memory.ledger import LedgerStore


class Seven(Fixture):
    def test_h1_snapshot_then_tombstone(self):
        self.fact()
        pause, pending = self.stop_at("H1",self.sync)
        self.unlocked(self.ledger.store)
        for field in ("auth_epoch","permission_version","span_ids","text_hashes","role"):
            self.assertIn(field,pause.data)
        self.assertNotIn("铬丝",repr(pause.data))
        self.withdraw("TOMBSTONE_DELETE")
        pause.release.set()
        self.assertEqual(pending.result()["skipped_before_send"],1)
        self.assertFalse(self.calls)
        self.empty_index()

    def test_h2_mixed_batch(self):
        texts = ["甲盒放在窗台。","乙盒放在厨房。","丙盒放在书房。"]
        for key,text in zip("abc",texts):
            self.put(key,text)
        def encode(rows):
            self.calls.extend(rows)
            return [[1.,0.] if row==texts[0] else [0.,1.] for row in rows]
        pause,pending = self.stop_at("H2",lambda:self.ledger.sync_index("r",encode,"fixture"))
        self.unlocked(self.ledger.store)
        self.withdraw()
        pause.release.set()
        result = pending.result()
        self.assertEqual(self.calls,texts[::2])
        self.assertEqual((result["skipped_before_send"],result["published"]),(1,2))
        with self.index.connection() as conn:
            data = {r[0]:list(array("d",r[1])) for r in conn.execute(
                "SELECT turn_id,norm_vec_blob FROM indexed_spans JOIN span_vectors USING(role,span_id)")}
        self.assertEqual(data,{"a":[1,0],"c":[0,1]})

    def test_h3_privacy_marker_and_revocation(self):
        self.fact()
        pause,pending = self.stop_at("H3",self.sync)
        self.unlocked(self.ledger.store)
        self.assertTrue(self.peer.governed_recent_context("r","s",self.now,**OPEN))
        self.put("private","只在这里谈。",audience_context=None)
        self.withdraw()
        pause.release.set()
        self.assertEqual(pending.result()["discarded_revoked"],1)
        self.sync()
        self.assertEqual(self.calls,["我留存了铬丝。"])
        self.empty_index()

    def test_h4_silent_scope(self):
        self.fact()
        pause,pending = self.stop_at("H4",self.sync)
        self.unlocked(self.ledger.store)
        self.withdraw("SILENT_SCOPE")
        pause.release.set()
        self.assertEqual(pending.result()["discarded_revoked"],1)
        self.empty_index()

    def test_h5_final_reservation(self):
        self.fact()
        pause,pending = self.stop_at("H5",self.sync)
        self.unlocked(self.ledger.store)
        self.peer.forget_entity("r","铬丝",op_id="forget",created_at=self.now+1)
        sql = []
        self.ledger.store._db.set_trace_callback(sql.append)
        pause.release.set()
        result = pending.result()
        self.assertEqual((result["discarded_revoked"],result["retrieval_status"]),(1,"OK"))
        self.assertIn("BEGIN IMMEDIATE",sql)
        self.assertIn("COMMIT",sql)
        self.empty_index()

    def test_h6_new_connections_all_surfaces(self):
        self.fact()
        pause,pending = self.stop_at("H6",self.sync)
        self.unlocked(self.ledger.store)
        self.withdraw()
        self.empty_index()
        with LedgerStore(self.path) as reader:
            self.assertFalse(reader.governed_recent_context("r","s",self.now+2,**OPEN))
            with reader.ledger_index.connection() as conn:
                self.assertFalse(conn.execute("SELECT 1 FROM span_fts WHERE span_fts MATCH '铬丝'").fetchone())
        self.now += 10
        self.assertFalse(self.recall("还记得铬丝吗？")[0].proof_ids)
        pause.release.set()
        self.assertEqual(pending.result()["published"],1)

    def test_h7_outer_rpc_commit_visible_before_notification(self):
        self.fact()
        service = self.service()
        first,late = self.stop_at("H4",self.sync)
        args = (service,"ledger.forget_entity",dict(op_id="forget",entity_key="铬丝",created_at=self.now+1))
        notice,receipt = self.stop_at("H7",lambda:self.rpc(*args),service.store.ledger_index)
        self.unlocked(service.store,service)
        self.assertTrue(self.peer.store._db.execute("SELECT 1 FROM operations WHERE op_id='forget'").fetchone())
        first.release.set()
        self.assertEqual(late.result()["discarded_revoked"],1)
        self.assertEqual(self.sync()["published"],0)
        self.empty_index()
        notice.release.set()
        self.assertTrue(receipt.result()["ok"])
        self.assertTrue(self.rpc(*args)["ok"])
        self.empty_index()
