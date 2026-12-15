from w3_fixture import Fixture, fact
from persona_memory.ledger.fusion import tie_ranks, merged_weight


class Scale(Fixture):
    def test_ties_and_overlapping_terms(self):
        self.assertEqual(dict(tie_ranks({9:.7,3:.7,4:.4})),{3:1,9:1,4:3})
        self.assertEqual(merged_weight("微型计算机",{"微型","型计","计算","算机"},
                                        dict(微型=.2,型计=.4,计算=.6,算机=.8)),.8)

    def test_rare_literal_outside_first_page(self):
        for i in range(31):
            text = f"2月3日纪检组验收第{i}批材料。"
            self.put(str(i),text,claims=[fact(text,"纪检组")])
        self.put("rare","2月3日纪检组验收了隔声层。")
        self.assertEqual(self.ask("2月3日纪检组验收的隔声层在哪？",max_groups=1).proof_ids,("rare",))
        self.assertEqual(self.trace["ranking"][0],["rare"])
        self.assertEqual(self.ask("2月3日纪检组验收的隔声层在哪？").proof_ids,("rare",))
