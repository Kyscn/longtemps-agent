import hashlib
import json
import unittest
from collections import Counter
from pathlib import Path


DATA = Path(__file__).resolve().parents[2] / "evaluation" / "data"


def read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


class FrozenCorpusTests(unittest.TestCase):
    def test_frozen_inputs(self):
        manifest = read("manifest.json")
        self.assertEqual(manifest["human_review_status"], "pending")
        self.assertEqual(manifest["virtual_days"], [0, 45, 90, 180, 365])
        self.assertEqual(manifest["extract_trials"], 3)
        for name, expected in manifest["sha256"].items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((DATA / name).read_bytes()).hexdigest(), expected)
                self.assertEqual(read(name)["version"], manifest["version"])

    def test_extraction_labels_are_grounded_in_user_text(self):
        items = read("extract.json")["items"]
        self.assertGreaterEqual(len(items), 30)
        self.assertEqual(len(set(row["text"] for row in items)), len(items))
        self.assertEqual(len(set(row["id"] for row in items)), len(items))
        self.assertIn(0, {len(row["expected"]) for row in items})
        self.assertIn(2, {len(row["expected"]) for row in items})
        for item in items:
            self.assertFalse(item["human_reviewed"])
            for atom in item["expected"]:
                self.assertIn(atom["evidence"], item["text"])
                self.assertIn(atom["value"], atom["evidence"])
                self.assertIn(atom["kind"], ("fact", "event", "preference", "agreement"))

    def test_independent_held_out_questions(self):
        smoke = read("smoke.json")
        held = read("holdout.json")
        self.assertGreaterEqual(len(smoke["questions"]), 30)
        self.assertLessEqual(len(smoke["questions"]), 50)
        self.assertGreaterEqual(len(held["questions"]), 100)
        self.assertEqual(Counter(q["experiment"] for q in held["questions"]),
                         read("manifest.json")["holdout_experiments"])
        questions = smoke["questions"] + held["questions"]
        for field in ("id", "case_id"):
            self.assertEqual(len({q[field] for q in questions}), len(questions))
        held_texts = {q["text"] for q in held["questions"]}
        self.assertEqual(len(held_texts), len(held["questions"]))
        self.assertTrue(held_texts.isdisjoint(q["text"] for q in smoke["questions"]))

    def test_provenance_and_scope(self):
        for name in ("smoke.json", "holdout.json"):
            data = read(name)
            by_id = {r["id"]: r for r in data["records"]}
            self.assertEqual(len(by_id), len(data["records"]))
            for q in data["questions"]:
                for rid in q["expected_ids"]:
                    r = by_id[rid]
                    self.assertEqual(r["case_id"], q["case_id"])
                    self.assertEqual((r["storage"], r["scope"], r["status"]),
                                     ("active", "main", "current"))
                for term in q["answer_terms"]:
                    self.assertTrue(any(term in by_id[rid]["text"] for rid in q["expected_ids"]))

    def test_interventions_have_inputs_to_change(self):
        for filename in ("smoke.json", "holdout.json"):
            data = read(filename)
            for q in data["questions"]:
                rows = [r for r in data["records"] if r["case_id"] == q["case_id"]]
                with self.subTest(q=q["id"]):
                    if q["category"] == "ranking":
                        self.assertGreaterEqual(len(rows), 5)
                        self.assertTrue(all(q["asked_key"] in r["attributes"] for r in rows))
                        self.assertTrue(all(q["entities"] == r["entities"] for r in rows))
                    if "capacity" in q:
                        self.assertGreater(len(rows), q["capacity"]["high_water"])
                    if q["experiment"] == "entity_deferral":
                        counts = Counter(e for r in rows for e in r["entities"])
                        self.assertEqual(counts[q["entities"][0]], 1)
                        self.assertGreater(max(counts.values()), 1)
                    if q["experiment"] == "blind_growth":
                        self.assertLess(len(q["history_week"]), len(q["history_month"]))
                        self.assertEqual(len(q["review_evidence_ids"]), 2)
                    if q["experiment"] == "vector":
                        self.assertFalse(q["entities"])

    def test_growth_controls(self):
        rows = read("growth.json")["cases"]
        self.assertEqual({r["category"] for r in rows}, {"stable", "temporary", "revoked"})
        for r in rows:
            self.assertFalse(r["profile_off"])
            self.assertEqual(bool(r["profile_on"]), r["category"] == "stable")
            self.assertTrue(r["new_session"])
            self.assertTrue(r["rubric"])
