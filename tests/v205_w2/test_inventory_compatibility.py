from _fixtures import Fixture


class Inventory(Fixture):
    def test_partial_keeps_lower_bound_and_query_prefixes_only(self):
        docs = ["昨天我烤了酸种面包。","今天我又烤了酸种面包。"]
        self.put("one",docs[0])
        self.sync()
        self.put("two",docs[1])
        batches = []
        def encoder(batch):
            batches.append(batch)
            return self.encode(batch)
        cue,t = self.recall("我烤了几次酸种面包？",online_query_only=True,embedder=encoder)
        self.assertEqual((cue.index_freshness,cue.retrieval_status),("PARTIAL","OK"))
        self.assertEqual(t["passage_embed_calls"],0)
        self.assertEqual(len(batches),1)
        self.assertFalse(set(docs).intersection(batches[0]))
        self.assertTrue(t["inventory_vector_incomplete"])
        self.assertEqual(t["inventory"]["inventory_state"],"LowerBound")
