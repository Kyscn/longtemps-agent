from _fixtures import Fixture, OPEN


class Extraction(Fixture):
    def test_no_capture_no_history_leak(self):
        g=self.ledger
        for text in ("这段别记","请保密。"):
            self.assertEqual(g.extraction_request("r","s",self.now,text,**OPEN)["messages"],[])
        self.put("x","这段别记")
        self.assertFalse(g.store._db.execute("SELECT 1 FROM v2_raw_spans").fetchone())
        self.put("a","请保密，青色书签在床头。")
        query="明天要出发。"
        self.assertFalse(g.extraction_messages("r","s",self.now,query,**OPEN))
        messages=g.extraction_messages("r","s",self.now,query,paragraph_boundary=True,**OPEN)
        self.assertIn(query,str(messages))
        self.assertNotIn("青色书签",str(messages))
