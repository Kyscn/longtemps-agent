"""Public-interface budget and idempotency checks with fictional records."""

import copy
import json
from pathlib import Path
import unittest

from persona_memory.retrieval.api import build_query, select


SHARED = json.loads((Path(__file__).resolve().parents[2] / "tests/fixtures/shared_acceptance_samples.json").read_text("utf-8"))
CTX = {"role_id": "role-a", "session_id": "fiction-s", "turn_id": "fiction-t"}
AT = SHARED["clock"]["initial"]


def restaurant(number, revision=1, storage="active"):
    memory = copy.deepcopy(SHARED["memory"])
    mid = f"fiction-{number}"
    name = f"纸船{number}号面馆"
    if revision > 1:
        name = f"新桥{number}号面馆"
    memory.update(memory_id=mid, revision=revision, storage=storage,
                  body=f"上周在{name}吃饭。", entities=[name])
    memory["attributes"] = [{"subject": "meal:" + mid, "key": "venue_name", "value": name,
                             "polarity": "affirmed", "evidence": f"fiction/{number}"}]
    return {"memory": memory, "score": {"raw": 75, "tier": "P1", "archive_candidate": False}}


def run_select(rows, *, text="店名是什么？", phase="tool", mode="main", budget=None,
               seen=(), counter=len, options=None):
    settings = {**CTX, "at": AT, "phase": phase, "mode": mode, "token_counter": counter,
                "allowed_tiers": ["P0", "P1", "P2"]}
    if mode == "deep":
        settings.update(scope="archive_scoped", archive_ids=[r["memory"]["memory_id"] for r in rows])
    settings.update(options or {})
    return select(build_query(text, {"at": AT}, []), rows, [], seen, budget or {}, settings)


def payload(count, cost):
    return {"used_items": count, "used_tokens": cost}


class SelectionBudgetTests(unittest.TestCase):
    def test_main_and_deep_hard_caps_including_exact_last_token(self):
        for mode, limit, tokens, storage in [("main", 4, 600, "active"), ("deep", 6, 900, "archived")]:
            rows = [restaurant(i, storage=storage) for i in range(8)]
            for requested in ({}, {"max_items": 100, "max_tokens": 10000}):
                with self.subTest(mode=mode, requested=requested):
                    result = run_select(rows, mode=mode, budget=requested, counter=lambda _: 150)
                    self.assertEqual((len(result["public_items"]), result["token_count"]), (limit, tokens))
                    self.assertEqual(len(result["seen_updates"]), limit)
            with self.subTest(mode=mode, edge="one token over"):
                result = run_select(rows, mode=mode, counter=lambda _: 151)
                self.assertEqual(len(result["public_items"]), limit - 1)
                self.assertEqual(result["token_count"], 151 * (limit - 1))

    def test_tighter_budget_and_spent_capacity(self):
        rows = [restaurant(i) for i in range(5)]
        examples = [
            ({"max_items": 2, "max_tokens": 120, **payload(1, 60)}, 1),
            ({"max_items": 2, "max_tokens": 120, **payload(1, 61)}, 0),
            (payload(3, 540), 1), (payload(3, 541), 0),
            (payload(4, 0), 0), (payload(0, 600), 0), (payload(7, 1000), 0),
        ]
        for budget, n in examples:
            with self.subTest(budget=budget):
                result = run_select(rows, budget=budget, counter=lambda _: 60)
                self.assertEqual((len(result["public_items"]), result["token_count"]), (n, n * 60))

    def test_reject_invalid_counter_and_budget(self):
        rows = [restaurant(1)]
        for name, value in [("used_items", -1), ("max_tokens", True), ("used_tokens", 1.5)]:
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                run_select(rows, budget={name: value})
        for invalid in (-1, False, 1.5):
            with self.subTest(counter_result=invalid), self.assertRaises(ValueError):
                run_select(rows, counter=lambda _: invalid)

    def test_exact_prefetch_is_empty_and_open_prefetch_accumulates_to_two(self):
        rows = [restaurant(i) for i in range(8)]
        explicit = run_select(rows, phase="prefetch", counter=lambda _: 10)
        self.assertEqual((explicit["public_items"], explicit["seen_updates"], explicit["token_count"]), ([], [], 0))
        seen = []
        tokens = 0
        for batch, n in [(rows[:1], 1), (rows[1:4], 1), (rows[4:7], 0)]:
            pre = run_select(batch, text="今晚吃什么？", phase="prefetch", seen=seen,
                             budget=payload(len(seen), tokens), counter=lambda _: 10)
            self.assertEqual(len(pre["seen_updates"]), n)
            seen.extend(pre["seen_updates"])
            tokens += pre["token_count"]
        self.assertEqual(tokens, 20)
        result = run_select(rows, seen=seen, budget=payload(2, tokens), counter=lambda _: 10)
        prior_ids = {r["memory_id"] for r in seen}
        new_ids = {r["memory_id"] for r in result["seen_updates"]}
        self.assertEqual(len(new_ids), 2)
        self.assertTrue(new_ids.isdisjoint(prior_ids))
        self.assertEqual(result["token_count"], 20)

    def test_short_profile_then_tool_only_adds_date_and_dedups_revision(self):
        row = restaurant(1)
        profile = [{**CTX, "memory_id": "fiction-1", "revision": 1, "fields": ["venue_name"]}]
        duplicate = run_select([row, row], seen=profile)
        self.assertEqual((duplicate["public_items"], duplicate["seen_updates"], duplicate["token_count"]), ([], [], 0))
        date_only = run_select([row, row], seen=profile, text="那次用餐是哪一天？")
        self.assertEqual(len(date_only["public_items"]), 1)
        item = date_only["public_items"][0]
        self.assertIn("2026-11-24", str(item))
        self.assertNotIn("纸船1号面馆", str(item))
        self.assertEqual(date_only["seen_updates"][0]["fields"], ["event_date"])
        self.assertTrue(set(item) <= {"text", "speaker", "date"})
        combined = profile + date_only["seen_updates"]
        again = run_select([row], text="那次用餐是哪一天？", seen=combined,
                           budget=payload(1, date_only["token_count"]))
        self.assertEqual((again["public_items"], again["token_count"]), ([], 0))
        newer = run_select([row, restaurant(1, revision=2)], seen=combined)
        self.assertEqual([r["revision"] for r in newer["seen_updates"]], [2])
        self.assertIn("新桥1号面馆", newer["public_items"][0]["text"])

    def test_seen_for_different_role_session_or_turn_is_not_shared(self):
        row = restaurant(1)
        seen = [{**CTX, "memory_id": "fiction-1", "revision": 1, "fields": ["venue_name"]}]
        for field in CTX:
            with self.subTest(field=field):
                other = [{**seen[0], field: "fiction-other"}]
                result = run_select([row], seen=other)
                self.assertEqual(len(result["public_items"]), 1)
                self.assertEqual({k: result["seen_updates"][0][k] for k in CTX}, CTX)
        self.assertEqual(run_select([row], seen=seen)["public_items"], [])

    def test_profile_covering_whole_body_including_literal_date(self):
        row = restaurant(1)
        row["memory"]["body"] = "2026-11-24在纸船1号面馆吃饭。"
        covered = [{**CTX, "memory_id": "fiction-1", "revision": 1, "fields": ["body"]}]
        actual = run_select([row], text="用餐日期是哪一天？", seen=covered)
        self.assertEqual((actual["public_items"], actual["token_count"]), ([], 0))

    def test_archive_body_can_exhaust_depth_budget_even_with_short_name(self):
        row = restaurant(1, storage="archived")
        row["memory"]["body"] = "虚" * 901
        result = run_select([row], mode="deep")
        self.assertEqual((result["public_items"], result["token_count"]), ([], 0))
        self.assertGreater(result["trace"]["candidates"][0]["item_tokens"], 900)

    def test_deep_serializer_cost_uses_actual_authorized_material(self):
        rows = [restaurant(i, storage="archived") for i in range(2)]
        for row in rows:
            row["memory"]["body"] = "虚" * 440
        renders = []

        def serializer(memory, item):
            renders.append((memory["memory_id"], item["text"]))
            return "独立请求资料包装共十字" + memory["body"]

        single_cost = len("独立请求资料包装共十字") + 440
        options = {"deep_serializer": serializer}
        result = run_select(rows, mode="deep", options=options)
        expected_count = min(2, 900 // single_cost)
        self.assertEqual(len(result["public_items"]), expected_count)
        self.assertEqual(result["token_count"], expected_count * single_cost)
        self.assertEqual({mid for mid, _ in renders}, {"fiction-0", "fiction-1"})
        self.assertTrue(all("店名" in text for _, text in renders))
        result = run_select(rows[:1], mode="deep", options=options, budget=payload(0, 901 - single_cost))
        self.assertEqual((result["public_items"], result["token_count"]), ([], 0))
