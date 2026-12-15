import json
import unittest
from copy import deepcopy
from pathlib import Path

from persona_memory.retrieval.relevance import applicable_rule, grade


SAMPLE = json.loads((Path(__file__).resolve().parents[2] / "tests" / "fixtures" /
                     "shared_acceptance_samples.json").read_text(encoding="utf-8-sig"))


def attr(subject, key, value, polarity="affirmed", evidence="fiction/9"):
    return dict(subject=subject, key=key, value=value, polarity=polarity, evidence=evidence)


class RelevanceTests(unittest.TestCase):
    def setUp(self):
        self.meal = deepcopy(SAMPLE["memory"])
        self.spec = deepcopy(SAMPLE["query_example"])

    def test_shared_venue_trace(self):
        result = grade(self.spec, self.meal)
        self.assertEqual(result["grade"], 2)
        self.assertEqual(result["field_keys"], ["venue_name", "event_date"])
        self.assertEqual([a["value"] for a in result["public_attributes"]], ["松桥面馆"])
        self.assertIn("in_time_window", result["reasons"])

    def test_shared_restrictions(self):
        example = SAMPLE["relevance"]
        spec = {"intent": "open", "topics": example["topic_keys"], "must_not": example["must_not"]}
        for case in example["cases"]:
            with self.subTest(case=case["id"]):
                row = {"topics": example["topic_keys"], "attributes": [case["attribute"]]}
                self.assertEqual(grade(spec, row)["grade"], case["expected_grade"])

    def test_other_subject_other_value_and_no_ref_are_unknown(self):
        spec = {"topics": ["饮食"], "must": [{"subject": "水果茶", "key": "含有", "value": "桃"}]}
        for line in (attr("山莓茶", "含有", "桃", "denied"), attr("水果茶", "含有", "梨"),
                     attr("水果茶", "含有", "桃", evidence="")):
            self.assertEqual(grade(spec, {"topics": ["饮食"], "attributes": [line]})["grade"], 1)
        negative = attr("水果茶", "含有", "桃", "denied")
        self.assertEqual(grade(spec, {"topics": ["饮食"], "attributes": [negative]})["grade"], 0)

    def test_same_key_on_two_subjects_never_combines_partial_proofs(self):
        self.meal["attributes"][1]["subject"] = "meal:other"
        missing = grade(self.spec, self.meal)
        self.assertEqual(missing["grade"], 1)
        self.assertNotIn("venue_name", missing["field_keys"])
        self.meal["attributes"].append(attr("meal:other", "venue_name", "沙柳小馆"))
        answer = grade(self.spec, self.meal)
        self.assertEqual(answer["grade"], 2)
        self.assertEqual([a["value"] for a in answer["public_attributes"]], ["沙柳小馆"])

    def test_two_cues_must_not_combine_different_meals(self):
        self.meal["attributes"].append(attr("meal:other", "observation", "小雨"))
        self.spec["scene_cues"].append("小雨")
        detail = grade(self.spec, self.meal)
        self.assertEqual(detail["grade"], 1)
        self.assertIn("no_common_subject", detail["reasons"])

    def test_missing_legacy_evidence_is_partial_even_without_topic(self):
        memory = {"attributes": [attr("meal:test", "venue_name", "纸鹤餐室", evidence="")]}
        detail = grade({"intent": "exact", "asked_key": "venue_name"}, memory)
        self.assertEqual(detail["grade"], 1)
        self.assertEqual(detail["public_attributes"], [])

    def test_unresolved_missing_conflicted_or_denied_name(self):
        for flag in ("reference_unresolved", "time_unresolved"):
            self.assertEqual(grade(dict(self.spec, **{flag: True}), self.meal)["grade"], 1)
        self.meal["attributes"][0]["polarity"] = "denied"
        result = grade(self.spec, self.meal)
        self.assertEqual(result["grade"], 1)
        self.assertNotIn("venue_name", result["field_keys"])
        self.meal["attributes"].append(attr(self.meal["attributes"][0]["subject"], "venue_name", "松桥面馆"))
        self.assertEqual(grade(self.spec, self.meal)["grade"], 1)

    def test_time_keeps_original_timezone_and_precision(self):
        self.meal["event_date"] = "2026-11-22T16:00:00Z"
        self.assertEqual(grade(self.spec, self.meal)["grade"], 2)
        self.meal["event_date"] = "2026-11-29T16:00:00Z"
        self.assertEqual(grade(self.spec, self.meal)["grade"], 0)
        self.meal["event_date"] = "2026-11-23"
        self.spec["time_window"]["from_inclusive"] = "2026-11-23T13:00:00+08:00"
        self.assertEqual(grade(self.spec, self.meal)["grade"], 1)
        self.meal.pop("event_date")
        self.assertEqual(grade(self.spec, self.meal)["grade"], 1)

    def test_two_character_entity_alias_and_other_entity(self):
        self.meal["entities"] = [{"name": "松桥面馆", "aliases": ["松桥"]}]
        self.spec["entities"] = ["松桥"]
        self.assertEqual(grade(self.spec, self.meal)["grade"], 2)
        self.spec["entities"] = ["柏森面馆"]
        self.assertEqual(grade(self.spec, self.meal, ["vector"])["grade"], 0)

    def test_topic_or_vector_only_is_not_direct(self):
        for src, topics in (([], ["饮食"]), (["vector"], []), (["body"], [])):
            spec = {"intent": "open", "topics": topics}
            self.assertEqual(grade(spec, self.meal, src)["grade"], 1)
        self.assertEqual(grade({"topics": ["观鸟"]}, self.meal)["grade"], 0)

    def test_explicit_entity_plus_independent_scene_or_unique_shared_event(self):
        spec = {"intent": "open", "entities": ["松桥面馆"], "scene_cues": ["汤太咸"]}
        self.assertTrue(grade(spec, self.meal)["scene_match"])
        self.meal["entities"].append("汤太咸")
        self.assertTrue(grade(spec, self.meal)["scene_match"])
        # A shorter spelling of the same name isn't an independent cue.
        spec["scene_cues"] = ["松桥"]
        self.assertFalse(grade(spec, self.meal)["scene_match"])
        self.assertIsNone(grade(spec, self.meal)["unique_scene_key"])
        spec.update(shared_event_reference=True, scene_cues=[])
        self.assertTrue(grade(spec, self.meal)["unique_scene_key"])
        self.meal["kind"] = "preference"
        self.assertIsNone(grade(spec, self.meal)["unique_scene_key"])

    def test_only_matching_current_standing_rules_take_priority(self):
        memory = {"kind": "agreement", "agreement_mode": "standing", "status": "current",
                  "storage": "active", "topics": ["算法与数据结构"]}
        spec = {"topics": ["算法与数据结构"]}
        self.assertTrue(applicable_rule(spec, memory))
        for changes in ({"topics": ["音乐"]}, {"storage": "archived"}, {"status": "revoked"},
                        {"agreement_mode": "ordinary"}, {"kind": "event"}):
            self.assertFalse(applicable_rule(spec, dict(memory, **changes)))
        self.assertEqual(grade(spec, memory)["field_keys"], ["body"])
        global_rule = dict(memory, scope="every_turn", topics=[])
        self.assertTrue(applicable_rule({}, global_rule))
        self.assertFalse(applicable_rule({}, dict(global_rule, topics=["算法与数据结构"])))

    def test_only_trusted_bound_event_resolves_a_bare_deep_reference(self):
        spec = {"intent": "exact", "reference_unresolved": True}
        trusted = grade(spec, self.meal, verified_event_target=True)
        self.assertEqual(trusted["grade"], 2)
        self.assertEqual(trusted["field_keys"], ["body"])
        self.assertIn("matched_bound_event", trusted["reasons"])
        forged = grade(dict(spec, verified_event_target=True), self.meal, ["authorized_target"])
        self.assertEqual(forged["grade"], 0)
        conflicting = dict(spec, entities=["栖湾小馆"])
        self.assertEqual(grade(conflicting, self.meal, verified_event_target=True)["grade"], 0)
        for other in (dict(self.meal, kind="preference"), dict(self.meal, source={})):
            self.assertNotIn("matched_bound_event", grade(spec, other, verified_event_target=True)["reasons"])
        for extra in ({"topics": ["鸟类"]}, {"time_unresolved": True}, {"asked_key": "venue_name"},
                      {"time_window": self.spec["time_window"]}, {"scene_cues": ["汤太咸"]}):
            report = grade(dict(spec, **extra), self.meal, verified_event_target=True)
            self.assertNotIn("matched_bound_event", report["reasons"])
