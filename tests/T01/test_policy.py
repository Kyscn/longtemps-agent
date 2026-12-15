import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from itertools import product
from pathlib import Path

from persona_memory.policy.api import classify, plan_archive, score


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "shared_acceptance_samples.json").read_text("utf-8"))
NOW = datetime.fromisoformat(FIXTURE["clock"]["initial"])
TICK = timedelta(microseconds=1)


def memory(key="one", age=0, **overrides):
    return dict(copy.deepcopy(FIXTURE["memory"]), memory_id=key,
                first_user_evidence_at=(NOW - timedelta(days=age)).isoformat(), **overrides)


def policy(**changes):
    return dict(copy.deepcopy(FIXTURE["policy"]), **changes)


def capacity_rows(replacement=False):
    cap = FIXTURE["capacity"]
    result = []
    templates = cap["original"] + ([cap["replacement"]["add"]] if replacement else [])
    for template in templates:
        for key in template.get("ids") or [template["id"]]:
            if replacement and cap["replacement"]["remove"] == key:
                continue
            direction = template["direction"]
            result.append(memory(key, template["age_days"], importance=template["I"],
                                 trait_matches={direction: 1} if direction else {}))
    return result


class ScoreTests(unittest.TestCase):
    def test_all_shared_cases(self):
        for case in FIXTURE["score_cases"]:
            with self.subTest(case=case["id"]):
                n = case.get("n", 0)
                m = memory(confirmations_after_creation=n)
                if n:
                    m["last_reconfirmed_at"] = NOW.isoformat()
                actual = score(m, policy(variant=case["variant"]), NOW + timedelta(days=case["age_days"]))
                self.assertAlmostEqual(actual["raw"], case["raw"], places=10)
                for k in ("display", "tier", "archive_candidate", "effective_half_life"):
                    if k in case:
                        self.assertEqual(actual[k], case[k])

    def test_display_independent_from_tier_and_half_up(self):
        for case in FIXTURE["tier_edges"]:
            self.assertEqual(classify(case["raw"]), case)
        self.assertEqual(classify(28.5)["display"], 29)

    def test_second_strongest_only(self):
        result = score(memory(trait_matches={"x": 1, "y": 0.5, "z": 0.5}),
                       policy(directions={"x": 0.8, "y": 1, "z": 0.6}), NOW)
        self.assertAlmostEqual(result["affinity"], 0.825)
        self.assertAlmostEqual(result["base"], 26 + 35 * 0.825)

    def test_invalid_discrete_and_finite_inputs(self):
        for kwargs in [{"importance": 0.21}, {"importance": True}, {"trait_matches": {"x": 0.8}},
                       {"importance": float("nan")}, {"confirmations_after_creation": -1}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                score(memory(**kwargs), policy(), NOW)
        with self.assertRaises(ValueError):
            score(memory(), policy(), NOW.replace(tzinfo=None))

    def test_kind_half_lives_and_tentative_pair(self):
        for kind, days in (("fact", 365), ("event", 45), ("preference", 240), ("agreement", 365)):
            self.assertEqual(score(memory(kind=kind), policy(), NOW)["effective_half_life"], days)
        m = memory(kind_status="tentative", kind_candidates=["fact", "event"])
        self.assertAlmostEqual(score(m, policy(), NOW)["effective_half_life"], (45 * 365) ** 0.5)
        m["kind_candidates"] = ["event", "agreement"]
        self.assertEqual(score(m, policy(), NOW)["effective_half_life"], 45)

    def test_confirmations_and_pin_have_independent_clocks(self):
        original = memory(age=45)
        pinned = {**original, "pinned": True}
        self.assertEqual(score(pinned, policy(), NOW)["raw"], 100)
        self.assertEqual(score({**pinned, "pinned": False}, policy(), NOW)["raw"], 23.5)
        for n in (1, 2, 4, 5):
            updated = dict(original, confirmations_after_creation=n, last_reconfirmed_at=NOW.isoformat())
            result = score(updated, policy(), NOW)
            self.assertEqual(result["raw"], 47)
            self.assertEqual(result["effective_half_life"], 45 * (1 + min(4, n) / 2))

    def test_validity_precedes_pin_and_standing(self):
        m = memory(kind="agreement", agreement_mode="standing", age=400)
        self.assertEqual(score(m, policy(), NOW)["raw"], 47)
        self.assertIsNone(score(m, policy(), NOW)["next_check_at"])
        for status in ["revoked", "expired", "superseded"]:
            self.assertFalse(score(dict(m, status=status, pinned=True), policy(), NOW)["current"])
        self.assertFalse(score(dict(m, valid_to=NOW.isoformat()), policy(), NOW)["current"])
        self.assertFalse(score(dict(m, valid_from=(NOW + TICK).isoformat()), policy(), NOW)["current"])

    def test_date_only_validity_uses_source_timezone_and_no_future_evidence(self):
        m = memory(valid_to="2026-12-01")
        end = NOW.replace(hour=0) + timedelta(days=1)
        self.assertTrue(score(m, policy(), (end - TICK).astimezone(timezone.utc))["current"])
        self.assertFalse(score(m, policy(), end.astimezone(timezone.utc))["current"])
        self.assertFalse(score(m, policy(), NOW - TICK)["current"])

    def test_crossing_recomputes_in_next_bin_for_each_variant(self):
        for variant in ("pure_decay", "capped_floor"):
            m = memory(importance=1.0, trait_matches={"interest": 1})
            p = policy(variant=variant, directions={"interest": 1})
            current = NOW
            for threshold in (90, 60, 30):
                result = score(m, p, current)
                due = datetime.fromisoformat(result["next_check_at"])
                self.assertGreaterEqual(score(m, p, due - TICK)["raw"], threshold)
                self.assertLess(score(m, p, due)["raw"], threshold)
                current = due
            self.assertIsNone(score(m, p, current)["next_check_at"])
            if variant == "capped_floor":
                self.assertEqual(result["floor"], 29.5)

    def test_first_representable_tick_across_score_grid(self):
        # Long half-lives near the cap exercise numerical ties around log2's inverse.
        boundaries = 0
        grid = product((.2, .4, .6, .8, 1), (0, .2, .4, .6, .8, .9, 1),
                       ("event", "fact", "preference"), ("pure_decay", "capped_floor"), range(5))
        for importance, strength, kind, variant, confirmations in grid:
            m = memory(importance=importance, kind=kind, confirmations_after_creation=confirmations,
                       trait_matches={"兴趣": 1})
            p = policy(variant=variant, directions={"兴趣": strength})
            current = NOW
            for _ in range(3):
                next_check = score(m, p, current)["next_check_at"]
                if next_check is None:
                    break
                due = datetime.fromisoformat(next_check)
                before = score(m, p, due - TICK)
                after = score(m, p, due)
                self.assertNotEqual((before["tier"], before["archive_candidate"]),
                                    (after["tier"], after["archive_candidate"]))
                boundaries += 1
                current = due
        self.assertEqual(boundaries, 1530)


class ArchiveTests(unittest.TestCase):
    def test_original_and_replacement_with_all_four_role_formula_pairs(self):
        expected = FIXTURE["capacity"]["expected"]
        for replacement in (False, True):
            rows = capacity_rows(replacement)
            original = copy.deepcopy(rows)
            for variant in ("pure_decay", "capped_floor"):
                for role in FIXTURE["capacity"]["roles"]:
                    p = policy(variant=variant)
                    p["directions"]["自然观察"] = role["r_bird"]
                    actual = plan_archive(rows, p, NOW)
                    fourth = (expected["replacement_protected_fourth"][variant][role["id"]] if replacement
                              else expected["original_protected_all_fourth"])
                    with self.subTest(replacement=replacement, variant=variant, role=role):
                        self.assertEqual(actual["move_ids"], expected["first_three_archived"] + [fourth])
                        self.assertFalse(actual["pressure_pending"])
            self.assertEqual(rows, original)

    def test_no_recent_protection_comparison(self):
        actual = plan_archive(capacity_rows(), policy(variant="capped_floor", recent_protection_days=0), NOW)
        expected = FIXTURE["capacity"]["expected"]
        self.assertEqual(actual["move_ids"], expected["first_three_archived"]
                         + [expected["original_no_protection_capped_bird_fourth"]])

    def test_exact_protection_edges_and_pending_delayed_resume(self):
        p = policy(high_water=1, low_water=0)
        for age, extra in ((30, {}), (70, {"last_manual_restore_at": (NOW - timedelta(days=7)).isoformat()})):
            rows = [memory("a", age, importance=.2, trait_matches={}, **extra), memory("pinned", pinned=True)]
            result = plan_archive(rows, p, NOW)
            self.assertEqual(result["move_ids"], [])
            self.assertTrue(result["pressure_pending"])
            self.assertEqual(datetime.fromisoformat(result["next_check_at"]), NOW + TICK)
            resumed = plan_archive(rows, p, NOW + TICK, result["pressure_state"])
            self.assertEqual(resumed["move_ids"], ["a"])
            self.assertTrue(resumed["pressure_pending"])  # only pinned row remains

    def test_all_fresh_73_stay_and_crossing_resumes(self):
        rows = [memory(str(i), importance=.8) for i in range(13)]
        result = plan_archive(rows, policy(), NOW)
        self.assertEqual(result["remaining_units"], 13)
        self.assertTrue(result["pressure_pending"])
        self.assertFalse(result["move_ids"])
        due = datetime.fromisoformat(result["next_check_at"])
        self.assertGreater(due, NOW + timedelta(days=30))
        self.assertEqual(len(plan_archive(rows, policy(), due, True)["move_ids"]), 4)

    def test_hysteresis_paging_and_hard_batch_cap(self):
        rows = [memory(str(i), age=365) for i in range(102)]
        p = policy(high_water=99, low_water=1, max_moves=99)
        self.assertFalse(plan_archive(rows[:99], p, NOW)["move_ids"])
        plan = plan_archive(rows, p, NOW)
        self.assertEqual(len(plan["move_ids"]), 50)
        self.assertEqual(datetime.fromisoformat(plan["next_check_at"]), NOW)
        remaining = [m for m in rows if m["memory_id"] not in plan["move_ids"]]
        self.assertFalse(plan_archive(remaining, p, NOW, False)["move_ids"])
        second = plan_archive(remaining, p, NOW, plan["pressure_pending"])
        self.assertEqual(len(second["move_ids"]), 50)
        remaining = [m for m in remaining if m["memory_id"] not in second["move_ids"]]
        final = plan_archive(remaining, p, NOW, True)
        self.assertEqual(len(final["move_ids"]), 1)
        self.assertFalse(final["pressure_pending"])

    def test_busy_standing_inactive_and_repeat_ids(self):
        rows = [memory("free", age=70), memory("busy", age=70, in_use=True),
                memory("fixing", age=70, correcting=True), memory("archived", age=70, storage="archived"),
                memory("revoked", status="revoked"), memory("rule", kind="agreement", agreement_mode="standing",
                                                           importance=.2, trait_matches={})]
        p = policy(high_water=1, low_water=0)
        result = plan_archive(rows + [rows[0]], p, NOW)
        self.assertEqual(result["active_units"], 4)
        self.assertEqual(result["move_ids"], ["free"])
        self.assertEqual(plan_archive(list(reversed(rows)), p, NOW), result)

    def test_raw_tie_breaks_older_confirmation_then_id(self):
        # After very long decay all scores round down to exactly zero in binary64.
        rows = [memory("b", 70_000), memory("a", 70_000), memory("z", 80_000)]
        p = policy(high_water=2, low_water=0)
        self.assertEqual(plan_archive(rows, p, NOW)["move_ids"], ["z", "a", "b"])

    def test_fixed_token_capacity_and_summary_version(self):
        rows = [memory("long", 100, body="甲乙 丙丁"), memory("short", 90, body="A*"),
                memory("new", 0, body="一件事")]
        p = policy(capacity_mode="tokens", token_high_water=8, token_low_water=5)
        plan = plan_archive(rows, p, NOW)
        self.assertEqual((plan["active_units"], plan["remaining_units"]), (9, 5))
        self.assertEqual(plan["move_ids"], ["long"])
        self.assertEqual(plan["tokenizer_version"], "han-word-v1")
        self.assertEqual(plan_archive(rows, policy(), NOW)["move_ids"], [])
        with self.assertRaises(ValueError):
            plan_archive(rows, {**p, "summary_version": "unavailable"}, NOW)
        for m in rows:
            m.update(summary="甲", summary_version="fixed-v2")
        self.assertEqual(plan_archive(rows, {**p, "summary_version": "fixed-v2"}, NOW)["active_units"], 3)

    def test_last_evidenced_source_deferred_once_per_pressure_episode(self):
        rows = [memory("only", 150, entities=["独有地点"]), memory("other-a", 130, entities=["共用地点"]),
                memory("other-b", 120, entities=["共用地点"])]
        p = policy(high_water=2, low_water=0, max_moves=1)
        self.assertEqual(plan_archive(rows, p, NOW)["move_ids"], ["only"])
        p["defer_unique_source"] = True
        first = plan_archive(rows, p, NOW)
        self.assertEqual(first["move_ids"], ["other-a"])
        self.assertEqual(first["deferred_ids"], ["only"])
        rows = [m for m in rows if m["memory_id"] != "other-a"]
        second = plan_archive(rows, p, NOW, first["pressure_state"])
        self.assertEqual(second["move_ids"], ["only"])
        self.assertEqual(second["deferred_ids"], [])
        final = plan_archive(rows[1:], p, NOW, second["pressure_state"])
        self.assertEqual(final["move_ids"], ["other-b"])
        self.assertEqual(final["pressure_state"], {"pending": False, "deferred_ids": []})


if __name__ == "__main__":
    unittest.main()
