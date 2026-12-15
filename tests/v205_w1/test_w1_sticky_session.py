from _fixtures import Fixture, OPEN


class Sticky(Fixture):
    def test_return_to_previous_session(self):
        self.put("a","请保密，乌墨瓷珠在柜里。")
        self.put("b","换个话题，去公园。")
        self.put("c","好呀。",speaker="assistant")
        self.put("d","我在河边画速写。",session="new")
        self.reopen()
        self.assertTrue(self.ledger.governed_recent_context("r","new",self.now,**OPEN))
        for text, sid in (("哪年去过国外？","s"),("还记得乌墨瓷珠吗？","new")):
            self.assertEqual(self.recall(text, session_id=sid)[0].mode,"COMPLY_SILENT")
        self.assertFalse(self.calls)
        self.put("e","开始整理工具。",paragraph_boundary=True)
        self.assertEqual([x["turn_id"] for x in self.ledger.governed_recent_context("r","s",self.now,**OPEN)],["e"])
