from w3_fixture import Fixture, fact, replace


class Boundaries(Fixture):
    def test_independent_release_is_not_a_window(self):
        a,b,c = "葛先生负责。","配电室暗记为冰晶。","该处的插座放在低柜。"
        self.put("x",a+b+c,claims=[fact(b,"冰晶"),fact(c,"插座")])
        self.hide("x",target_event_id="x.0")
        cue = self.ask("插座是谁负责，放在哪里？")
        self.assertNotIn("冰晶",cue.text)
        self.assertNotIn("葛先生",cue.text)
        self.assertEqual(cue.proof_ids,("x.1",))
        self.assertIn("插座",cue.text)
        self.assertNotIn(c,cue.text)
        quoted = self.ask("插座放置的原句是什么？")
        self.assertIn("低柜",quoted.text)
        self.assertNotIn("冰晶",quoted.text)
        self.assertNotIn("葛先生",quoted.text)

    def test_field_cannot_bridge_excluded_clause(self):
        a,b,c = "制冷机已检验。","传闻机身涂色。","重量为四吨。"
        self.put("z",a+b+c,claims=[fact(a,"制冷机"),replace(fact(b,"涂色"),stance="fiction")])
        cue = self.ask("制冷机重量是多少？")
        self.assertNotIn("涂色",cue.text)
        self.assertNotIn("四吨",cue.text)
