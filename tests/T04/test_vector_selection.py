"""Paired vector runs through the same selector used by the service (fictional data)."""

import json
import unittest

from persona_memory.retrieval.api import build_query, select
from persona_memory.sessions.api import authorize, transition


AT = "2026-12-01T16:00:00+08:00"
CTX = {"role_id": "fiction-role", "session_id": "fiction-session", "turn_id": "turn-17",
       "origin": "main", "at": AT}
BUDGET = {"max_items": 4, "max_tokens": 600, "used_items": 0, "used_tokens": 0}


def row(key, text, revision=1, **fields):
    memory = {"role_id": CTX["role_id"], "memory_id": key, "revision": revision, "kind": "event",
              "status": "current", "storage": "active", "source": {"ref": "fixture/" + key},
              "body": text, **fields}
    return {"memory": memory, "score": {"tier": "P1", "raw": 73, "archive_candidate": False}}


def vector_replay():
    """The default offline provider, with the same authorized inputs in both arms."""
    spec = build_query("聊聊岚岸赏鸟。", {}, [])
    pool = [row("bird", "岚岸赏鸟。"), row("tea", "茶室品茗。")]
    options = {**CTX, "phase": "tool", "mode": "main", "scope": "active"}
    report = {"query_spec": spec, "authorized_pool": pool, "options": options, "budget": BUDGET}
    for name, enabled in (("disabled", False), ("enabled", True)):
        report[name] = select(spec, [], [], [], BUDGET,
                              {**options, "vector_pool": pool, "vector_enabled": enabled})
    return report


class RecordingEncoder:
    """Its first vector is the question. Only the fictional bird story is similar."""
    name = "fixture-recording"
    version = "1"

    def __init__(self):
        self.calls = []

    def encode(self, texts):
        self.calls.append(tuple(texts))
        return [[1, 0], *([1, 0] if "岚岸" in text else [0, 1] for text in texts[1:])]


class VectorSelectionTests(unittest.TestCase):
    def test_documented_pair_runs_without_a_model_or_installed_embeddings(self):
        pair = vector_replay()
        off, on = [pair[k]["trace"]["vector"] for k in ("disabled", "enabled")]
        self.assertEqual(off["input_sha256"], on["input_sha256"])
        self.assertEqual((off["encoded_texts"], on["encoded_texts"]), (0, 3))
        self.assertEqual(pair["disabled"]["public_items"], [])
        self.assertEqual(pair["enabled"]["seen_updates"][0]["memory_id"], "bird")
        self.assertEqual(pair["enabled"]["trace"]["candidates"][0]["grade"], 1)

    def test_paired_supplement_is_partial_and_only_latest_permitted_rows_get_encoded(self):
        spec = {"intent": "open", "query_text": "听说有什么和飞羽有关的活动？", "topics": [],
                "entities": [], "must": [], "must_not": [], "scene_cues": []}
        # A stale lexical hit is superseded by a newer vector-pool snapshot.
        lexical = [row("bird", "旧版本已经撤下。"), row("withdrawn", "此旧正文也要屏蔽。")]
        current = "我们到岚岸赏鸟。"
        other = "我们在仿晴镇下棋。"
        pool = [
            row("bird", current, revision=2),
            row("bird", "其他角色的最新版本。", revision=9, role_id="unrelated"),
            row("withdrawn", "撤回后不可见。", revision=2, status="revoked"),
            row("archived", "未授权的存封正文。", storage="archived"),
            row("outdated", "到期即不可见。", valid_to=AT), row("other", other),
        ]
        encoder = RecordingEncoder()
        options = {**CTX, "phase": "tool", "mode": "main", "scope": "active",
                   "vector_provider": encoder, "vector_pool": pool}
        off = select(spec, lexical, [], [], BUDGET, {**options, "vector_enabled": False})
        self.assertEqual([], encoder.calls)
        self.assertEqual([], off["public_items"])
        on = select(spec, lexical, [], [], BUDGET, {**options, "vector_enabled": True})
        self.assertEqual([(spec["query_text"], current, other)], encoder.calls)
        off_metrics, on_metrics = (result["trace"]["vector"] for result in (off, on))
        self.assertEqual(off_metrics["input_sha256"], on_metrics["input_sha256"])
        self.assertEqual((2, 0, 3), (on_metrics["authorized_documents"], off_metrics["encoded_texts"],
                                     on_metrics["encoded_texts"]))
        self.assertEqual([{"speaker": "user", "text": current}], on["public_items"])
        self.assertEqual(len(on["trace"]["candidates"]), 1)
        trace = on["trace"]["candidates"][0]
        self.assertEqual(("bird", 2, 1, ["vector"]),
                         (trace["memory_id"], trace["revision"], trace["grade"], trace["sources"]))
        self.assertEqual(on["seen_updates"][0]["revision"], 2)

    def test_archive_canary_only_reaches_bound_deep_material_even_without_entity_slots(self):
        target = "fiction/102"
        marker = "FICTION_BOUND_CANARY_704"
        user_text = "请深度回忆那件事。"
        event = {**CTX, "speaker": "user", "user_text": user_text, "turn_seq": 17,
                 "target_event_id": target, "user_event_ref": "fiction/117"}
        binding = transition(None, event, AT)
        permission = authorize(binding, {**event, "scope": "archive_scoped", "purpose": "deep_reply"}, AT)
        self.assertTrue(permission["allowed"])
        spec = build_query(user_text, {"intent": "exact", "at": AT}, [])
        self.assertFalse(spec["entities"])
        authorized = row("bird-case", marker, source={"ref": target}, storage="archived")
        authorized["matched_fields"] = ["authorized_target"]
        sibling = row("sibling", "FICTION_UNBOUND_800", storage="archived")
        for mode, scope, ids, should_see_target in (
            ("main", "active", [], False), ("egg", "active", [], False),
            ("main", permission["scope"], ["bird-case"], False),
            ("deep", "active", ["bird-case"], False),
            ("deep", permission["scope"], [], False),
            ("deep", permission["scope"], ["bird-case"], True),
        ):
            with self.subTest(mode=mode, scope=scope, archive_ids=ids):
                encoder = RecordingEncoder()
                options = {**CTX, "mode": mode, "phase": "tool", "scope": scope, "archive_ids": ids,
                           "vector_enabled": True, "vector_provider": encoder, "vector_pool": [sibling]}
                selected = select(spec, [authorized], [], [], BUDGET, options)
                public = json.dumps(selected["public_items"])
                self.assertNotIn("FICTION_UNBOUND_800", json.dumps([selected, encoder.calls]))
                if should_see_target:
                    self.assertIn(marker, public)
                    self.assertEqual(encoder.calls, [(user_text, marker)])
                    result = selected["trace"]["candidates"][0]
                    self.assertEqual(result["grade"], 2)
                    self.assertIn("authorized_target", result["sources"])
                    self.assertIn("matched_bound_event", result["reasons"])
                else:
                    self.assertEqual([], selected["public_items"])
                    self.assertEqual([], encoder.calls)
                    self.assertEqual([], selected["trace"]["candidates"])
