"""Offline acceptance probes for the derived index, authorization and packing."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import blake2s
import json
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
import unittest
from unittest.mock import patch

from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.store.ledger_index import auth_epoch
from test_w1_audience_privacy import fact


class Encoder:
    model_space = "fixture-v1"

    def __init__(self):
        self.calls = []

    def __call__(self, texts):
        self.calls.append(tuple(texts))
        return [list(blake2s(text.encode(),digest_size=8).digest()) for text in texts]


class PersistentRecall(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"source.sqlite"
        self.ledger = LedgerStore(self.path)
        self.addCleanup(self.ledger.close)
        self.encoder = Encoder()
        self.at = 2100000000

    def put(self, key, text, events=()):
        self.at += 10
        return self.ledger.ingest_span("r",RawSpanInput(key,"s",text,self.at,key),events,audience_context="private",local_judgment="ok")

    def ask(self, query, **options):
        return StageManager(self.ledger).prepare_recall("r",query,self.at+10,self.at+10,
                    session_id="s",force_recall=True,**{"audience_context":"private","local_judgment":"ok",**options})

    def test_persistent_index_and_dual_audience(self):
        self.put("public","冷珀扣放进枫木格。")
        self.put("opening","我做了个米色釉盘，请保密。")
        self.put("tail","那件事先搁一搁。")
        self.ledger.sync_index("r",self.encoder,batch_size=1)
        self.assertEqual(self.encoder.calls,[("冷珀扣放进枫木格。",)])
        with self.ledger.ledger_index.connection() as conn:
            self.assertEqual(conn.execute("SELECT turn_id FROM indexed_spans JOIN span_vectors USING(role,span_id)").fetchone()[0],"public")
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0],"wal")
        self.assertEqual(self.ledger.store._db.execute("PRAGMA user_version").fetchone()[0],13)
        self.assertIsNone(self.ledger.store._db.execute("SELECT 1 FROM sqlite_master WHERE name='indexed_spans'").fetchone())
        self.ledger.close()
        self.ledger=LedgerStore(self.path)
        self.addCleanup(self.ledger.close)
        for _ in range(2):
            trace={}
            self.encoder.calls.clear()
            cue=self.ask("冷珀扣放在哪格？",embedder=self.encoder,trace=trace,paragraph_boundary=True)
            self.assertIn("public",cue.proof_ids)
            self.assertEqual((trace["query_embed_calls"],trace["passage_embed_calls"]),(1,0))
            self.assertEqual(self.encoder.calls,[("冷珀扣放在哪格？",)])

    def test_governance_erases_all_channels(self):
        for action in ("DISABLE","SILENT_SCOPE","TOMBSTONE_DELETE","forget"):
            with self.subTest(action=action):
                name="铬丝"+action
                source="我留存了"+name+"。"
                self.put(action,source,(fact(source,name),))
                self.ledger.sync_index("r",self.encoder)
                epoch=auth_epoch(self.ledger.store._db,"r")
                if action=="forget":
                    self.ledger.forget_entity("r",name,created_at=self.at+2,op_id="forget-op")
                else:
                    self.ledger.record_decision("r",action,action,self.at+2,op_id="op-"+action)
                self.assertNotEqual(epoch,auth_epoch(self.ledger.store._db,"r"))
                for rebuild in (False,True):
                    if rebuild:
                        self.ledger.sync_index("r",self.encoder)
                    with self.ledger.ledger_index.connection() as conn:
                        for table in ("indexed_spans","span_vectors","span_fts","span_entities","span_slots","span_sessions"):
                            self.assertEqual(conn.execute(f"SELECT count(*) FROM {table} WHERE role='r'").fetchone()[0],0)

    def test_file_recovery_and_degradation(self):
        self.put("spool","橙绳卷绕进桉木盒。")
        expected=self.ask("橙绳卷收在哪里？")
        self.assertEqual(expected.proof_ids,("spool",))
        path=self.ledger.ledger_index.path
        for operation in (path.unlink,lambda:path.write_bytes(b"unreadable derived database")):
            operation()
            trace={}
            self.assertEqual(self.ask("橙绳卷收在哪里？",trace=trace),expected)
            self.assertTrue(trace["index_rebuilt"])
        with patch.dict("os.environ",PERSONA_MEMORY_ONLINE_QUERY_ONLY="1"):
            self.assertEqual(self.ask("橙绳卷收在哪里？",embedder=self.encoder).retrieval_status,"DEGRADED_LEXICAL")
            self.assertFalse(self.encoder.calls)
        self.ledger.sync_index("r",self.encoder)
        def timeout(_):
            raise TimeoutError()
        for encoder,space in ((timeout,"fixture-v1"),(self.encoder,"v0")):
            cue=self.ask("橙绳卷收在哪里？",embedder=encoder,model_space=space)
            self.assertEqual(cue.retrieval_status,"DEGRADED_LEXICAL")
            self.assertEqual(cue.proof_ids,expected.proof_ids)

    def test_multi_event_complete_witness(self):
        first,second="我留了石墨夹","我收了云杉盒"
        source=first+"，"+second+"，若在四月巡检就不加3.75毫米垫圈。"
        self.put("fixture",source,(fact(first,"石墨夹"),fact(second,"云杉盒")))
        self.ledger.sync_index("r")
        with self.ledger.ledger_index.connection() as conn:
            refs=conn.execute("SELECT event_refs_json FROM indexed_spans").fetchone()
            self.assertEqual(set(json.loads(refs[0])),{"fixture.0","fixture.1"})
        for q in ("石墨夹怎么收的？","云杉盒怎么收的？","巡检垫圈怎么处理？"):
            self.assertIn(source,self.ask(q).text)
        tiny=self.ask("巡检垫圈怎么处理？",byte_budget=18)
        self.assertEqual((tiny.evidence_status,tiny.proof_ids),("INCOMPLETE_EVIDENCE",()))

    def test_independent_rank_two_and_missing_field(self):
        self.put("a","砂轮架换到了测量桌边。")
        self.put("b","砂轮架的紧固螺距为2.5毫米。")
        trace={}
        cue=self.ask("砂轮架的调整记录还有吗？",trace=trace)
        self.assertEqual(set(cue.proof_ids),{"a","b"})
        self.assertIn("2.5毫米",cue.text)
        miss=self.ask("砂轮架售价多少？")
        self.assertIn("价格",miss.text)
        self.assertIn("砂轮架",miss.text)
        self.assertTrue(miss.proof_ids)
        def near(batch):
            return [[1.,.01*i] for i,_ in enumerate(batch)]
        semantic=self.ask("随身的设备还记得吗？",embedder=near,trace=trace)
        self.assertEqual(trace["channels"]["vector"]["count"],2)
        self.assertEqual(set(semantic.proof_ids),{"a","b"})

    def test_elastic_windows_keep_source_order_and_reserve_a_second_turn(self):
        before,anchor,after="前序说明。","弦杆巡查仅限晴日。","后序说明。"
        source="漫长的引言。"*20+before+anchor+after+"其余附件。"*20
        self.put("long",source)
        other="弦杆巡查严禁潮湿操作。"
        self.put("other",other)
        from persona_memory.ledger.hybrid_recall import _day
        tag=f"[用户原文 {_day(self.at)}]"
        minimum=len((tag+anchor+"\n"+tag+other).encode())
        for budget,tier in ((minimum,3),(minimum+len((before+after).encode()),2),(1500,1)):
            trace={}
            result=self.ask("弦杆巡查的要求还记得吗？",byte_budget=budget,trace=trace)
            self.assertEqual(set(result.proof_ids),{"long","other"})
            self.assertIn(anchor,result.text)
            self.assertIn(other,result.text)
            self.assertLessEqual(len(result.text.encode()),budget)
            tiers={p:t["tier"] for t in trace["pack_tiers"] for p in t["ids"]}
            self.assertEqual(tiers["long"],tier)
            if tier<=2:
                self.assertIn(before+anchor+after,result.text)
            if tier==1:
                self.assertIn(source,result.text)

    def test_vector_publication_and_concurrent_disable(self):
        self.put("open","栎色环放进瓷架。")
        entered,release=Event(),Event()
        def slow(batch):
            entered.set()
            if not release.wait(3):
                raise TimeoutError()
            return [[1.,0.]]*len(batch)
        with LedgerStore(self.path) as writer, ThreadPoolExecutor(max_workers=2) as workers:
            encode=workers.submit(self.ledger.sync_index,"r",slow,"slow")
            self.assertTrue(entered.wait(3))
            mutate=workers.submit(writer.record_decision,"r","DISABLE","open",self.at+1,op_id="mute")
            release.set()
            self.assertEqual(encode.result()["retrieval_status"],"OK")
            mutate.result()
        self.ledger.sync_index("r",self.encoder)
        self.assertEqual(self.encoder.calls,[])
        with self.ledger.ledger_index.connection() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM span_vectors").fetchone()[0],0)
        decision=self.ledger.governance_log("r")[-1]["decision_id"]
        self.ledger.revoke_decision("r",decision,self.at+2,op_id="undo")
        self.ledger.sync_index("r",self.encoder)
        self.assertEqual(self.encoder.calls,[("栎色环放进瓷架。",)])

    def test_lazy_backfill_and_stale_epoch(self):
        self.put("one","蓝栓的编号为 KQ-19。")
        trace={}
        for expected in (1,0):
            result=self.ask("蓝栓的编号是什么？",embedder=self.encoder,trace=trace)
            self.assertIn("KQ-19",result.text)
            self.assertEqual(trace["passage_embed_calls"],expected)
        with self.ledger.ledger_index.connection() as conn:
            conn.execute("UPDATE idx_meta SET value='old' WHERE key='role_epoch:r'")
        self.ask("蓝栓的编号是什么？",trace=trace)
        self.assertTrue(trace["index_rebuilt"])

    def test_append_preserves_certified_vectors_across_epoch_change(self):
        self.put("old","蓝铜盘记录在西柜。")
        self.ledger.sync_index("r",self.encoder)
        self.encoder.calls.clear()
        self.put("new","青铜盘登记在北柜。")
        self.ledger.sync_index("r",self.encoder)
        self.assertEqual(self.encoder.calls,[("青铜盘登记在北柜。",)])
        with self.ledger.ledger_index.connection() as conn:
            rows=conn.execute("SELECT auth_epoch FROM span_vectors").fetchall()
            self.assertEqual(len(rows),2)
            self.assertEqual({r[0] for r in rows},{auth_epoch(self.ledger.store._db,"r")})

    def test_offline_recall_and_concurrent_latency(self):
        keys=[blake2s(str(n).encode(),digest_size=5).hexdigest() for n in range(32)]
        for n,key in enumerate(keys):
            self.put(key,f"Inspection {key} requires {n+2} mm only after drying.")
        self.ledger.sync_index("r",self.encoder)
        def run(item):
            n,key=item
            trace={}
            start=perf_counter()
            result=self.ask(f"What was recorded for inspection {key}?",trace=trace,embedder=self.encoder)
            elapsed=(perf_counter()-start)*1000
            ranked=[p for entry in trace["rrf_top"] for p in entry["ids"]]
            self.assertEqual(trace["passage_embed_calls"],0)
            return (key in ranked,key in result.proof_ids,
                    f"{key} requires {n+2} mm only after drying." in result.text,elapsed)
        with ThreadPoolExecutor(max_workers=2) as pool:
            values=list(pool.map(run,enumerate(keys)))
        recall,packed,complete=(sum(v[i] for v in values)/len(values) for i in range(3))
        p95=sorted(v[3] for v in values)[ceil(.95*len(values))-1]
        print(f"W2 synthetic recall@24={recall:.3f} packed={packed:.3f} complete={complete:.3f} p95={p95:.1f}ms")
        self.assertGreaterEqual(min(recall,packed,complete),.95)
        self.assertLess(p95,500)

    def test_strict_condition_filter_dual_mode_and_rpc(self):
        from persona_memory.ledger.rpc import dispatch
        self.put("ferry","I commute by ferry every weekday.")
        trace_open={}
        open_cue=self.ask("How do I commute during blizzards?",lang="en",trace=trace_open)
        self.assertFalse(trace_open["strict_condition_filter"])
        self.assertEqual(open_cue.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertIn("ferry",open_cue.text)
        self.assertIn("No confirmed record for the requested condition.",open_cue.text)
        self.assertEqual(open_cue.proof_ids,("ferry",))
        trace_strict={}
        strict_cue=self.ask("How do I commute during blizzards?",lang="en",trace=trace_strict,
                            strict_condition_filter=True)
        self.assertTrue(trace_strict["strict_condition_filter"])
        self.assertEqual(strict_cue.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertEqual(strict_cue.proof_ids,())
        ctx={"audience_context":"private","local_judgment":"ok","role_id":"r","session_id":"s","at":"2036-07-20T00:00:00+00:00"}
        rpc_open=dispatch(self.ledger.store,"ledger.prepare_cue",ctx,
                          {"recall_mode":"hybrid","text":"How do I commute during blizzards?",
                           "lang":"en","force_recall":True,"valid_at":self.at+10,"recorded_at":self.at+10})
        self.assertEqual(rpc_open["evidence_status"],"NO_CONFIRMED_RECORD")
        self.assertEqual(tuple(rpc_open["proof_ids"]),("ferry",))
        rpc_strict=dispatch(self.ledger.store,"ledger.prepare_cue",ctx,
                            {"recall_mode":"hybrid","text":"How do I commute during blizzards?",
                             "lang":"en","force_recall":True,"strict_condition_filter":True,
                             "valid_at":self.at+10,"recorded_at":self.at+10})
        self.assertEqual(rpc_strict["evidence_status"],"NO_CONFIRMED_RECORD")
        self.assertEqual(tuple(rpc_strict["proof_ids"]),())


