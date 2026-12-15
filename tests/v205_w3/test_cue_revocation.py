from w3_fixture import Fixture, fact


class Detach(Fixture):
    def test_immediate_detachment_and_disable(self):
        text = "我整理年度预算。"
        self.put("z",text,claims=[fact(text,"年度预算","work","equinox")])
        q = "EQUINOX，年度预算怎么处理了？"
        self.assertTrue(self.ask(q).proof_ids)
        self.assertEqual(self.trace["channels"]["context"]["count"],1)
        self.hide("z",target_event_id="z.0",scope_rule=dict(v=2,op="detach_cue",axis="episode",cue_key="equinox"))
        self.assertTrue(self.ask(q).proof_ids)
        self.assertEqual(self.trace["channels"]["context"]["count"],0)
        self.hide("z")
        self.assertFalse(self.ask(q).proof_ids)
        self.assertNotIn("z.0",str(self.trace))
