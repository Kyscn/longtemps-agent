from w3_fixture import Fixture
from persona_memory.ledger.recall_request import quantity_kind,parse_request


class Quantities(Fixture):
    def test_free_classifier_and_date(self):
        self.put("a","3月8日我向总务处寄了五封信。")
        self.put("b","3月7日我向总务处寄了三封信。")
        self.assertEqual(self.ask("3月8日向总务处寄了几封信？").proof_ids,("a",))
        self.assertNotIn("inventory",self.trace)
        self.assertFalse(self.ask("3月8日向总务处寄了几箱信？").proof_ids)

    def test_frequency_and_cumulative_remain_inventory(self):
        self.put("c","昨天移交了八个花盆。")
        self.ask("我一共移交了几个花盆？")
        self.assertIn("inventory",self.trace)
        for q in ("3月8日我向学校寄了几次信？","3月8日我向学校累计寄了几封信？","我去过几处博物馆？"):
            self.assertNotEqual(quantity_kind(parse_request(q)),"OBJECT_AMOUNT")
