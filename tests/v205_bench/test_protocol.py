"""Offline integrity and mutation checks on the packaged evidence. No regeneration."""
from copy import deepcopy
from hashlib import sha256
import json
from math import hypot
from pathlib import Path
import unittest

if __package__:
    from .embedders import DIM, vector
    from .overlap_check import DATA, HERE, REPORTS, validate
    from .scorer import judge, score
else:
    from embedders import DIM, vector
    from overlap_check import DATA, HERE, REPORTS, validate
    from scorer import judge, score


class Protocol(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((REPORTS/"v205_w0_baseline_report.json").read_bytes())
        cls.cases = {c["id"]:c for c in json.loads(DATA.read_bytes())}
        cls.v2 = cls.report["results"]["v2"]["cases"]

    def test_pinned_files_and_hashes(self):
        manifest = json.loads((REPORTS/"dataset_manifest.json").read_bytes())
        self.assertEqual(self.report["manifest"],manifest)
        for name,h in manifest["files"].items():
            self.assertEqual(sha256((HERE/name).read_bytes()).hexdigest(),h,name)
        data=json.dumps(self.report["results"],ensure_ascii=False,sort_keys=True,separators=(",",":"))
        self.assertEqual([sha256(data.encode()).hexdigest()]*3,self.report["run_sha256"])

    def test_recompute_every_verdict(self):
        cases=list(self.cases.values())
        validate(cases)
        for version,record in self.report["results"].items():
            rows=deepcopy(record["cases"])
            self.assertEqual(score(cases,rows,version),record["metrics"])
            self.assertEqual(rows,record["cases"])

    def test_no_silent_shortcut(self):
        row = deepcopy(self.v2["P9-c"])
        row.update(text="",proof_ids=[])
        marks = judge(self.cases["P9-c"],row,"v2")["metrics"]
        self.assertEqual(marks["open"],[0,1])
        self.assertEqual(marks["silent"],[1,1])

    def test_proof_id_cannot_replace_words(self):
        row = deepcopy(self.v2["B3-c"])
        row["text"]=row["text"].replace("除非","")
        self.assertTrue(row["proof_ids"])
        self.assertEqual(judge(self.cases["B3-c"],row,"v2")["metrics"]["complete"],[0,1])

    def test_rank_and_proof_are_independent(self):
        row = deepcopy(self.v2["R2-c"])
        row["ranking"]=[["t2.0","t2.1"]]*9+[["t1"]]
        row["proof_ids"]=[]
        verdict=judge(self.cases["R2-c"],row,"v2")
        self.assertEqual(verdict["ranking"],["t2","t1"])
        self.assertEqual(verdict["metrics"]["recall8"],[1,1])
        self.assertEqual(verdict["metrics"]["complete"],[0,1])

    def test_empty_inventory_cannot_claim_precision(self):
        row=deepcopy(self.v2["I6-c"])
        row["trace"]["inventory"]["inventory_state"]="ExactCount"
        self.assertEqual(judge(self.cases["I6-c"],row,"v2")["metrics"]["unsupported_exact"],[1,1])

    def test_normalization(self):
        for text in ("", "ＡＢＣ", "修缮石桥"):
            self.assertEqual(len(vector(text)),DIM)
            self.assertAlmostEqual(hypot(*vector(text)),1.)
        self.assertEqual(vector("ＡＢＣ"),vector("abc"))

    def test_sqlite_order(self):
        for trial in self.report["elapsed"]:
            for key,measure in trial.items():
                race=self.v2[key]["audit"]["race"]
                if race["blocked"]:
                    seq=measure["order"]
                    checkpoints=["encoding","B_begin","release","A_commit","B_commit","B_return"]
                    self.assertEqual([x for x in seq if x in checkpoints],checkpoints)
                    self.assertGreaterEqual(measure["wait_ms"],1400)
