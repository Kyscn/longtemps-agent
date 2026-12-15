from w3_fixture import Fixture
from persona_memory.ledger.recall_request import parse_request, retrieval_intent, self_query


class Routing(Fixture):
    def test_verify_and_definitions(self):
        self.put("x","值班证挂在外墙。")
        self.assertTrue(self.ask("劳驾查查值班证的去向。").proof_ids)
        self.assertEqual(self.trace["trigger"],"VERIFY")
        self.assertFalse(self_query(parse_request("值班证跑哪去了？")))
        self.assertEqual(self.ask("几何学是什么？").mode,"RECALL_SILENT")
        self.assertEqual(retrieval_intent(parse_request("请盘点实际参加了几次？")).trigger,"INVENTORY")

    def test_implicit_permission_is_not_reopened(self):
        self.put("r","档案室印章压在底层。")
        self.hide("r","SILENT_SCOPE",scope_rule=dict(v=2,target_topic="印章",allow_self_query=True))
        self.assertFalse(self.ask("烦请查查印章的去向。").proof_ids)
