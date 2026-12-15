from w3_fixture import Fixture


class Question(Fixture):
    def test_pair_and_budget(self):
        self.put("q","陶艺课几点开始？","assistant")
        self.put("a","上午九点半。")
        cue = self.ask("陶艺课几点开始？")
        self.assertEqual(cue.proof_ids,("q","a"))
        self.assertEqual(self.trace["ranking"][0],["q","a"])
        self.assertEqual(cue.text,"[助手提问]陶艺课几点开始？\n[用户回答]上午九点半。")
        tiny = self.ask("陶艺课几点开始？",byte_budget=len(cue.text.encode())-1)
        self.assertEqual((tiny.evidence_status,tiny.proof_ids),("INCOMPLETE_EVIDENCE",()))

    def test_predicate_alone_cannot_select_a_question(self):
        self.put("t","管弦乐团几点排练？","assistant")
        self.put("r","晚上七点。")
        self.assertNotIn("助手提问",self.ask("合唱队几点排练？").text)

    def test_nonanswers(self):
        for i,reply in enumerate(("嗯。","我不知道。","可能八点。","换话题，八点吃饭。","你说几点？","明天再说。")):
            self.put("q"+str(i),"班车几点开？","assistant")
            self.put("a"+str(i),reply)
        self.assertNotIn("助手提问",self.ask("班车几点开？").text)
