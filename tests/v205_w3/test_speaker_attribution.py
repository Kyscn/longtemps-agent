from w3_fixture import Fixture
from persona_memory.ledger.disclosure import ReadFrame


class Attribution(Fixture):
    def test_parallel_roles_and_revoke(self):
        self.put("a","我在影院看了纪录片。","assistant")
        self.put("b","我在影院看了音乐剧。")
        with self.db._transaction() as db:
            frame = ReadFrame(db,"r",200,200,audience_context="private",session_id="s")
            self.assertFalse(frame.authorized_assistant_spans())
            self.assertEqual([s.turn_id for s in frame.authorized_spans()],["b"])
        q = "你在影院看了什么？"
        own = self.ask(q)
        self.assertEqual(own.proof_ids,("a",))
        self.assertIn("[助手原文｜非用户陈述]",own.text)
        self.assertNotIn("[用户",own.text)
        self.assertEqual(self.ask("我在影院看了什么？").proof_ids,("b",))
        self.assertEqual(self.ask("你当时说了什么？").proof_ids,("a",))
        self.hide("a")
        self.assertFalse(self.ask(q).proof_ids)
