from unittest.mock import patch

from _fixtures import Fixture, OPEN
from persona_memory.app import conversation
from persona_memory.app.common import change
from persona_memory.retrieval.local_embedding import MODEL,DIM,SCHEMA


class ServiceRace(Fixture):
    def launch(self, s, pause, method, body, **ctx):
        future = self.pool.submit(self.rpc,s,method,body,**ctx)
        self.reached(pause,future)
        self.unlocked(s.store,s)
        self.assertTrue(self.rpc(s,"health",{})["ok"])
        return future

    def test_discovery_encode_and_foreground(self):
        s = self.service()
        self.fact()
        discover,compute = self.stop_at(None),self.stop_at(None)
        def space():
            discover()
            return "fixture"
        def encode(texts):
            compute()
            return self.encode(texts)
        s.store.model_space,s.store.embedder = space,encode
        pending = self.launch(s,discover,"ledger.sync_index",{},origin="worker")
        self.assertTrue(self.rpc(s,"role.manage",dict(action="list"),origin="worker")["ok"])
        discover.release.set()
        self.reached(compute,pending)
        self.unlocked(s.store,s)
        cue = self.rpc(s,"ledger.prepare_cue",dict(text="铬丝在哪？",recall_mode="hybrid",
            force_recall=True,valid_at=self.now,recorded_at=self.now,online_query_only=True))
        self.assertEqual(cue["result"]["index_freshness"],"COLD")
        self.assertTrue(self.rpc(s,"ledger.ingest_turn",dict(text="午后去看展。",op_id="add"))["ok"])
        self.assertTrue(self.rpc(s,"role.manage",dict(action="list"),origin="worker")["ok"])
        compute.release.set()
        self.assertEqual(pending.result()["result"]["published"],1)

    def test_tightening_clears_original_and_fences_both_callbacks(self):
        s = self.service()
        p = dict(user_event_ref="s/m",user_text="早安。",recent_public=[])
        for name,method,body in [("prepare","turn.prepare",p),("query","memory.query",dict(user_event_ref="s/m",query={}))]:
            body["user_event_ref"] = p["user_event_ref"] = "s/"+name
            ready = self.rpc(s,"turn.prepare",p,turn_id=name)
            self.assertTrue(ready["ok"],ready)
            key = "r","s",name
            state = s.events[key]
            generation = s.permission_generation[key]
            original = getattr(conversation,name)
            pause = self.stop_at(None)
            def wait(*args):
                result = original(*args)
                pause()
                return result
            with patch.object(conversation,name,wait):
                future = self.launch(s,pause,method,body,turn_id=name)
                self.assertTrue(self.rpc(s,"ledger.privacy",dict(text=""),turn_id=name,audience_context=None)["result"]["locked"])
                self.assertFalse(state)
                self.assertGreater(s.permission_generation[key],generation)
                pause.release.set()
                self.assertEqual(future.result()["error"]["code"],"denied")
                self.assertNotIn(key,s.events)

    def test_tags_cannot_overwrite_sync(self):
        s = self.service()
        pause = self.stop_at(None)
        def request(path, body=None, timeout=None):
            if path=="/api/tags":
                pause()
                return {"models":[dict(name=MODEL,digest="old")]}
            return {"embeddings":[[1.]*DIM]}
        new = ["ollama",MODEL+"@new",DIM,SCHEMA]
        with patch.object(s.embedding,"request",request):
            future = self.launch(s,pause,"embedding.prewarm",{},origin="worker")
            self.assertTrue(self.rpc(s,"embedding.sync",dict(model_space=new),origin="worker")["ok"])
            self.assertTrue(self.rpc(s,"ledger.ingest_turn",dict(op_id="write",text="铅笔在桌上。"))["ok"])
            self.withdraw(key="t")
            pause.release.set()
            self.assertEqual(future.result()["result"]["model_space"],new)
            self.assertEqual(list(s.embedding.identity),new)

    def test_backfill_real_memory_and_superseded_provider_failure(self):
        s = self.service()
        timestamp = "2026-12-01T10:00:00Z"
        reply = self.rpc(s,"turn.append",dict(op_id="a",user_event_ref="u",user_text="图册在柜子里。",
            assistant_event_ref="a",assistant_text="收到。",completed_at=timestamp))
        source = dict(session_id="s",ref="u",user_event_ref="u",turn_ref=reply["result"]["turn_ref"],
                      origin="main",speaker="user",user_id="local-user")
        row = change("memories","m",dict(kind="fact",body="图册在柜子里。",source_user="local-user",
            source=source,evidence_refs=["u"],first_user_evidence_at=timestamp,importance=.6,
            entities=["图册"],topics=[],trait_matches={},attributes=[]))
        ctx = dict(role_id="r",session_id="s",origin="worker",turn_id="bg",at=timestamp,**OPEN)
        s.store.commit(ctx,dict(op_id="seed",expected_epoch=s.store.current_epoch(ctx),changes=[row]))
        self.fact()
        pause = self.stop_at(None)
        def request(*args,**kw):
            pause()
            raise TimeoutError()
        s.embedding.sync_space(["ollama",MODEL+"@old",DIM,SCHEMA])
        with patch.object(s.embedding,"request",request):
            pending = self.launch(s,pause,"embedding.backfill",{},origin="worker")
            self.assertTrue(self.rpc(s,"ledger.ingest_turn",dict(op_id="write",text="已归档。"),turn_id="extra")["ok"])
            self.withdraw()
            s.embedding.sync_space(["ollama",MODEL+"@new",DIM,SCHEMA])
            pause.release.set()
            self.assertEqual(pending.result()["result"]["saved"],0)
            self.assertEqual((s.embedding.provider,s.embedding.consecutive_failures),("ollama",0))

    def test_service_model_switch_after_compute(self):
        s = self.service()
        self.fact()
        s.embedding.sync_space(["ollama",MODEL+"@old",DIM,SCHEMA])
        s.store.embedder = self.encode
        pause = self.stop_at("H4",index=s.store.ledger_index)
        future = self.launch(s,pause,"ledger.sync_index",{},origin="worker")
        self.rpc(s,"embedding.sync",dict(model_space=["ollama",MODEL+"@new",DIM,SCHEMA]),origin="worker")
        pause.release.set()
        result = future.result()["result"]
        self.assertEqual((result["published"],result["discarded_space_changed"]),(0,1))

    def test_close_defers_release_and_denies_new_work(self):
        s = self.service()
        self.fact()
        pause = self.stop_at(None)
        def encode(batch):
            pause()
            return self.encode(batch)
        s.store.model_space,s.store.embedder = "fixture",encode
        future = self.launch(s,pause,"ledger.sync_index",{},origin="worker")
        s.close()
        self.assertIsNotNone(s.store._db)
        self.assertFalse(self.rpc(s,"health",{})["ok"])
        pause.release.set()
        self.assertTrue(future.result()["ok"])
        self.assertIsNone(s.store._db)
        s.close()

    def test_direct_close_safely_stops_publication(self):
        self.fact()
        pause,future = self.stop_at("H3",self.sync)
        self.ledger.close()
        pause.release.set()
        with self.assertRaisesRegex(RuntimeError,"store is closed"):
            future.result()

    def test_role_delete_maps_inflight_permission_error(self):
        s = self.service()
        _,request = self.delete_request(s)
        self.fact()
        s.store.model_space,s.store.embedder = "fixture",self.encode
        pause = self.stop_at("H4",index=s.store.ledger_index)
        late = self.launch(s,pause,"ledger.sync_index",{},origin="worker")
        self.assertTrue(self.rpc(s,"role.manage",request,origin="worker")["ok"])
        pause.release.set()
        self.assertEqual(late.result()["error"]["code"],"denied")
        self.empty_index()
