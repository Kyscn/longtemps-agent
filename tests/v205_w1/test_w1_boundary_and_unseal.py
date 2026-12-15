from _fixtures import Fixture, OPEN
from persona_memory.ledger.disclosure import ReadFrame, _LOCAL_AUDIT


class Boundary(Fixture):
    def test_targeted_local_only(self):
        self.put("a","请保密。")
        self.put("b","有个蓝标签。")
        self.put("c","需要保密。",paragraph_boundary=True)
        self.assertEqual(self.recall()[0].mode,"COMPLY_SILENT")
        g=self.ledger
        g.record_decision("r","SILENT_SCOPE","b",self.now+1,op_id="grant",
                          scope_rule=dict(v=2,op="audience_unseal",audience_context="private"))
        grant=g.governance_log("r")[-1]["decision_id"]
        def audit(**opts):
            with g._transaction() as db:
                return [s.turn_id for s in ReadFrame(db,"r",self.now+10,self.now+10,
                    _access=_LOCAL_AUDIT,**opts).authorized_spans()]
        self.assertEqual(audit(**OPEN),["b"])
        self.assertEqual(audit(),[])
        self.sync()
        self.empty_index()
        g.revoke_decision("r",grant,self.now+2,op_id="undo")
        self.assertEqual(audit(**OPEN),[])
