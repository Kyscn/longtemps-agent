"""Fictional paired inputs for T04's local vector supplement."""

import json
import unittest

from persona_memory.retrieval.vector import search


class FixtureEncoder:
    name = "fictional-fixed-vectors"
    version = "1"

    def __init__(self):
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        # The held-back utterance and this toy paraphrase share no Chinese bigram.
        vectors = [[1, 0] if text in ("想看飞羽", "到柳湾赏鸟") else [0, 1] for text in texts]
        return {"vectors": vectors, "usage": {"input_tokens": 17}}


def memory(key, text, revision=1):
    return {"memory_id": key, "revision": revision, "role_id": "fiction", "body": text}


class VectorSearchTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"query_text": "想看飞羽", "entities": [], "topics": []}
        self.pool = [
            {"memory": memory("z", "到柳湾赏鸟")},
            {"memory": memory("a", "到柳湾赏鸟")},
            {"memory": memory("no", "这次泡桂花茶")},
        ]

    def test_paired_toggle_sends_only_scoped_text_and_ranks_stable_ids(self):
        encoder = FixtureEncoder()
        off, baseline = search(self.spec, reversed(self.pool), enabled=False, provider=encoder, limit=1)
        self.assertEqual(({}, [], 0), (off, encoder.calls, baseline["encoded_texts"]))
        on, vector = search(self.spec, self.pool, provider=encoder, limit=1)
        self.assertEqual([(("a", 1), 1)], list(on.items()))
        self.assertEqual([["想看飞羽", "到柳湾赏鸟", "这次泡桂花茶", "到柳湾赏鸟"]], encoder.calls)
        self.assertEqual(vector["input_sha256"], baseline["input_sha256"])
        self.assertEqual((4, 17, 1), (vector["encoded_texts"], vector["embedding_input_tokens"],
                                      vector["hit_count"]))
        self.assertGreaterEqual(vector["elapsed_ms"], vector["encode_ms"])
        self.assertNotIn("柳湾", json.dumps(vector, ensure_ascii=False))

    def test_fingerprint_changes_with_text_revision_or_query(self):
        def signature(q, rows):
            return search(q, rows, enabled=False)[1]["input_sha256"]
        self.assertEqual(4, len({
            signature(self.spec, [memory("a", "到柳湾赏鸟")]),
            signature(self.spec, [memory("a", "到山顶看云")]),
            signature(self.spec, [memory("a", "到柳湾赏鸟", 2)]),
            signature({"query_text": "去看云"}, [memory("a", "到柳湾赏鸟")]),
        }))

    def test_local_chinese_two_character_overlap_with_structured_query_fallback(self):
        rows = [memory("positive", "柳湾"), memory("unrelated", "莲浦")]
        hits, metrics = search({"entities": ["柳湾"]}, rows)
        self.assertEqual({("positive", 1): 1}, hits)
        self.assertEqual(("character-ngrams", 0), (metrics["provider"], metrics["embedding_input_tokens"]))

    def test_empty_pool_query_or_limit_never_encodes(self):
        encoder = FixtureEncoder()
        for spec, pool, limit in (({}, self.pool, 12), (self.spec, [], 12), (self.spec, self.pool, 0)):
            hits, metrics = search(spec, pool, provider=encoder, limit=limit)
            self.assertEqual(({}, 0), (hits, metrics["encoded_texts"]))
        self.assertEqual([], encoder.calls)

    def test_conflicting_snapshots_and_mixed_roles_rejected_before_encoding(self):
        encoder = FixtureEncoder()
        for other in (memory("z", "不同正文"), {**memory("other", "私有内容"), "role_id": "other"}):
            with self.assertRaises(ValueError):
                search(self.spec, [*self.pool, other], provider=encoder)
        self.assertEqual([], encoder.calls)

    def test_encoder_cannot_add_results(self):
        class UnexpectedOutput(FixtureEncoder):
            def encode(self, texts):
                return [[1, 0]] * (len(texts) + 1)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            search(self.spec, self.pool, provider=UnexpectedOutput())

    def test_malformed_numeric_provider_rejected(self):
        for answer in ([[1, 0], [1]], [[1], [float("nan")]], [[1], {0: 1}]):
            class InvalidEncoder(FixtureEncoder):
                def encode(self, texts):
                    return answer
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                search(self.spec, self.pool[:1], provider=InvalidEncoder())
