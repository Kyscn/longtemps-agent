from w3_fixture import Fixture, fact


class Sources(Fixture):
    def test_two_fields_one_interval(self):
        text = "压机备件有连杆和轴销。"
        ids = self.put("unit",text,claims=[fact(text,"连杆"),fact(text,"轴销")])
        cue = self.ask("压机备件有什么？")
        self.assertEqual(cue.text.count(text),1)
        self.assertEqual(set(ids),set(cue.proof_ids))

    def test_two_intervals_same_turn(self):
        self.put("doc","深井巡检先断电。深井巡检要通风。")
        cue = self.ask("深井巡检有什么要求？")
        for term in ("断电","通风"):
            self.assertEqual(cue.text.count(term),1)
