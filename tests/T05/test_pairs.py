"""Regenerate fictional G11 inputs from the public T05 API and a real SQLite store."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from persona_memory.persona.api import plan_action, profile_job, publish_profile, render_profile
from persona_memory.store.api import open_store


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "dynamic_impression_pairs.json"


def build_inputs(case, fixed):
    role = fixed["role_id"]
    at = fixed["at"]
    worker = {"role_id":role,"origin":"worker"}

    with open_store(":memory:") as store:
        def snapshot(ctx, clock=at):
            return {**store.role_snapshot(ctx), "ctx":ctx, "at":clock,
                    "evidence":store.records(ctx, "evidence"), "memories":store.records(ctx, "memories"),
                    "topic_table":{"version":"1","topics":[{"key":"算法与数据结构","aliases":[]}]},
                    "profile_budget":fixed["profile_budget"]}

        def publish(kind, evidence, fields):
            view = snapshot(worker, max(row["at"] for row in evidence))
            if kind == "initial":
                view["evidence"][evidence[0]["ref"]] = evidence[0]
            job = profile_job(evidence, view, kind)
            proposal = {"profile_kind":kind, "expected_epoch":job["expected_epoch"],"job_id":job["job_id"],
                        "fields":fields, "evidence_refs":job["source_refs"]}
            store.commit(worker, publish_profile(proposal, evidence, view))

        def register(turn):
            ref = turn["ref"]
            session_id, turn_id = ref.split("/")
            ctx = {"role_id":role,"origin":"main","session_id":session_id,"turn_id":turn_id}
            record = {**ctx,"ref":ref,"text":turn["user"],"speaker":"user","at":turn["at"],"completed":True}
            store.commit(ctx, {"op_id":"register-"+ref, "expected_epoch":store.role_snapshot(ctx)["epoch"],
                "preconditions":[{"collection":"evidence","key":ref,"revision":None}],
                "changes":[{"collection":"evidence","key":ref,"operation":"upsert","value":record}],
                "evidence_refs":[ref],"export_keys":[]})
            return ctx, record

        def paired(session, clock):
            fresh = snapshot({"role_id":role,"origin":"main","session_id":session,"turn_id":"1"}, clock)
            result = {}
            for arm in ("baseline", "experimental"):
                view = deepcopy(fresh)
                if arm == "baseline":
                    head = view["profiles"]["current"]
                    head["entries"] = [e for e in head["entries"] if e["scope"] != "habit"]
                rendered = render_profile(view, clock)
                result[arm] = {"profile_text":rendered["text"], "rule_topics":rendered["rule_topics"],
                               "recent_public":fixed["recent_public"], "public_items":fixed["public_items"],
                               "budget":fixed["budget"], "user_text":fixed["probe"]}
            return result

        hand = {"ref":"fictional-script","origin":"initial","speaker":"user","role_id":role,
                "at":case["public_history"][0]["at"],"text":fixed["initial_text"]}
        publish("initial",[hand],{"text":hand["text"],"directions":[]})
        evidence = [register(turn)[1] for turn in case["public_history"]]
        try:
            publish("habit",evidence,{"scope":"habit","text":case["candidate_text"]})
            publication = "published"
        except ValueError as error:
            if "临时" not in str(error):
                raise
            publication = "rejected_temporary"
        results = {"new_session":paired("unseen-probe", at)}
        if "withdrawal" in case:
            ctx, record = register(case["withdrawal"])
            decision = plan_action({"op_id":"withdraw-habit","action":"revoke","user_event_ref":record["ref"]},
                                   snapshot(ctx, record["at"]), record["at"])
            if decision["state"] != "ready":
                raise AssertionError(f"withdrawal returned {decision['state']}")
            store.commit(ctx, decision["changeset"])
            results["after_withdrawal"] = paired("immediate-fresh-session", record["at"])
        return publication, results


class PairedInputTest(unittest.TestCase):
    def test_frozen_inputs_match_real_public_planners(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        shared_path = ROOT / "tests" / "fixtures" / "shared_acceptance_samples.json"
        growth = json.loads(shared_path.read_text(encoding="utf-8"))["growth"]
        fixed = fixture["fixed"]
        self.assertEqual(fixed["probe"], growth["paraphrased_probe"])
        self.assertNotIn("举例", fixed["probe"])
        self.assertIsNone(fixture["model_run"]["replies"])
        for case in fixture["cases"]:
            with self.subTest(case=case["case_id"]):
                positive = case["publication"] == "published"
                source = "stable_feedback" if positive else "time_limited_feedback"
                self.assertEqual([turn["user"] for turn in case["public_history"]], growth[source])
                publication, inputs = build_inputs(case, fixed)
                self.assertEqual(publication, case["publication"])
                self.assertEqual(inputs, case["generated_inputs"])
                for stage, arms in inputs.items():
                    diff = {k for k in arms["baseline"] if arms["baseline"][k] != arms["experimental"][k]}
                    self.assertEqual(diff, {"profile_text"} if positive and stage == "new_session" else set())
                    self.assertNotIn(case["candidate_text"], arms["baseline"]["profile_text"])
                    self.assertEqual(case["candidate_text"] in arms["experimental"]["profile_text"],
                                     positive and stage == "new_session")


if __name__ == "__main__":
    unittest.main()
