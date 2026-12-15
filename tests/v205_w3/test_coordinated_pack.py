from w3_fixture import Fixture, ALL, replace


class Budget(Fixture):
    def test_two_minima_win_over_expensive_leader(self):
        self.put("a","实验校准合格，"+"程序正常，"*7+"归档。")
        self.put("b","实验校准合格，室温稳定。")
        self.put("c","实验校准合格，湿度稳定。")
        q = "实验校准合格了吗？"
        budget = len(("[用户原文]实验校准合格，"+"程序正常，"*7+"归档。").encode())
        first = self.ask(q,replace(ALL,coordinated_pack=False),byte_budget=budget)
        second = self.ask(q,byte_budget=budget)
        self.assertEqual(first.proof_ids,("a",))
        self.assertEqual(set(second.proof_ids),{"b","c"})
        self.assertLessEqual(len(second.text.encode()),budget)

    def test_no_partial_decimals(self):
        self.put("z","量具偏差不得高于0.00031毫米。")
        cue = self.ask("量具偏差的要求是什么？",byte_budget=34)
        self.assertEqual((cue.evidence_status,cue.proof_ids),("INCOMPLETE_EVIDENCE",()))
