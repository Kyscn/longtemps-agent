from unittest.mock import patch
from _fixtures import Fixture, OPEN
from persona_memory.ledger import StageManager
from persona_memory.store.ledger_index import PRIVACY_POLICY_VERSION


class Privacy(Fixture):
    def test_disabled_and_silent_no_side_access(self):
        self.fact()
        with patch.object(self.index,"connection",side_effect=AssertionError), patch.object(
                self.index,"space",side_effect=AssertionError):
            cue,t = self.recall(audience_context=None)
            self.assertEqual((cue.retrieval_status,cue.provider_status,cue.index_freshness),
                             ("POLICY_BLOCKED","POLICY_DISABLED","INVALID"))
            self.assertEqual(t["vector_coverage"],dict(eligible=0,available=0,pending=0))
            quiet = StageManager(self.ledger).prepare_recall("r","早安。",self.now,self.now,
                session_id="s",embedder=self.encode,**OPEN)
            self.assertEqual(quiet.mode,"RECALL_SILENT")
        self.assertFalse(self.calls)
        self.assertFalse(self.index.path.exists())
        self.assertEqual(self.ledger.store._db.execute("PRAGMA user_version").fetchone()[0],13)
        self.assertEqual(PRIVACY_POLICY_VERSION,20501)

    def test_locked_sync_and_cue_ignore_client_hooks(self):
        s = self.service()
        called = []
        with patch.object(s.store.ledger_index,"connection",side_effect=AssertionError):
            for method,origin in (("ledger.sync_index","worker"),("ledger.prepare_cue","main")):
                result = self.rpc(s,method,dict(text="还记得我吗？",recall_mode="hybrid",_observe="H3"),
                    origin=origin,local_judgment="offline",_observe=called.append)["result"]
                self.assertEqual(result["retrieval_status"],"POLICY_BLOCKED")
                self.assertEqual(result["provider_status"],"POLICY_DISABLED")
        self.assertIsNone(s.store.ledger_index._observe)
        self.assertFalse(called)

    def test_ledger_query_loses_permission_during_embedding(self):
        s = self.service()
        self.fact()
        self.sync()
        s.store.model_space,s.store.embedder = "fixture",self.encode
        pause = self.stop_at("H3",index=s.store.ledger_index)
        future = self.pool.submit(self.rpc,s,"ledger.prepare_cue",dict(text="铬丝在哪？",recall_mode="hybrid",
            force_recall=True,valid_at=self.now,recorded_at=self.now,online_query_only=True))
        self.reached(pause,future)
        self.unlocked(s.store,s)
        self.assertTrue(self.rpc(s,"ledger.privacy",dict(text=""),audience_context=None)["result"]["locked"])
        pause.release.set()
        result = future.result()
        self.assertEqual(result["error"]["code"],"denied")
        self.assertNotIn("铬丝",repr(result))
