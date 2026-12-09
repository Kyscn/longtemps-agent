import unittest
from unittest.mock import patch
from evaluation.service import Client, RPCError, fixed_proposal, observe, probe
from evaluation.service_model import ConfiguredModel, LOCAL_MODEL, ModelUnavailable


class SyntheticServiceTest(unittest.TestCase):
    def test_model_replay_defaults_to_local_and_reports_unavailability(self):
        with patch.dict("os.environ", {}, clear=True), patch("evaluation.service_model.shutil.which") as find_dsh:
            model = ConfiguredModel.from_environment()
            self.assertEqual(model.name, LOCAL_MODEL)
            with patch("evaluation.service_model.ollama_chat", side_effect=ModelUnavailable("offline")):
                with self.assertRaisesRegex(ModelUnavailable, "offline"):
                    model.generate([{"role":"user","content":"测试。"}], purpose="test")
            find_dsh.assert_not_called()

    def test_explicit_model_endpoint_is_preserved(self):
        env = {"T09_MODEL_URL":"http://localhost:9999/v1/chat/completions","T09_MODEL_NAME":"chosen"}
        with patch.dict("os.environ", env, clear=True):
            model = ConfiguredModel.from_environment()
        self.assertEqual((model.url, model.name, model.local_ollama), (env["T09_MODEL_URL"], "chosen", False))

    def test_transport_requires_matching_request_id(self):
        def mixed(envelope):
            return {"type":"response", "contract":"1.0", "request_id":"different", "ok":True, "result":{}}
        with self.assertRaisesRegex(RPCError, "invalid response"):
            Client(mixed).call("health", {}, {})

    def test_gold_is_evaluator_only(self):
        seen = []
        class Model:
            def generate(self, messages, **options):
                seen.append(str(messages))
                return {"text":"蓝。", "usage":None}
        def send(e):
            seen.append(str(e["payload"]))
            result = {"public_items":[], "budget":{}}
            if e["method"] == "turn.prepare":
                result["profile_text"] = "虚构角色"
            return {**e, "type":"response", "ok":True, "result":result}
        question = {"id":"q", "expected_ids":["gold-secret"], "rubric":"gold-secret",
                    "answer_terms":["gold-secret"], "forbidden_terms":["gold-secret"], "text":"什么颜色？"}
        row = probe(Client(send), None, "role", question, 0, Model())
        self.assertTrue(all("gold-secret" not in entry for entry in seen))
        self.assertIsNone(observe(question, row, None)["candidate_has_expected"])

    def test_unstated_date_and_unpublished_topic(self):
        record = {"kind":"fact", "text":"我喜欢用蓝线。", "topics":["织物"], "entities":["线"],
                  "importance":.4, "attributes":{"color":"蓝", "size":"长"}, "event_date":"2023-01-01",
                  "age_days":55}
        fields = fixed_proposal(record, "s/1", {"饮食"})["fields"]
        self.assertIsNone(fields["event_date"])
        self.assertEqual(["未归类"], fields["topics"])
        self.assertEqual(["蓝"], [a["value"] for a in fields["attributes"]])

    def test_missing_trace_is_distinct_from_empty_recall(self):
        state = {"prefetch_trace":{"candidates":[]}, "tool_trace":{"candidates":[
                 {"memory_id":"m2", "selected":False}, {"memory_id":"m1", "selected":True}]},
                 "model_metrics":None}
        outcome = observe({"expected_ids":["e2"]}, state, {"m2":["e2"], "m1":["e1"]})
        self.assertTrue(outcome["candidate_has_expected"])
        self.assertFalse(outcome["public_selection_has_expected"])
        self.assertIsNone(outcome["model_received_evidence_ids"])
