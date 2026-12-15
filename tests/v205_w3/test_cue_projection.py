from w3_fixture import ALL, Fixture, fact, replace


class Projection(Fixture):
    def test_supported_tie_and_nonliteral_cue(self):
        for key,site in (("a","后勤"),("b","行政")):
            text = f"我到{site}交付报表。"
            self.put(key,text,claims=[fact(text,"报表","work","霜降" if key=="b" else "白露")])
        q = "霜降，交付报表的记录还记得吗？"
        self.assertEqual(self.ask(q,replace(ALL,governed_cues=False),max_groups=1).proof_ids,("a.0",))
        result = self.ask(q,max_groups=1)
        self.assertEqual(result.proof_ids,("b.0",))
        self.assertNotIn("霜降",result.text)
        self.assertEqual(self.trace["channels"]["context"]["count"],1)
        self.ask("初霜降临时我交付报表了吗？")
        self.assertEqual(self.trace["channels"]["context"]["count"],0)
        self.assertFalse(self.ask("霜降，还记得吗？").proof_ids)

    def test_unclassified_has_no_search_hub(self):
        text = "我验收了基础设施。"
        self.put("z",text,claims=[fact(text,"设施",cue="试用期")])
        self.ask("试用期，验收了什么？")
        self.assertEqual(self.trace["channels"]["context"]["count"],0)
