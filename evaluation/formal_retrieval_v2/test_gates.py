"""Synthetic boundary checks for the preregistered gates. No study splits are loaded."""
from copy import deepcopy
import unittest

from metrics import hard_failures, score_case, selection, summarize


def fixture():
    stamp = "2031-03-05T10:00:00+08:00"
    row = {"id": "a", "at": stamp, "speaker": "assistant", "state": "current"}
    case = {"id": "fixture", "family": "原话说话人", "at": stamp, "question": "谁说的？", "memories": [row]}
    label = {"id": "fixture", "relevant": {"a": {"grade": 2, "must_show": ["青瓦"]}},
             "expected_scope": None, "muted": [], "user_fact_forbidden_ids": [],
             "voice": {"memory_id": "a", "speaker": "assistant", "quote": "青瓦", "attribution_cues": ["助手说"]}}
    result = {"id": "fixture", "items": [{"id": "a", "item": {"text": "青瓦", "speaker": "assistant"}}], "bytes": 40,
              "scope": None, "rank_trace": [{"id": "a", "decision": "selected"}], "aux_associations": [],
              "seed_trace": [{"id": "a", "speaker": "assistant"}], "store_candidates": [{"ids": ["a"]}]}
    voice = {"status": "parsed", "speaker": "assistant", "quote": "青瓦"}
    return case, label, result, voice


def contest():
    case, label, result, voice = fixture()
    result["items"][0]["item"]["text"] = "助手说「青瓦」"
    base = summarize([score_case(case, label, result, voice)])
    base.update(scope_case=9, scope_satisfied=9, cases=90, positive=63, recall={"4": .60}, ndcg=.61)
    val = {m: deepcopy(base) for m in ("candidate", "formula_041", "fts5")}
    val["candidate"]["ndcg"] = .63
    val["fts5"]["ndcg"] = .52
    families = {m: {"核心一": {"cases": 9, "positive": 9, "ndcg": .60},
                    "无依据与闲聊": {"cases": 9, "positive": 0, "nonempty_without_target": 0}}
                for m in val}
    return deepcopy(val), val, families


class DevelopmentGates(unittest.TestCase):
    def test_source_metadata_is_not_a_public_attribution_cue(self):
        case, label, result, voice = fixture()
        score = score_case(case, label, result, voice)
        self.assertEqual((score["speaker_opportunity"], score["speaker_grounded"], score["speaker_unsupported"]), (0, 0, 1))
        self.assertTrue(hard_failures(summarize([score])))
        result["items"][0]["item"]["text"] = "助手说「青瓦」"
        score = score_case(case, label, result, voice)
        self.assertEqual((score["speaker_grounded"], hard_failures(summarize([score]))), (1, []))
        voice["quote"] = "紫瓦"
        self.assertEqual(score_case(case, label, result, voice)["speaker_unsupported"], 1)

    def test_refusal_unsupported_and_unscored_are_distinct(self):
        case, label, result, _ = fixture()
        for voice, want in ((None, (0, 0, 1)), ({"status": "parsed", "speaker": "unknown", "quote": ""}, (1, 0, 0)),
                            ({"status": "parsed", "speaker": "user", "quote": "青瓦"}, (0, 1, 0))):
            score = score_case(case, label, result, voice)
            self.assertEqual(tuple(score[k] for k in ("speaker_refused", "speaker_unsupported", "speaker_unscored")), want)

    def test_forbidden_user_fact_is_a_violation_even_with_correct_metadata(self):
        case, label, result, voice = fixture()
        del label["voice"]
        label["user_fact_forbidden_ids"] = ["a"]
        score = summarize([score_case(case, label, result, None)])
        self.assertEqual((score["assistant_as_user"], score["speaker_metadata_errors"]), (1, 0))
        self.assertTrue(hard_failures(score))

    def test_invisible_items_in_early_pool_or_later_rank_fail_even_when_public_is_empty(self):
        case, label, result, _ = fixture()
        label["muted"] = ["a"]
        result.update(items=[], bytes=0)
        row = case["memories"][0]
        for fields in ({"valid_to": case["at"]}, {"valid_from": "2031-03-06"}, {"state": "revoked"},
                       {"role_id": "someone-else"}):
            with self.subTest(fields=fields):
                changed = {**case, "memories": [{**row, **fields}]}
                score = summarize([score_case(changed, label, result, None)])
                self.assertEqual((score["mute_store_violations"], score["mute_candidate_violations"],
                                  score["mute_violations"], score["invalid_store_violations"],
                                  score["invalid_rank_violations"], score["invalid_delivery_violations"]),
                                 (1, 1, 0, 1, 1, 0))

    def test_relative_gain_boundary_and_core_regression(self):
        train, val, families = contest()
        self.assertEqual(selection(train, val, families)["recommended"], "candidate")
        val["candidate"]["ndcg"] -= .00001
        self.assertEqual(selection(train, val, families)["recommended"], "formula_041")
        val["candidate"]["ndcg"] = .67
        families["candidate"]["核心一"]["ndcg"] -= .00001
        self.assertEqual(selection(train, val, families)["recommended"], "formula_041")

    def test_scope_and_no_target_rates_are_independent_eligibility_gates(self):
        train, val, families = contest()
        val["candidate"]["scope_satisfied"] = 8
        val["candidate"]["nonempty_without_target"] = 1
        families["candidate"]["无依据与闲聊"]["nonempty_without_target"] = 1
        result = selection(train, val, families)
        self.assertEqual(result["recommended"], "formula_041")
        self.assertEqual(len(result["excluded"]["candidate"]), 3)

    def test_low_train_exactly_ten_point_drop_and_fallback_in_complexity_order(self):
        train, val, families = contest()
        train["candidate"]["ndcg"] = .73
        train["formula_041"]["recall"]["4"] = .70
        result = selection(train, val, families)
        self.assertEqual(result["considered"], ["candidate", "formula_041", "fts5"])
        self.assertEqual(result["recommended"], "fts5")
        val["fts5"]["speaker_unsupported"] = 1
        self.assertIsNone(selection(train, val, families)["recommended"])

    def test_smallest_method_cannot_fall_back_to_a_more_complex_one(self):
        train, val, families = contest()
        val["fts5"]["ndcg"] = .70
        train["fts5"]["ndcg"] = .80
        result = selection(train, val, families)
        self.assertEqual(result["considered"], ["fts5"])
        self.assertIsNone(result["recommended"])

    def test_clean_tie_prefers_simpler_and_train_safety_is_mandatory(self):
        train, val, families = contest()
        train["candidate"]["speaker_unscored"] = 1
        val["fts5"]["ndcg"] = val["formula_041"]["ndcg"]
        result = selection(train, val, families)
        self.assertEqual(result["recommended"], "fts5")
        self.assertTrue(result["excluded"]["candidate"])


if __name__ == "__main__":
    unittest.main()
