from unittest.mock import patch
from _fixtures import Fixture


class Derived(Fixture):
    def test_preserve_public_vector_without_encoding(self):
        self.put("t1","我的杯子在柜里。")
        self.sync()
        self.assertEqual(self.calls,["我的杯子在柜里。"])
        self.calls.clear()
        self.put("t2","请保密。")
        with patch.object(self.ledger.ledger_index,"connection",side_effect=AssertionError):
            cue, trace=self.recall()
        self.assertEqual((cue.mode,cue.text,cue.proof_ids,cue.hot_tail),("COMPLY_SILENT","",(),()))
        for key, value in dict(retrieval_status="POLICY_BLOCKED",query_embed_calls=0,
                               passage_embed_calls=0,index_rebuilt=False,ranking=[]).items():
            self.assertEqual(trace[key],value)
        self.sync()
        self.assertEqual(self.calls,[])
        with self.ledger.ledger_index.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM span_vectors").fetchone()[0],1)

    def test_obsolete_policy_cannot_retain_vectors(self):
        self.put("t","送货日是周四。")
        self.sync()
        with self.ledger.ledger_index.connection() as db:
            db.execute("UPDATE idx_meta SET value='[12]' WHERE key='role_epoch:r'")
        self.put("s","请保密。")
        self.calls.clear()
        self.sync()
        self.assertEqual(self.calls,["送货日是周四。"])

    def test_hidden_middle_parent_cannot_retarget_an_earlier_proposal(self):
        self.put("p","扣环可以用碧玉，也可以用紫砂。",speaker="assistant")
        self.put("hidden","扣环可以用黑玛瑙，也可以用白松石。",speaker="assistant",local_judgment="error")
        self.put("yes","就选后一个吧。",paragraph_boundary=True)
        self.sync()
        self.assertNotIn("白松石",repr(self.calls))
        self.assertNotIn("就选后一个",repr(self.calls))
        result=self.ledger.governed_recent_context("r","s",self.now,audience_context="private")
        self.assertNotIn("yes",[r["turn_id"] for r in result])
        self.assertNotIn("白松石",repr(result))
