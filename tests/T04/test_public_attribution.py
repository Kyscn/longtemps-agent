import unittest

from persona_memory.retrieval.api import select, serialize_public_item
from persona_memory.retrieval.material import render


class PublicAttributionTests(unittest.TestCase):
    def test_projection_names_the_message_speaker_without_rewriting_a_quote(self):
        detail = {"grade": 2, "field_keys": ["body"]}
        for speaker, label, body in (
            ("assistant", "助手发言", "我把画板放到了廊下。"),
            ("user", "用户发言", "我把画板放到了廊下。"),
            ("user", "用户发言", "邻居说：“我把画板放到了廊下。”"),
            ("assistant", "助手发言", "白绳放在了柜子里。"),
        ):
            with self.subTest(speaker=speaker, body=body):
                memory = {"source": {"speaker": speaker}, "body": body}
                item, _ = render(memory, detail, {}, [])
                self.assertEqual(item, {"speaker": speaker, "text": f"〔{label}〕{body}"})
        item, _ = render({"speaker": "assistant", "source": {"speaker": "user"}, "body": "我投了票。"},
                         detail, {}, [])
        self.assertEqual(item["speaker"], "unknown")
        self.assertIn("发言人未核实", item["text"])

    def test_author_label_and_project_share_the_exact_serialized_byte_budget(self):
        memory = {"role_id": "demo", "memory_id": "r", "revision": 1, "status": "current", "storage": "active",
                  "kind": "event", "body": "我把画板放到了廊下。", "source": {"speaker": "assistant",
                  "ref": "art/one", "project_name": "手作"}, "topics": ["手作"]}
        row = {"memory": memory, "score": {"tier": "P1", "raw": 70}, "matched_fields": ["topic"]}
        spec = {"intent": "open", "query_text": "聊聊手作。", "topics": ["手作"]}
        opts = {"role_id": "demo", "at": "2026-01-10T12:00:00Z"}
        def run(spec, budget):
            return select(spec, [row], [], [], budget, opts)
        first = run(spec, {})
        item, = first["public_items"]
        self.assertEqual(item["text"],"〔助手发言〕我把画板放到了廊下。")
        cost = len("【已核实记忆约束｜场景：手作】\n助手：我把画板放到了廊下。".encode("utf8"))
        self.assertEqual(first["token_count"], cost)
        self.assertEqual(run(spec, {"used_tokens": 600 - cost})["public_items"], [item])
        self.assertEqual(run(spec, {"used_tokens": 601 - cost})["public_items"], [])
        blocked = run({**spec, "requires_user_witness": True}, {})
        self.assertEqual(blocked["trace"]["candidates"], [])
        self.assertEqual(blocked["public_items"], [])

    def test_verified_quote_keeps_the_original_author_separate_from_its_messenger(self):
        literal = "先量架子的高度"
        detail = {"grade": 2, "field_keys": ["body"], "reasons": ["verified_quoted_utterance"]}
        for messenger, author, source_label, expected in (
            ("user", "third_party", "第三方原话（由用户转述）", "第三方（third_party）"),
            ("assistant", "user", "用户原话（由助手转述）", "用户本人（user）"),
            ("assistant", "assistant", "助手发言", "助手本人（assistant）"),
            ("user", None, "用户发言", "原发言人未能核实"),
        ):
            body = "当时留下的发言里提到“" + literal + "”。"
            memory = {"body": body, "source": {"speaker": messenger}, "quote_author": author}
            item, _ = render(memory, detail, {"quoted_utterance": literal}, [])
            self.assertEqual(item["text"], f"〔{source_label}〕{body}\n引号里的原话出自：{expected}。")
            self.assertEqual(item["speaker"], messenger)

    def test_overheard_first_person_quote_leads_with_its_author_in_public_bytes(self):
        literal = "我会先把绳结松开"
        body = f"我听到木工师傅亲口说「{literal}」。"
        item, _ = render({"body": body, "speaker": "user", "quote_author": "third_party"},
                         {"grade": 2, "field_keys": ["body"], "reasons": ["verified_quoted_utterance"]},
                         {"quoted_utterance": literal}, [])
        self.assertTrue(item["text"].startswith("〔第三方原话（由用户转述）〕"))
        self.assertIn(body, item["text"])
        self.assertEqual(item["speaker"], "user")
        self.assertLessEqual(len(serialize_public_item(item).encode("utf-8")), 600)
