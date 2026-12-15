from w3_fixture import Fixture


class Support(Fixture):
    def test_mismatched_place_despite_identical_embeddings(self):
        self.put("x","我在西园借了雨衣。")
        def near(batch):
            return [[1.,0.]]*len(batch)
        self.db.sync_index("r",near,"similar")
        for q in ("我在北园借了什么？","北园我借过什么？"):
            cue = self.ask(q,embedder=near,model_space="similar")
            self.assertEqual((cue.evidence_status,cue.proof_ids),("NO_CONFIRMED_RECORD",()))
        self.assertIn("雨衣",self.ask("我在西园借了什么？").text)

    def test_explicit_object_conflict(self):
        self.put("o","我把备用轮胎移到了地窖。")
        self.assertFalse(self.ask("我把旧画框移到哪里了？").proof_ids)

    def test_missing_field_is_distinct_from_absent_object(self):
        self.put("r","实验柜安装了滑轮。")
        cue = self.ask("实验柜重量是多少？")
        self.assertTrue(cue.proof_ids)
        self.assertIn("重量",cue.text)
        self.assertFalse(self.ask("编号QD-47的实验柜重量是多少？").proof_ids)
