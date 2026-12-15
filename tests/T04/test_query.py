import json
import unittest
from pathlib import Path

from persona_memory.retrieval.query import build_query, prefetchable


PROJECT = Path(__file__).resolve().parents[2]
SHARED = json.loads((PROJECT / "tests/fixtures/shared_acceptance_samples.json").read_text("utf-8"))
AT = SHARED["clock"]["initial"]


class QueryTests(unittest.TestCase):
    def test_shared_query_derived_from_text_and_clock(self):
        expected = SHARED["query_example"]
        spec = build_query("上周那家汤太咸的店叫什么？", {"at": AT, "user_evidence_ref": "s007/130"}, [])
        self.assertEqual({k: spec[k] for k in expected}, expected)
        self.assertFalse(prefetchable(spec))

    def test_open_prefetch_two_character_alias_and_negation(self):
        q = build_query("今晚不吃辣，帮我选一道菜。", {}, [])
        self.assertEqual(q["topics"], ["饮食"])
        self.assertEqual(q["must_not"], SHARED["relevance"]["must_not"])
        self.assertTrue(prefetchable(q))
        self.assertIsNone(q["time_window"])
        self.assertEqual(build_query("聊聊观鸟", {}, [])["topics"], ["自然观察"])
        self.assertFalse(prefetchable(build_query("我去观鸟了", {}, [])))

    def test_current_text_overrides_opposite_flavor_slot(self):
        spicy = SHARED["relevance"]["must_not"]
        for text in ("今天不吃辣", "今晚别推荐辣菜", "我平时爱吃辣，今天不吃辣"):
            with self.subTest(text=text):
                q = build_query(text, {"must": spicy}, [])
                self.assertEqual((q["must"], q["must_not"]), ([], spicy))
        self.assertEqual(build_query("今晚想吃辣", {"must_not": spicy}, [])["must"], spicy)
        self.assertEqual(build_query("我平时喜欢吃辣", {}, [])["must"], [])

    def test_latest_two_public_turns_and_exclusion_of_private_rows(self):
        history = [
            {"user_text": "我去了石坪面馆。"},
            {"user_text": "我在松桥面馆吃饭。", "assistant_text": "汤太咸。"},
            {"user_text": "谢谢。"},
            {"origin": "egg", "user_text": "去了隐溪面馆。"},
            {"role": "tool", "text": "工具结果：青石面馆。"},
            {"visibility": "private", "user_text": "去了静舟面馆。"},
        ]
        q = build_query("那家店叫什么？", {}, history)
        self.assertEqual((q["entities"], q["scene_cues"]), (["松桥面馆"], ["汤太咸"]))
        self.assertNotIn("reference_unresolved", q)
        self.assertEqual(build_query("聊聊算法", {}, history)["entities"], [])

    def test_plain_message_pairs_each_count_as_one_turn(self):
        rows = [
            {"role": "user", "content": "在月湾书店看书。"},
            {"role": "assistant", "content": "那里安静。"},
            {"role": "user", "content": "昨天在石坪面馆吃饭。"},
            {"role": "assistant", "content": "汤太咸。"},
            {"role": "user", "content": "谢谢你。"},
            {"role": "assistant", "content": "好的。"},
        ]
        self.assertEqual(build_query("那家店叫什么？", {}, rows)["entities"], ["石坪面馆"])

    def test_store_completed_turn_and_subject_hint(self):
        stored = {"origin": "main", "speaker": "user", "text": "这周想散心。",
                  "user_text": "这周想散心。", "assistant_text": "提到清和桥面馆，汤太咸。",
                  "completed": True, "completed_at": AT, "turn": 2, "turn_seq": 2,
                  "user_event_ref": "s-fiction/1", "assistant_event_ref": "s-fiction/2"}
        slots = {"asked_subject": "meal:fiction", "source": "private-value",
                 "recent_public": [{"user_text": "提到影湖面馆。"}], "trace": "private-value"}
        q = build_query("那家店叫什么？", slots, [stored])
        self.assertEqual(q["entities"], ["清和桥面馆"])
        self.assertEqual(q["scene_cues"], ["汤太咸"])
        self.assertEqual(q["asked_subject"], "meal:fiction")
        self.assertNotIn("private-value", str(q))
        self.assertNotIn("影湖", str(q))

    def test_ambiguous_and_missing_reference(self):
        turns = [{"user_text": "在石坪面馆吃饭。"}, {"user_text": "在松桥面馆吃饭，汤太咸。"}]
        q = build_query("那家店叫什么？", {}, turns)
        self.assertTrue(q["reference_unresolved"])
        self.assertEqual(q["entities"], [])
        self.assertTrue(build_query("那家店叫什么？", {}, [])["reference_unresolved"])
        q = build_query("那家汤太咸的店叫什么？", {}, turns)
        self.assertEqual(q["entities"], ["松桥面馆"])

    def test_two_unnamed_meals_are_separate_scene_candidates(self):
        from persona_memory.retrieval.api import select

        turns = [{"user_text": "在一家面馆吃饭，汤太咸。"},
                 {"user_text": "又在一家面馆吃饭，面太辣。"}]
        spec = build_query("那家店叫什么？", {}, turns)
        self.assertTrue(spec["reference_unresolved"])
        self.assertEqual((spec["entities"], spec["scene_cues"]), ([], []))
        # Even a row mentioning both details cannot turn an ambiguous referent into direct evidence.
        memory = {**SHARED["memory"], "body": "用户在松桥面馆吃饭，汤太咸，面太辣。"}
        row = {"memory": memory, "score": {"raw": 47, "tier": "P2"}}
        graded = select(spec, [row], [], [], {}, {"at": AT})
        self.assertLessEqual(graded["trace"]["candidates"][0]["grade"], 1)
        narrowed = build_query("那家汤太咸的店叫什么？", {}, turns)
        self.assertEqual(narrowed["scene_cues"], ["汤太咸"])
        self.assertNotIn("reference_unresolved", narrowed)

    def test_venue_recommendation_keeps_proactive_tier_limits(self):
        from persona_memory.retrieval.api import select

        slots = {"intent": "exact", "asked_key": "venue_name"}
        row = {"memory": SHARED["memory"], "score": {"raw": 47, "tier": "P2"}}
        for text in ("推荐哪家面馆？", "帮我选一家餐厅。", "上次汤太咸，今晚推荐哪家面馆？", "哪家面馆好吃？"):
            with self.subTest(text=text):
                spec = build_query(text, slots, [])
                self.assertEqual((spec["intent"], spec["asked_key"]), ("open", None))
                self.assertTrue(prefetchable(spec))
                self.assertEqual(select(spec, [row], [], [], {}, {"at": AT})["public_items"], [])
        for text in ("上次去哪家面馆？", "上次推荐哪家面馆？", "昨天推荐的那家面馆叫什么？"):
            with self.subTest(text=text):
                spec = build_query(text, {"at": AT}, [])
                self.assertEqual((spec["intent"], spec["asked_key"]), ("exact", "venue_name"))
                self.assertFalse(prefetchable(spec))

    def test_only_public_topics_and_no_heldout_alias(self):
        probe = SHARED["growth"]["paraphrased_probe"]
        self.assertEqual(build_query(probe, {}, [])["topics"], [])
        q = build_query(probe, {"intent": "standing_rule", "topics": ["算法与数据结构", "未发布"]}, [])
        self.assertEqual(q["topics"], ["算法与数据结构"])
        self.assertEqual(q["intent"], "standing_rule")
        self.assertFalse(prefetchable(q))
        self.assertTrue(prefetchable(build_query("讲讲算法", {}, [])))

    def test_unrecognized_and_exact_questions_do_not_prefetch(self):
        self.assertFalse(prefetchable(build_query("随便说点什么？", {"topics": ["饮食"]}, [])))
        q = build_query("今晚吃什么？", {"intent": "exact", "asked_key": "venue_name",
                                   "access": {"scope": "archive_scoped"}, "allowed_tiers": ["P2"]}, [])
        self.assertEqual((q["intent"], q["asked_key"]), ("open", None))
        self.assertNotIn("access", q)
        self.assertNotIn("allowed_tiers", q)
        self.assertFalse(prefetchable(build_query("上周二那家面馆的店名是什么？", {"at": AT}, [])))

    def test_period_dates_and_ranges(self):
        examples = [
            ("上周二做了什么？", "2026-11-24", "2026-11-25"),
            ("上个月有哪些事？", "2026-11-01", "2026-12-01"),
            ("最近3天有哪些事？", "2026-11-29", "2026-12-02"),
            ("2026年11月24日到2026年11月26日做了什么？", "2026-11-24", "2026-11-27"),
            ("上周呢？", "2026-11-23", "2026-11-30"),
        ]
        for text, start, end in examples:
            with self.subTest(text=text):
                q = build_query(text, {"at": AT}, [])
                self.assertEqual(q["intent"], "period")
                self.assertEqual(q["time_window"], {"from_inclusive": start + "T00:00:00+08:00",
                                                   "to_exclusive": end + "T00:00:00+08:00"})
                self.assertFalse(prefetchable(q))

    def test_missing_clock_and_malformed_window_mark_unknown(self):
        for slots in ({}, {"at": "2026-12-01T10:00:00"}, {"time_window": {"from_inclusive": AT}}):
            q = build_query("上周做过什么？", slots, [])
            self.assertTrue(q["time_unresolved"])
            self.assertIsNone(q["time_window"])
        window = SHARED["query_example"]["time_window"]
        self.assertEqual(build_query("上周做过什么？", {"time_window": window}, [])["time_window"], window)
        self.assertTrue(build_query("2026-02-30做过什么？", {"at": AT}, [])["time_unresolved"])

    def test_shared_event_clue_comes_from_utterance(self):
        q = build_query("我们上次一起去青湾湿地看鸟群。", {}, [])
        self.assertTrue(q["shared_event_reference"])
        self.assertEqual((q["entities"], q["scene_cues"]), (["青湾湿地"], ["鸟群"]))
        q = build_query("周末想出去走走。", {"shared_event_reference": True}, [])
        self.assertNotIn("shared_event_reference", q)
