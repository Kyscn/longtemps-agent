"""Wave 3 inventory and real worker RPC regressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import sqlite3
import unittest

from persona_memory.app.service import Service
from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager


class OpenInventory(unittest.TestCase):
    def setUp(self):
        self.store = LedgerStore(":memory:")
        self.addCleanup(self.store.close)
        self.now = 2_000_000_000
        self.trace = {}

    def put(self, key, text, *, quote=None, modality="state", boundary=False):
        self.now += 1
        claims = () if not quote else (ClaimInput(quote=quote, value_text=quote, value_key=key,
                entity_key=key, modality=modality, predicate_class="unclassified",
                claim_kind="user_assertion", polarity="affirm", epistemic="asserted",
                stance="literal", value_type="item"),)
        self.store.ingest_span("r", RawSpanInput(key,"s",text,self.now,key),claims,
                               paragraph_boundary=boundary,audience_context="private",local_judgment="ok")

    def ask(self, query, **kwargs):
        return StageManager(self.store).prepare_recall("r",query,self.now+1,self.now+1,
                            session_id="s",trace=self.trace,**{"audience_context":"private","local_judgment":"ok",**kwargs})

    def test_mixed_turn_and_state_coverage(self):
        self.put("mixed","我住东湖。昨天我烤了酸种面包。",quote="我住东湖。")
        self.put("second","我去了南山，今天我烤了酸种面包。",quote="我去了南山",modality="occurred")
        self.put("state","仓库调拨了四个音箱。",quote="仓库调拨了四个音箱。")
        cue=self.ask("我一共烤了几次酸种面包？")
        self.assertEqual(set(cue.proof_ids),{"mixed","second"})
        self.assertEqual(self.trace["inventory"]["bounds"],[2,2])
        self.assertEqual(self.trace["inventory"]["inventory_state"],"ExactCount")
        self.assertFalse(self.ask("我完成了几个音箱？").proof_ids)

    def test_lifecycle_and_reported_total(self):
        for key,text in (("plan","任务号 SC-13，我计划参加读书会。"),
                         ("shift","任务号 SC-13，我把读书会改期。"),
                         ("done","任务号 SC-13，昨天我参加了读书会。"),
                         ("repeat","任务号 SC-13，昨天我参加了读书会，是同一场。"),
                         ("other","任务号 SC-14，我计划参加读书会。"),
                         ("cancel","任务号 SC-14，我取消了读书会。"),
                         ("total","我一共参加了五次读书会。")):
            self.put(key,text)
        cue=self.ask("我参加了几次读书会？")
        inventory=self.trace["inventory"]
        self.assertEqual(inventory["bounds"],[1,1])
        self.assertEqual(inventory["inventory_state"],"ExactCount")
        self.assertEqual(inventory["field_coverage"],{"completed":1,"cancelled":1})
        self.assertIn("自报",cue.text)
        self.assertIn("五次",cue.text)

    def test_untagged_repetition_other_subject_and_failed_encoder(self):
        self.put("one","昨天我烤了酸种面包。")
        self.put("echo","昨天我又提到同一趟，我烤了酸种面包。")
        self.put("other","昨天小林烤了酸种面包。")
        cue=self.ask("我烤了几次酸种面包？")
        self.assertEqual(self.trace["inventory"]["bounds"],[1,1])
        self.assertNotIn("小林",cue.text)
        def offline(batch):
            raise OSError("offline")
        cue=self.ask("我烤了几次酸种面包？",embedder=offline)
        self.assertEqual(self.trace["inventory"]["inventory_state"],"LowerBound")
        self.assertEqual(cue.retrieval_status,"DEGRADED_LEXICAL")

    def test_day_filter_and_ambiguous_retelling(self):
        self.put("first","昨天我烤了酸种面包。")
        self.put("second","今天我烤了酸种面包。")
        self.assertEqual(self.ask("昨天我烤了几次酸种面包？").proof_ids,("first",))
        self.put("echo","我烤了酸种面包，说的是同一场。")
        cue=self.ask("我烤了几次酸种面包？")
        self.assertEqual(set(cue.proof_ids),{"first","second"})
        self.assertEqual(self.trace["inventory"]["inventory_state"],"LowerBound")

    def test_open_english_and_unknown_date(self):
        self.put("visit","Yesterday I went to the dentist.")
        self.put("noise","I visited the museum.")
        self.assertEqual(self.ask("How many times did I go to the dentist?",lang="en").proof_ids,("visit",))
        self.put("dated","今天我见了心理咨询师。")
        self.put("undated","我见了心理咨询师。")
        cue=self.ask("这月我见了几次心理咨询师？")
        self.assertEqual(cue.proof_ids,("dated",))
        self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")
        self.assertEqual(self.trace["inventory"]["inventory_state"],"LowerBound")

    def test_cached_vectors_nominate_a_paraphrase_without_certifying_identity(self):
        self.put("near","昨天我见了治疗师。")
        self.put("far","今天我见了供应商。")
        calls=[]
        def encode(batch):
            calls.extend(batch)
            return [[0.,1.] if "供应商" in text else [1.,0.] for text in batch]
        self.store.sync_index("r",encode)
        calls.clear()
        cue=self.ask("我见了几次心理咨询师？",embedder=encode,online_query_only=True)
        self.assertEqual(cue.proof_ids,("near",))
        self.assertEqual(self.trace["inventory"]["inventory_state"],"Unresolved")
        self.assertEqual(self.trace["passage_embed_calls"],0)
        self.assertEqual(calls,["我见了几次心理咨询师？"])

    def test_unresolved_and_privacy(self):
        self.put("mix","昨天我给酸种面包揉了面。")
        self.put("shape","今天我给酸种面包整了形。")
        self.put("private","请保密。")
        self.put("continuation","我揉了蜂蜜面团。")
        for key,action in (("disabled","DISABLE"),("deleted","TOMBSTONE_DELETE")):
            self.put(key,"今天我给酸种面包加了"+key+"。",boundary=True)
            self.now+=1
            self.store.record_decision("r",action,key,self.now,op_id=key+"-decision")
        batches=[]
        def encode(batch):
            batches.extend(batch)
            return [[1.,0.] for _ in batch]
        cue=self.ask("我烤了几次酸种面包？",embedder=encode,audience_context="private")
        self.assertEqual(set(cue.proof_ids),{"mix","shape"})
        self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")
        self.assertTrue(self.trace["inventory"]["fallback_evidence"])
        self.assertEqual(self.trace["inventory"]["inventory_state"],"Unresolved")
        for secret in ("蜂蜜","disabled","deleted"):
            self.assertNotIn(secret,str((batches,cue,self.trace)))
        for query in ("我逛了几次街？","我做了几次？","我实际完成了几次排练？"):
            cue=self.ask(query)
            self.assertEqual((cue.evidence_status,cue.proof_ids),("NO_CONFIRMED_RECORD",()))


class WorkerIndex(unittest.TestCase):
    def test_restart_and_background_sync(self):
        def call(service,method,origin,**payload):
            return service.handle(dict(type="request",contract="1.0",request_id=method,method=method,
                context=dict(role_id="r",session_id="s",turn_id="t",origin=origin,audience_context="private",local_judgment="ok"),payload=payload))
        with TemporaryDirectory() as folder:
            path=Path(folder)/"old.sqlite3"
            roles=Path(folder)/"roles"
            # Create the actual preceding schema, before the multidimensional migration.
            migrations=Path(__file__).resolve().parents[2]/"persona_memory"/"store"/"migrations"
            with closing(sqlite3.connect(path)) as db:
                for script in sorted(migrations.glob("*.sql"))[:12]:
                    db.executescript(script.read_text(encoding="utf8"))
                db.execute("PRAGMA user_version=12")
            with Service(path,roles) as service:
                self.assertTrue(call(service,"ledger.ingest_turn","main",op_id="one",
                                     text="昨天我烤了酸种面包。")["ok"])
                self.assertEqual(service.store._db.execute("PRAGMA user_version").fetchone()[0],13)
            for attempt in range(2):
                with Service(path,roles) as service:
                    inputs=[]
                    def encode(batch):
                        inputs.extend(batch)
                        return [[1.,0.] for _ in batch]
                    service.store.embedder=encode
                    service.store.model_space="deterministic"
                    self.assertEqual(call(service,"ledger.sync_index","main")["error"]["code"],"denied")
                    sync=call(service,"ledger.sync_index","worker",batch_size=16)["result"]
                    self.assertTrue(sync["index_rebuilt"])
                    self.assertEqual(sync["passage_embed_calls"],1)
                    def unavailable_space():
                        raise OSError("model offline")
                    service.store.model_space=unavailable_space
                    degraded=call(service,"ledger.sync_index","worker")["result"]
                    self.assertEqual(degraded["retrieval_status"],"DEGRADED_LEXICAL")
                    service.store.model_space="deterministic"
                    inputs.clear()
                    for strict in (True,False):
                        result=call(service,"ledger.prepare_cue","main",recall_mode="hybrid",
                                    text="我烤了几次酸种面包？",online_query_only=True,
                                    strict_condition_filter=strict)["result"]
                        self.assertEqual(tuple(result["proof_ids"]),("t",))
                    self.assertTrue(inputs)
                    self.assertTrue(all("几次" in text for text in inputs))
                    index=service.store.ledger_index.path
                    self.assertEqual(service.store._db.execute("PRAGMA user_version").fetchone()[0],13)
                if attempt==0:
                    index.unlink()
