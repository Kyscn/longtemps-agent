"""Exercise selection and turn-state handoff with fictional observations and rules."""

import unittest

from persona_memory.retrieval.api import build_query, select


OPTIONS = {"role_id": "fiction-birder", "session_id": "s4", "turn_id": "t9",
           "at": "2027-01-15T10:00:00+08:00", "token_counter": len, "counter_name": "test-characters"}
TOPIC = "自然观察"
SITE = "银湾观鸟台"


def candidate(key, kind, raw, *, topic=TOPIC, body=None, **fields):
    # Fixed score snapshots exercise selection independently of the T01 formula.
    memory = {"memory_id": key, "role_id": OPTIONS["role_id"], "revision": 1,
              "kind": kind, "status": "current", "storage": "active",
              "source": {"session_id": "fictional-source", "user_event_seq": 7},
              "body": body or f"在{SITE}记下了{key}。", "topics": [topic], "entities": [SITE],
              **fields}
    return {"memory": memory, "score": {"raw": raw, "tier": "P0" if raw >= 90 else "P1" if raw >= 60 else "P2",
                                        "archive_candidate": raw < 30}}


def rule(key, raw, topic="算法与数据结构", **extra):
    return candidate(key, "agreement", raw, topic=topic, entities=[], agreement_mode="standing",
                     applicable_topics=[topic], rule_action=f"解释时做{key}。", body=f"解释时做{key}。", **extra)


def event(key, raw, date="2026-12-17", scene="白鹭归巢"):
    return candidate(key, "event", raw, event_date=date, body=f"在{SITE}看到了{scene}，留下{key}记录。")


def choose(spec, candidates=(), standing=(), seen=(), budget=None, **opts):
    return select(spec, candidates, standing, seen, budget or {}, dict(OPTIONS, **opts))


def ids(selection):
    return [row["memory_id"] for row in selection["seen_updates"]]


def trace_for(selection, key):
    return next(row for row in selection["trace"]["candidates"] if row["memory_id"] == key)


class SelectionRulesTests(unittest.TestCase):
    def test_t05_profile_coverage_leaves_new_rule_date_available(self):
        from persona_memory.persona.api import render_profile

        role = OPTIONS["role_id"]
        action = "以后叫我青禾。"
        name = rule("称呼", 82, scope="every_turn", event_date="2026-12-28")
        m = name["memory"]
        m.update(topics=[], applicable_topics=[], rule_action=action, source={"ref": "f/6"},
                 body="2026-12-28，用户约定以后叫我青禾。")
        topic = rule("先举例", 39)
        entry = {"scope": "every_turn", "text": action, "topics": [], "source_refs": ["f/6"],
                 "memory_ids": ["称呼"], "memory_revisions": {"称呼": 1}}
        published = render_profile({
            "role_id": role, "memories": {"称呼": m, "先举例": topic["memory"]},
            "topic_table": {"version": "v1.0", "topics": [{"key": "算法与数据结构", "aliases": ["算法"]}]},
            "evidence": {"f/6": {"role_id": role, "session_id": "f", "turn_id": "6",
                                "speaker": "user", "origin": "main", "text": action}},
            "profiles": {"current": {"entries": [entry]}},
        }, OPTIONS["at"])
        self.assertEqual(published["text"], action)
        self.assertEqual(published["rule_topics"], ["算法与数据结构"])
        bound = [{**s, **{k: OPTIONS[k] for k in ("role_id", "session_id", "turn_id")}}
                 for s in published["covered"]]
        self.assertEqual(bound[0]["fields"], ["action"])
        result = choose(build_query("是哪天约定这个称呼的？", {}, []), standing=[name, topic], seen=bound)
        self.assertEqual(result["public_items"], [{"text": "日期是2026-12-28。", "speaker": "user", "date":"2026-12-28"}])
        self.assertEqual(result["seen_updates"][0]["fields"], ["event_date"])

    def test_applicable_rules_take_real_seats_and_report_overflow(self):
        spec = build_query("红黑树怎么旋转？", {"topics": ["算法与数据结构"]}, [])
        rules = [rule("简例", 43), rule("图示", 42), rule("回顾", 41)]
        high = candidate("高分偏好", "preference", 99, topic="算法与数据结构", pinned=True)
        result = choose(spec, [high, rules[0]], rules, budget={"max_items": 2})
        self.assertEqual(ids(result), ["简例", "图示"])
        self.assertEqual(result["trace"]["standing_overflow"], ["回顾"])
        self.assertEqual(trace_for(result, "高分偏好")["decision"], "item_limit")
        self.assertEqual(len(result["public_items"]), 2)
        self.assertTrue(all(set(item) == {"speaker", "text"} for item in result["public_items"]))
        self.assertEqual(result["public_items"][0]["text"], "解释时做简例。")

    def test_rule_too_large_can_leave_space_for_a_short_rule(self):
        spec = {"intent": "open", "topics": ["算法与数据结构"]}
        result = choose(spec, standing=[rule("长规则", 70), rule("短规则", 60)],
                        token_counter=lambda text: 601 if "长规则" in text else 12)
        self.assertEqual(ids(result), ["短规则"])
        self.assertEqual(result["token_count"], 12)
        self.assertEqual(result["trace"]["standing_overflow"], ["长规则"])
        self.assertEqual(trace_for(result, "长规则")["decision"], "token_limit")

    def test_profile_covered_and_inapplicable_rules_do_not_use_seats(self):
        spec = {"intent": "open", "topics": ["算法与数据结构"]}
        standing = [rule("已载入", 72), rule("另一话题", 80, topic=TOPIC),
                    rule("被撤回", 90, status="revoked"), rule("本次执行", 35)]
        seen = [{**{k: OPTIONS[k] for k in ("role_id", "session_id", "turn_id")},
                 "memory_id": "已载入", "revision": 1, "fields": ["body"]}]
        result = choose(spec, standing=standing, seen=seen, budget={"max_items": 1})
        self.assertEqual(ids(result), ["本次执行"])
        self.assertEqual(result["trace"]["standing_overflow"], [])
        self.assertEqual(trace_for(result, "已载入")["decision"], "covered_or_no_public_fields")

    def test_open_preference_and_ordinary_agreement_share_two_places(self):
        spec = {"intent": "open", "topics": [TOPIC], "entities": [SITE]}
        candidates = [candidate("观察偏好", "preference", 96), candidate("看潮约定", "agreement", 95, agreement_mode="ordinary"),
                      candidate("次选偏好", "preference", 94), candidate("板桥", "fact", 86),
                      candidate("上游", "fact", 85), event("旧观察", 88, "2026-12-16T09:59:59+08:00"),
                      event("三十天", 61, "2026-12-16T10:00:00+08:00")]
        result = choose(spec, candidates)
        self.assertEqual(ids(result), ["观察偏好", "看潮约定", "三十天", "旧观察"])
        self.assertEqual(trace_for(result, "三十天")["bucket"], "recent_event")
        self.assertEqual(trace_for(result, "旧观察")["bucket"], "other")
        self.assertEqual(trace_for(result, "次选偏好")["decision"], "preference_agreement_limit")
        # A tool call on the same turn carries the previous bucket counts even
        # when a different candidate appears in its shortlist.
        early = choose(dict(spec, prefetch_eligible=True), candidates[:2], phase="prefetch")
        later = choose(spec, candidates[2:], seen=early["seen_updates"],
                       budget={"used_items": len(early["public_items"]), "used_tokens": early["token_count"]})
        self.assertNotIn("次选偏好", ids(later))
        self.assertIn("三十天", ids(later))
        self.assertEqual(len(ids(early)) + len(ids(later)), 4)

    def test_baseline_filtered_p2_and_scoped_scene_trial(self):
        specific = {"intent": "open", "topics": [TOPIC], "entities": [SITE], "scene_cues": ["白鹭归巢"]}
        birds = event("归巢记录", 23)
        self.assertEqual(choose(specific, [birds])["public_items"], [])
        enabled = choose(specific, [birds], proactive_p2=True)
        self.assertEqual(ids(enabled), ["归巢记录"])
        self.assertTrue(enabled["seen_updates"][0]["proactive_p2"])
        self.assertIn("白鹭归巢", enabled["public_items"][0]["text"])
        general = {"intent": "open", "topics": [TOPIC], "query_text": "周末想出去走走。"}
        self.assertEqual(choose(general, [birds], proactive_p2=True)["public_items"], [])
        archived = {"memory": dict(birds["memory"], storage="archived"), "score": birds["score"]}
        self.assertEqual(choose(specific, [archived], proactive_p2=True)["public_items"], [])

    def test_unique_shared_event_requires_positive_completeness_and_no_competing_event(self):
        spec = {"intent": "open", "topics": [TOPIC], "entities": [SITE], "shared_event_reference": True}
        first, second = event("去年深秋", 43), event("今冬初雪", 42)
        self.assertEqual(choose(spec, [first], proactive_p2=True)["public_items"], [])
        complete = choose(spec, [first], proactive_p2=True, scene_pool_complete=True)
        self.assertEqual(ids(complete), ["去年深秋"])
        verified = choose(spec, [first], proactive_p2=True, unique_event_ids=["去年深秋"])
        self.assertEqual(ids(verified), ["去年深秋"])
        ambiguous = choose(spec, [first, second], proactive_p2=True, scene_pool_complete=True)
        self.assertEqual(ambiguous["public_items"], [])
        no_shared_ref = choose(dict(spec, shared_event_reference=False), [first], proactive_p2=True,
                               scene_pool_complete=True)
        self.assertEqual(no_shared_ref["public_items"], [])

    def test_prefetch_and_tool_share_one_proactive_p2_place(self):
        spec = {"intent": "open", "topics": [TOPIC], "entities": [SITE], "scene_cues": ["白鹭归巢"],
                "prefetch_eligible": True}
        first, second = event("甲次", 38), event("乙次", 37)
        early = choose(spec, [first], proactive_p2=True, phase="prefetch")
        self.assertEqual(ids(early), ["甲次"])
        later = choose(spec, [first, second], proactive_p2=True, seen=early["seen_updates"],
                       budget={"used_items": 1, "used_tokens": early["token_count"]})
        self.assertEqual(later["public_items"], [])
        self.assertEqual(trace_for(later, "乙次")["decision"], "proactive_p2_limit")
        # A different turn starts its own seen/budget scope.
        next_turn = choose(spec, [second], proactive_p2=True, seen=early["seen_updates"], turn_id="t10")
        self.assertEqual(ids(next_turn), ["乙次"])

    def test_five_irrelevant_pins_remain_management_only_with_zero_recall(self):
        pins = [candidate(f"置顶{i}", "fact", 100, topic="工坊", entities=["月陶工坊"], pinned=True)
                for i in range(5)]
        spec = {"intent": "exact", "topics": [TOPIC], "entities": [SITE], "asked_key": "location"}
        result = choose(spec, pins)
        self.assertEqual(result["public_items"], [])
        self.assertEqual(result["seen_updates"], [])
        self.assertEqual(result["token_count"], 0)
        self.assertEqual(result["trace"]["pin_review_topics"], ["工坊"])
        self.assertTrue(all(c["grade"] == 0 for c in result["trace"]["candidates"]))
