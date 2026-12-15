from w3_fixture import Fixture


class Cuts(Fixture):
    def test_original_intervening_row_and_unknown_tombstone(self):
        self.put("q","音乐会几点开演？","assistant")
        self.put("gap","我的休息日是周五。")
        self.put("a","晚上八点。")
        for action in ("DISABLE","TOMBSTONE_DELETE"):
            self.hide("gap",action)
            self.assertFalse(self.ask("音乐会几点开演？").proof_ids)

    def test_session_and_endpoint(self):
        self.put("q","夜校几点开课？","assistant")
        self.put("other","上午七点。",session="other")
        self.assertFalse(self.ask("夜校几点开课？").proof_ids)
        self.put("a","晚上七点。")
        self.assertTrue(self.ask("夜校几点开课？").proof_ids)
        self.hide("a")
        self.assertFalse(self.ask("夜校几点开课？").proof_ids)

    def test_hidden_antecedent(self):
        self.put("u","我拿走了公章。")
        self.put("v","它在床底。")
        self.hide("u")
        self.assertNotIn("床底",self.ask("公章放在哪？").text)
