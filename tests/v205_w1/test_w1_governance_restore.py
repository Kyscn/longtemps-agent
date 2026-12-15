from _fixtures import Fixture, OPEN
from persona_memory.ledger import LedgerStore
from persona_memory.ledger.governance import active_silent_scopes


class Restore(Fixture):
    def test_replay_after_ids_shift(self):
        span=self.put("a","储物柜有蓝色标签。",audience_context=None)
        g=self.ledger
        marker,=g.governance_log("r")
        for op in ("turn_privacy","paragraph_boundary"):
            with self.assertRaises(ValueError):
                g.record_decision("r","SILENT_SCOPE","a",self.now,op_id="x",scope_rule=dict(v=2,op=op))
        with self.assertRaises(ValueError):
            g.revoke_decision("r",marker["decision_id"],self.now+1,op_id="bad")
        g.record_decision("r","SILENT_SCOPE","a",self.now+2,op_id="grant",
                          scope_rule=dict(v=2,op="audience_unseal",audience_context="private"))
        g.revoke_decision("r",g.governance_log("r")[-1]["decision_id"],self.now+3,op_id="withdraw")
        with LedgerStore(":memory:") as cold:
            cold.record_decision("other","DISABLE","z",1,op_id="shift")
            cold.ingest_span("r",span,**OPEN)
            cold.replay_governance_after_restore("r",g.governance_log("r"))
            self.assertFalse(cold.governed_recent_context("r","s",self.now+10,**OPEN))
            with cold._transaction() as db:
                self.assertFalse(list(active_silent_scopes(db,"r",self.now+10,self.now+10,audience_context="private")))
            self.assertNotEqual(cold.governance_log("r")[0]["decision_id"],marker["decision_id"])

    def test_invalid_boundary_is_atomic(self):
        self.put("a","请保密。")
        self.put("b","下午去公园。",paragraph_boundary=True)
        rows=self.ledger.governance_log("r")
        rows[-1]["target_turn_id"]="a"
        with self.assertRaises(ValueError):
            self.ledger.replay_governance_after_restore("r",rows)
