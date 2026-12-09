"""T03 tests use fictitious turns, event references, places and speakers."""
import unittest

from persona_memory.consolidation.sources import collect_turns, keys_for_lookup


AT = "2026-12-01T00:15:00+08:00"


def event(seq, text, **extra):
    return {"ref": f"s007/{seq}", "role_id": "test-role", "session_id": "s007",
            "turn": seq, "origin": "main", "completed": True, "speaker": "user",
            "at": AT, "text": text, **extra}


def batch(writable, overlap=None, **extra):
    return {"role_id": "test-role", "writable_turns": writable, "overlap_turns": overlap or [], **extra}


def cursor(seq):
    return {"session_id": "s007", "user_event_seq": seq}


class SourceTests(unittest.TestCase):
    def test_completed_host_envelope(self):
        envelope = {
            "method": "turn.append",
            "context": {"role_id": "test-role", "session_id": "s007", "origin": "main", "turn_id": "r2"},
            "payload": {"user_event_ref": "s007/18", "user_text": "看见白鹭。",
                        "assistant_event_ref": "s007/20", "assistant_text": "在湿地吗？",
                        "completed_at": AT, "tool_output": "隐藏测试标记"},
        }
        writable, overlap = collect_turns(batch([envelope]))
        self.assertEqual(overlap, [])
        self.assertEqual(writable, [{"ref": "s007/18", "text": "看见白鹭。", "at": AT,
                                     "session_id": "s007", "turn": "r2", "user_event_seq": 18,
                                     "assistant_text": "在湿地吗？"}])
        envelope["context"]["origin"] = "egg"
        envelope["payload"]["origin"] = "main"
        self.assertEqual(collect_turns(batch([envelope])), ([], []))

    def test_only_completed_main_public_users(self):
        metadata = [{"origin": "egg"}, {"origin": "worker"}, {"role_id": "other"},
                    {"completed": False}, {"public": False}, {"injected": True},
                    {"speaker": "assistant"}, {"speaker": "tool"}, {"source_type": "tool"},
                    {"role": "assistant"}, {"source": {"kind": "model"}}, {"source": {"kind": "tool"}},
                    {"source": {"kind": "user", "origin": "egg"}},
                    {"visibility": "private"}, {"status": "partial"}]
        withheld = [event(i, "隔离样本", **meta) for i, meta in enumerate(metadata)]
        allowed = event(50, "主线样本", assistant_text="助手公开答复")
        writable, _ = collect_turns(batch(withheld + [allowed]))
        self.assertEqual([(t["ref"], t["text"]) for t in writable], [("s007/50", "主线样本")])
        queries = keys_for_lookup(batch(withheld + [allowed]))
        self.assertNotIn("助手公开答复", str(queries))
        self.assertNotIn("隔离样本", str(queries))

    def test_cursor_freezes_range_with_two_read_only_turns(self):
        raw = [event(i, str(i)) for i in range(1, 9)]
        writable, overlap = collect_turns(batch(raw, [raw[2]], last_success_cursor=cursor(5), end_cursor=cursor(7)))
        self.assertEqual([row["ref"] for row in overlap], ["s007/4", "s007/5"])
        self.assertEqual([row["ref"] for row in writable], ["s007/6", "s007/7"])

    def test_overlap_precedence_and_conflicting_ref(self):
        first, second = event(10, "旧证据"), event(11, "新证据")
        self.assertEqual([len(rows) for rows in collect_turns(batch([first, second, second], [first]))], [1, 1])
        with self.assertRaisesRegex(ValueError, "conflicting copies"):
            collect_turns(batch([dict(first, text="另一句话")], [first]))
        with self.assertRaisesRegex(ValueError, "sequence"):
            collect_turns(batch([dict(first, user_event_seq=11)]))
        with self.assertRaisesRegex(ValueError, "timezone"):
            collect_turns(batch([dict(first, at="2026-12-01")]))

    def test_cursor_must_be_comparable(self):
        with self.assertRaisesRegex(ValueError, "cursor"):
            collect_turns(batch([event(1, "同一天")], end_cursor={"session_id": "different", "user_event_seq": 2}))
        with self.assertRaisesRegex(ValueError, "cursor"):
            collect_turns(batch([event(1, "第二个测试", ref="opaque-ref")], last_success_cursor=cursor(0)))

    def test_lookup_venue_attributes_cues_and_relative_date(self):
        q = keys_for_lookup(batch([event(124, "我上周二在松桥面馆吃饭，汤太咸。")],
                                  topic_catalog={"topics": [{"key": "饮食", "aliases": ["面馆"]}]}))
        self.assertEqual([s["asked_key"] for s in q], ["venue_name", "user_reported_taste"])
        self.assertTrue(all(s["entities"] == ["松桥面馆"] and s["topics"] == ["饮食"] for s in q))
        self.assertIn("汤太咸", q[0]["scene_cues"])
        self.assertEqual(q[0]["time_window"], {"from_inclusive": "2026-11-24T00:00:00+08:00",
                                               "to_exclusive": "2026-11-25T00:00:00+08:00"})

    def test_dish_and_user_have_separate_lookup_subjects(self):
        q = keys_for_lookup(batch([event(1, "我不吃辣。"), event(2, "这道菜不辣。")]))
        self.assertEqual(q[0]["must_not"], [{"subject": "user", "key": "preference", "value": "辣"}])
        self.assertEqual(q[1]["must_not"], [{"subject": "dish:current", "key": "flavor", "value": "辣"}])

    def test_history_looks_up_multiple_candidates_but_source_stays_current(self):
        q = keys_for_lookup(batch([event(23, "记牢那个。")],
                                  [event(21, "昨天去松桥面馆。"), event(22, "前天去松桥面馆。")]))
        self.assertEqual({s["user_evidence_ref"] for s in q}, {"s007/23"})
        self.assertEqual({s["time_window"]["from_inclusive"][:10] for s in q}, {"2026-11-29", "2026-11-30"})
        self.assertEqual(keys_for_lookup(batch([event(25, "嗯。")])), [])

    def test_employment_period_and_current_location_are_distinct_queries(self):
        q = keys_for_lookup(batch([event(41, "2019到2022年我在杭州工作。"), event(42, "我目前在杭州工作，已经三年。")]))
        self.assertEqual(q[0]["must"][0], {"subject": "user", "key": "work_location", "value": "杭州"})
        self.assertEqual(q[0]["time_window"]["from_inclusive"][:10], "2019-01-01")
        self.assertEqual(q[0]["time_window"]["to_exclusive"][:10], "2023-01-01")
        self.assertIsNone(q[1]["time_window"])


if __name__ == "__main__":
    unittest.main()
