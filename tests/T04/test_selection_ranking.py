"""Fictional replay and regression checks through the published T04 entry points."""

from copy import deepcopy
import json
from pathlib import Path
from random import Random
import unittest

from persona_memory.policy.api import classify, score
from persona_memory.retrieval.api import build_query, select


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "shared_acceptance_samples.json").read_text("utf-8"))
AT = FIXTURE["clock"]["day_45"]
OPTIONS = {**FIXTURE["trusted_context_example"], "at": AT, "mode": "main", "phase": "tool",
           "scope": "active", "allowed_tiers": ["P0", "P1", "P2"]}


def restaurant_replay():
    text = "2026年11月23日至2026年11月29日，那家汤太咸的店叫什么？"
    slots = {"at": AT, "user_evidence_ref": "s007/130", "asked_key": "venue_name"}
    spec = build_query(text, slots, [])
    meal = deepcopy(FIXTURE["memory"])
    memories = [meal]
    for i, taste in enumerate(("清淡", "酸甜", "鲜香", "清汤", "软糯"), 1):
        mid, ref = f"pref-{i}", f"fiction/{i}"
        memories.append({**meal, "memory_id": mid, "kind": "preference", "event_date": None,
            "entities": [], "importance": 1, "pinned": i == 1, "source": {"ref": ref, "speaker": "user"},
            "body": f"用户喜欢{taste}口味。", "attributes": [
                {"subject": "user", "key": "preference", "value": taste, "polarity": "affirmed", "evidence": ref}]})
    rows = [{"memory": m, "score": score(m, FIXTURE["policy"], AT),
             "matched_fields": ["topic", "key", "body", "event_date"] if m is meal else ["topic"]}
            for m in memories]
    # The candidate order intentionally puts the only direct evidence last.
    rows.reverse()
    selection = select(spec, rows, [], [], {}, OPTIONS)
    return {"user_text": text, "model_slots_and_host_clock": slots, "recent_public": [],
            "query_spec": spec, "options": OPTIONS, "candidates": rows, "selection": selection}


class RankingTests(unittest.TestCase):
    def test_exact_venue_beats_five_higher_scores_and_first_four_are_repeatable(self):
        run = restaurant_replay()
        selection = run["selection"]
        ranked = selection["trace"]["candidates"]
        self.assertEqual([r["grade"] for r in ranked], [2, 1, 1, 1, 1, 1])
        self.assertEqual(ranked[0]["raw"], 23.5)
        self.assertEqual(ranked[1]["raw"], 100)
        self.assertEqual([s["memory_id"] for s in selection["seen_updates"]],
                         ["m0072", "pref-1", "pref-2", "pref-3"])
        self.assertEqual(selection["public_items"][0],
                         {"text": "店名是松桥面馆。用户当时觉得汤太咸。", "date": "2026-11-24", "speaker": "user"})
        self.assertIn("user_reported_taste", selection["seen_updates"][0]["fields"])
        for seed in (2, 3, 17):
            Random(seed).shuffle(run["candidates"])
            self.assertEqual(select(run["query_spec"], run["candidates"], [], [], {}, OPTIONS), selection)

    def test_same_grade_raw_then_pin_strength_recency_and_stable_id(self):
        spec = build_query("店名是什么？", {}, [])
        def row(mid, raw, *, pin=False, topic=True, confirmed=None):
            memory = {**deepcopy(FIXTURE["memory"]), "memory_id": mid, "pinned": pin,
                      "topics": ["饮食"] if topic else [], "last_reconfirmed_at": confirmed}
            return {"memory": memory, "score": classify(raw)}
        later = "2026-12-15T08:00:00+08:00"
        # Fixed T01-shaped scores isolate the tie rule, including artificial exact ties.
        rows = [row("unrounded-first", 85.49), row("pin", 85.01, pin=True, topic=False),
                row("strong-recent", 85.01, confirmed=later), row("a", 85.01),
                row("z", 85.01), row("weak", 85.01, confirmed=later, topic=False)]
        result = select(spec, reversed(rows), [], [], {}, OPTIONS)
        self.assertEqual([r["memory_id"] for r in result["trace"]["candidates"]],
                         ["unrounded-first", "pin", "strong-recent", "a", "z", "weak"])
        self.assertEqual(len(set(r["score"]["display"] for r in rows)), 1)

    def test_spicy_unknown_mild_and_only_evidenced_short_sentences(self):
        case = FIXTURE["relevance"]
        spec = build_query(case["question"], {}, [])
        rows = []
        for c in case["cases"]:
            memory = {**deepcopy(FIXTURE["memory"]), "memory_id": c["id"], "entities": [],
                      "event_date": None, "body": case["evidence"][c["attribute"]["evidence"]],
                      "attributes": [c["attribute"]]}
            rows.append({"memory": memory, "score": classify(73)})
        result = select(spec, rows, [], [], {}, OPTIONS)
        self.assertEqual({r["memory_id"]: r["grade"] for r in result["trace"]["candidates"]},
                         {"spicy": 0, "user_only": 1, "mild": 2})
        self.assertEqual(result["public_items"], [{"text": "这道菜不辣。", "speaker": "user"},
                                                  {"text": "偏好是辣。", "speaker": "user"}])
        self.assertEqual({k for item in result["public_items"] for k in item}, {"text", "speaker"})

    def test_same_key_on_different_subjects_returns_only_the_evidenced_subject(self):
        m = deepcopy(FIXTURE["memory"])
        m["attributes"] += [{"subject": "meal:other", "key": "venue_name", "value": "石湾饭馆",
                             "polarity": "affirmed", "evidence": "fiction/3"}]
        row = {"memory": m, "score": classify(75)}
        spec = build_query("店名是什么？", {"asked_subject": "meal:m0072"}, [])
        first = select(spec, [row], [], [], {}, OPTIONS)
        self.assertEqual(first["public_items"], [{"text": "店名是松桥面馆。", "speaker": "user", "date":"2026-11-24"}])
        self.assertEqual(first["trace"]["candidates"][0]["answer_attributes"], [m["attributes"][0]])
        spec = build_query("店名是什么？", {"asked_subject": "meal:other"}, [])
        second = select(spec, [row], [], first["seen_updates"], {}, OPTIONS)
        self.assertEqual(second["public_items"], [{"text": "店名是石湾饭馆。", "speaker": "user", "date":"2026-11-24"}])

    def test_missing_score_never_falls_back_to_display_or_file_snapshot(self):
        m = {**FIXTURE["memory"], "score_snapshot": {"display": 24, "tier": "P2"}}
        with self.assertRaises(ValueError):
            select(FIXTURE["query_example"], [m], [], [], {}, OPTIONS)

    def test_contextual_taste_is_not_repeated_when_the_profile_already_covers_it(self):
        m = deepcopy(FIXTURE["memory"])
        seen = [{**{k: OPTIONS[k] for k in ("role_id", "session_id", "turn_id")},
                 "memory_id": m["memory_id"], "revision": m["revision"], "fields": ["user_reported_taste"]}]
        result = select(FIXTURE["query_example"], [{"memory": m, "score": classify(73)}], [], seen, {}, OPTIONS)
        self.assertEqual(result["public_items"], [
            {"text": "店名是松桥面馆。", "speaker": "user", "date": "2026-11-24"}])
        self.assertEqual(result["seen_updates"][0]["fields"], ["venue_name", "event_date"])

    def test_disagreeing_same_revision_does_not_replace_a_lexical_result(self):
        m = deepcopy(FIXTURE["memory"])
        legitimate = {"memory": m, "score": classify(73)}
        conflicting = {"memory": {**m, "body": "另一份虚构正文。"}, "score": classify(73)}
        with self.assertRaises(ValueError):
            select(FIXTURE["query_example"], [legitimate], [], [], {}, {**OPTIONS, "vector_pool": [conflicting]})

    def test_relevance_only_switch_preserves_authorization_and_inputs(self):
        spec = build_query("店名是什么？", {}, [])
        m = FIXTURE["memory"]
        rows = [{"memory": {**m, "memory_id": "strong"}, "score": classify(70)},
                {"memory": {**m, "memory_id": "weak", "topics": []}, "score": classify(88)},
                {"memory": {**m, "memory_id": "private", "storage": "archived"}, "score": classify(99)}]
        for ranking, expected in (("weighted", "weak"), ("relevance", "strong")):
            with self.subTest(ranking=ranking):
                result = select(spec, rows, [], [], {"max_items": 1}, {**OPTIONS, "ranking": ranking})
                self.assertEqual(result["seen_updates"][0]["memory_id"], expected)
                self.assertNotIn("private", [r["memory_id"] for r in result["trace"]["candidates"]])

    def test_effective_dates_use_evidence_timezone_and_first_evidence_floor(self):
        m = {**FIXTURE["memory"], "valid_to": "2026-12-01"}
        spec = build_query("店名是什么？", {}, [])
        for at, expected in (("2026-12-01T01:59:59Z", 0), ("2026-12-01T15:59:59Z", 1),
                             ("2026-12-01T16:00:00Z", 0)):
            with self.subTest(at=at):
                result = select(spec, [{"memory": m, "score": classify(70)}], [], [], {}, {**OPTIONS, "at": at})
                self.assertEqual(len(result["public_items"]), expected)
