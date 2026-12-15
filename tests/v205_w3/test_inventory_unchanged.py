from w3_fixture import Fixture, RetrievalPolicy


class Inventory(Fixture):
    def test_collection_preserves_witness_and_trace(self):
        self.put("m","周二参加过研讨会。")
        self.put("n","周三又参加了研讨会。")
        for q in ("我参加了几次研讨会？","我一共参加过几场研讨会？"):
            old = self.ask(q,RetrievalPolicy())
            before = (self.trace["inventory"],self.trace.get("ranking"))
            new = self.ask(q)
            self.assertEqual((old.text,old.proof_ids),(new.text,new.proof_ids))
            self.assertEqual(before,(self.trace["inventory"],self.trace.get("ranking")))
