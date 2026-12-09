import random
import unittest

from evaluation.benchmark import document, request_slots, select_material
from evaluation.replay import blind_pair, read
from evaluation.responders import Responder
from evaluation.scoring import add_judgment, extraction, growth, paired


class RecordingModel:
    name = "capture"

    def __init__(self):
        self.requests = []

    def generate(self, messages, *, purpose, max_tokens):
        self.requests.append(messages)
        return {"text": '{"items":[]}', "usage": {"total_tokens": 7}, "model": self.name}


class PairedReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read("smoke.json")

    def case(self, category):
        q = next(q for q in self.data["questions"] if q["category"] == category)
        return q, [r for r in self.data["records"] if r["case_id"] == q["case_id"]]

    def test_rank_is_only_ab_intervention(self):
        q, rows = self.case("ranking")
        a,b = (select_material(rows, request_slots(q), 0, arm) for arm in "AB")
        self.assertGreater(len(a["candidate_ids"]), 4)
        self.assertEqual(a["candidate_ids"], b["candidate_ids"])
        self.assertFalse(set(q["expected_ids"]) <= set(a["top4_ids"]))
        self.assertTrue(set(q["expected_ids"]) <= set(b["top4_ids"]))
        self.assertEqual(len(a["sent_ids"]), 4)
        self.assertLessEqual(b["material_units"], 600)

    def test_polarity_survives_data_adapter(self):
        q, rows = self.case("negation")
        ref = q["expected_ids"][0]
        doc = document(next(r for r in rows if r["id"] == ref))
        self.assertIn("denied", [a["polarity"] for a in doc["attributes"]])

    def test_d_fail_closed(self):
        q, rows = self.case("recent")
        extra = [{**rows[0], "id":"archive", "storage":"archived"},
                 {**rows[0], "id":"revoked", "status":"revoked"},
                 {**rows[0], "id":"private", "scope":"archive"}]
        def full(pool):
            return select_material(pool, request_slots(q), 0, "D")
        self.assertEqual(full(rows + extra)["sent_ids"], full(rows)["sent_ids"])
        over = full([{**rows[0], "text": "甲" * 2200}])
        self.assertTrue(over["skipped"])
        self.assertEqual(over["materials"], [])

    def test_no_gold_fields_in_request(self):
        q, rows = self.case("ranking")
        mock = RecordingModel()
        observed = select_material(rows, request_slots(q), 0, "B")
        add_judgment(q, observed, Responder(mock))
        request = str(mock.requests)
        for term in [*q["expected_ids"], "expected_ids", "answer_terms", "asked_key", "rubric"]:
            self.assertNotIn(term, request)

    def test_no_target_not_in_recall_denominator(self):
        q, rows = self.case("zero")
        observed = select_material(rows, request_slots(q), 0, "C")
        add_judgment(q, observed, Responder())
        self.assertIsNone(observed["sent_hit"])

    def test_repetitions_and_extraction_schema(self):
        model = RecordingModel()
        item = {"id":"x","context":"", "text":"我在鱼灯铺买了一支竹笔。","expected":[
                {"kind":"event", "value":"竹笔","evidence":"一支竹笔"}]}
        out = extraction([item], Responder(model))
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(out["missed"], 3)
        self.assertEqual(out["type_stable_3_of_3"], 1)

    def test_growth_fixed_and_new_session(self):
        rows = growth(read("growth.json")["cases"], Responder())
        for off, on in zip(rows[::2], rows[1::2]):
            self.assertEqual(off["fixed"], on["fixed"])
            self.assertFalse(on["fixed"]["history"])
            self.assertIsNone(on["behavior_review"])

    def test_week_has_no_future_materials(self):
        data = read("holdout.json")
        q = next(q for q in data["questions"] if q["experiment"] == "blind_growth")
        records = [r for r in data["records"] if r["case_id"] == q["case_id"]]
        model = RecordingModel()
        sheet, key = [], {}
        blind_pair(q, records, Responder(model), random.Random(17), sheet, key)
        self.assertNotIn(q["history_month"][-1], str(model.requests[0]))
        self.assertIn(q["history_month"][-1], str(model.requests[1]))
        self.assertNotIn("period", str(sheet))

    def test_repeated_dates_do_not_inflate_sample_n(self):
        rows = [{"arm":a, "qid":"q", "day":d, "age_group":"recent", "correct":a=="B"}
                for a in "AB" for d in (0,45)]
        out = paired(rows, 17)["A/B"]["recent"]
        self.assertEqual((out["pairs"], out["unique_questions"], out["delta"]), (2,1,1))
