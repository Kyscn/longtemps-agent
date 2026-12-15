"""Each old inherited-lock assertion has a named source-scoped safety test."""
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"v205_w1"))
from _fixtures import Fixture, OPEN
from persona_memory.ledger import RawSpanInput, EventAtomInput
from persona_memory.ledger.disclosure import ReadFrame, _LOCAL_AUDIT
from persona_memory.ledger.rpc import dispatch


class Replacement(Fixture):
    def recent(self,session="s"):
        return [x["turn_id"] for x in self.ledger.governed_recent_context("r",session,self.now,**OPEN)]

    def audit(self,**auth):
        with self.ledger._transaction() as db:
            return [s.turn_id for s in ReadFrame(db,"r",self.now,self.now,
                    _access=_LOCAL_AUDIT,**auth).authorized_spans()]

    def grant(self):
        self.now+=1
        self.ledger.record_decision("r","SILENT_SCOPE","a",self.now,op_id="one",
            scope_rule=dict(v=2,op="audience_unseal",audience_context="private"))
        return self.ledger.governance_log("r")[-1]["decision_id"]

    def test_targeted_local_only(self):
        self.put("a","请保密。")
        self.put("b","标签为蓝色。")
        self.put("c","需要保密。",paragraph_boundary=True)
        self.grant()
        self.assertEqual(self.audit(**OPEN),["a","b"])
        self.assertEqual(self.audit(),[])
        self.sync()
        self.assertEqual(self.calls,["标签为蓝色。"])

    def test_preserve_public_vector_without_encoding(self):
        self.put("a","水壶在桌上。")
        self.sync()
        self.calls.clear()
        self.put("b","请保密。")
        cue,trace=self.recall(local_judgment="error")
        self.assertEqual((cue.mode,cue.text,cue.proof_ids,cue.hot_tail),("COMPLY_SILENT","",(),()))
        self.assertEqual(trace["retrieval_status"],"POLICY_BLOCKED")
        self.sync()
        self.assertEqual(self.calls,[])
        with self.ledger.ledger_index.connection() as db:
            self.assertEqual(db.execute("select count(*) from span_vectors").fetchone()[0],1)

    def test_no_capture_no_history_leak(self):
        self.put("a","这段别记")
        self.assertFalse(self.ledger.store._db.execute("SELECT 1 FROM v2_raw_spans").fetchone())
        self.put("b","紫色书签请保密。")
        for text in ("这段别记","请保密。"):
            self.assertFalse(self.ledger.extraction_request("r","s",self.now,text,**OPEN)["messages"])
        sent=self.ledger.extraction_messages("r","s",self.now,"明天出发。",**OPEN)
        self.assertIn("明天出发",str(sent))
        self.assertNotIn("紫色书签",str(sent))

    def test_context_is_required(self):
        self.put("a","请保密。")
        c=dict(role_id="r",session_id="s",at="2034-01-01T00:00:00Z")
        def locked(ctx,**payload):
            return dispatch(self.ledger.store,"ledger.privacy",{**c,**ctx},dict(text="吃饭了吗？",**payload))["locked"]
        self.assertTrue(locked({},**OPEN))
        self.assertTrue(locked(dict(audience_context="private")))
        self.assertFalse(locked(OPEN))
        self.assertTrue(locked(OPEN,local_judgment="offline"))

    def test_atomic_metadata(self):
        with patch.object(self.ledger,"_append_privacy_marker",side_effect=OSError):
            with self.assertRaises(OSError): self.put("bad","请保密。")
        self.assertFalse(self.ledger.store._db.execute("select 1 from v2_raw_spans").fetchone())
        span=self.put("t","水壶。",audience_context=None)
        marker,=self.ledger.governance_log("r")
        self.assertEqual(marker["op_id"],"privacy:"+hashlib.sha256(b"t").hexdigest())
        self.assertIsNone(marker["reason_text"])
        self.assertEqual(marker["created_at"],span.created_at)
        self.assertEqual(json.loads(marker["scope_rule"]),dict(v=2,op="turn_privacy",restricted=True,causes=["audience"]))
        self.ledger.ingest_span("r",span)
        self.assertEqual(len(self.ledger.governance_log("r")),1)
        with self.assertRaises(ValueError): self.ledger.ingest_span("r",span,**OPEN)

    def test_return_to_previous_session(self):
        self.put("a","请保密，紫陶糖罐在柜里。")
        self.put("b","换个话题，去公园。")
        self.put("c","河边画画。",session="new")
        self.reopen()
        self.assertEqual(self.recent("new"),["c"])
        self.assertEqual(self.recent(),["b"])
        self.assertNotIn("紫陶糖罐",str(self.recall()[0]))

    def test_interjection_continuations_all_exits_and_restart(self):
        self.put("a","掌心花纹请保密。")
        self.put("b","哦，午饭吃面。")
        self.reopen()
        self.assertEqual(self.recent(),["b"])
        self.assertEqual(self.recall(audience_context=None)[0].mode,"COMPLY_SILENT")
        self.sync()
        self.assertNotIn("掌心花纹",str(self.calls))
        self.assertNotIn("掌心花纹",str(self.ledger.extraction_messages("r","s",self.now,"天晴了。",**OPEN)))

    def test_pivot_back_reference_and_session_reset(self):
        self.put("a","红漆木匣在阁楼，请保密。")
        self.put("b","红漆木匣展览在周六。",session="other")
        self.assertEqual(self.recent("other"),["b"])
        self.assertNotIn("阁楼",str(self.recall("红漆木匣在哪？",session_id="other")[0]))
        self.assertFalse(self.ledger.extraction_messages("r","other",self.now,"明天呢？",audience_context="bystander_present"))

    def test_tombstone_and_disable_opening(self):
        self.put("a","纸轮藏在箱底，请保密。")
        self.put("b","中午见。")
        for action in ("DISABLE","TOMBSTONE_DELETE"):
            self.now+=10
            self.ledger.record_decision("r",action,"a",self.now,op_id=action)
            self.assertEqual(self.recent(),["b"])
        self.reopen()
        self.assertEqual(self.recall(audience_context=None)[0].mode,"COMPLY_SILENT")
        self.assertNotIn("anchors",self.ledger.governance_log("r")[-1]["scope_rule"])

    def test_legacy_source_and_external_reference(self):
        self.ledger.ingest_external_span("r",RawSpanInput("ext","s","说明",self.now,"ext","external","external_web"),**OPEN)
        text="试件周一到货"
        self.put("old",text,events=[EventAtomInput(0,len(text),text,"state","arrival","part",text,
            self.now,self.now,external_ref_span_id="ext")],local_judgment="offline")
        for auth in (OPEN,{},dict(audience_context="bystander_present")):
            self.assertIsNone(self.ledger.read_external_ref("r","old.0",self.now,self.now,**auth))
            self.assertIsNone(self.ledger.lookup_span_pointers("r","old",self.now,self.now,**auth).full_text)
            self.assertFalse(self.ledger.read_snapshot("r",self.now,self.now,**auth).directory)

    def test_targeted_grant_and_revocation(self):
        self.put("a","请保密。")
        self.put("b","请保密第二句。")
        token=self.grant()
        self.assertEqual(self.audit(**OPEN),["a"])
        self.assertEqual(self.recent(),[])
        self.now+=1
        self.ledger.revoke_decision("r",token,self.now,op_id="undo")
        self.assertEqual(self.audit(**OPEN),[])
        self.sync()
        self.empty_index()

    def test_self_contained_question_reads_open_memory_without_leaking_private_segment(self):
        self.put("a","我的钥匙放在抽屉里。")
        self.put("b","请保密，红色钻戒。")
        self.sync()
        self.assertEqual(self.calls,["我的钥匙放在抽屉里。"])
        cue,_=self.recall("我的钥匙放在哪？")
        self.assertNotEqual(cue.mode,"COMPLY_SILENT")
        self.assertNotIn("红色钻戒",str(cue))
        self.assertEqual(self.recent(),["a"])

    def test_generic_scaffolding_does_not_cross_session_block(self):
        self.put("a","我每天看书，请保密。")
        self.put("b","我每天看书一小时。",session="second")
        self.put("c","早上出发。",session="second")
        self.assertEqual(self.recent("second"),["b","c"])
        self.assertFalse(self.recent())

    def test_persistent_index_and_dual_audience(self):
        self.put("a","我的杯子在门边。")
        self.put("b","请保密，金色釉盘。")
        self.put("c","那件事先搁一搁。")
        self.sync()
        self.assertNotIn("金色釉盘",str(self.calls))
        self.reopen()
        self.assertEqual(self.recent(),["a","c"])
        self.assertEqual(self.recall(audience_context="bystander_present")[0].mode,"COMPLY_SILENT")
        with self.ledger.ledger_index.connection() as db:
            self.assertEqual(db.execute("pragma journal_mode").fetchone()[0],"wal")
            self.assertEqual({x[0] for x in db.execute("select turn_id from indexed_spans")},{"a","c"})

    def test_restriction_does_not_inherit_into_unrelated_or_other_role_turns(self):
        self.put("a","请保密。")
        self.put("b","那件事先搁一搁。")
        self.ledger.ingest_span("other",RawSpanInput("a","s","那件事先搁一搁。",self.now,"a"),**OPEN)
        with self.ledger._transaction() as db:
            for role,expected in (("r",{"a"}),("other",set())):
                self.assertEqual(ReadFrame(db,role,self.now,self.now,**OPEN)._audience_restricted_turns,expected)
