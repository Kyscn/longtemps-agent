from w3_fixture import Fixture


class Semantic(Fixture):
    def test_paraphrase_fault_and_absence(self):
        self.put("h","入冬以后烤红薯。")
        self.put("i","上个月在家装灯。")
        q = "寒季准备了什么点心？"
        def encoder(batch):
            return [[1.,0.] if s==q or "红薯" in s else [0.,1.] for s in batch]
        self.db.sync_index("r",encoder,"concept")
        self.assertEqual(self.ask(q,embedder=encoder,model_space="concept").proof_ids,("h",))
        self.assertFalse(self.ask(q).proof_ids)
        def timeout(batch):
            raise TimeoutError
        self.assertIn("红薯",self.ask("红薯怎么做的？",embedder=timeout,model_space="concept").text)
        self.assertEqual(self.trace["retrieval_status"],"DEGRADED_LEXICAL")
