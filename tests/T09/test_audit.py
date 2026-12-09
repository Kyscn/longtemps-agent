import json
import unittest

from evaluation.audit import group_status
from evaluation.audit_contract import GATES
from evaluation.audit_probes import Mismatch, S, inspect_t08


def fake_capture():
    rows = []
    for mode in ("on", "off"):
        main = "t08-fictional-main-"+mode
        for stage in ("ordinary","deep-1","deep-2","deep-3","public-after-1","public-after-2",
                      "public-after-3","after-limit","changed-topic","egg","after-egg-exit","after-restart"):
            private = stage.startswith("deep") or stage=="egg"
            text = "公开"
            if private:
                text = "SYNTH_T08_EGG_CLOUD_283" if stage=="egg" else S["isolation"]["archive_only_canary"]
            b = {"messages":[{"role":"user","content":text}]}
            if mode=="on" and not private:
                b["dsh_session_log"] = {"events":[{"type":"tool/result","data":{
                    "meta":{"marker":"SYNTH_T08_LOG_ONLY_091"},
                    "message":S["isolation"]["upload_positive_control"]}}]}
            rows.append({"mode":mode,"stage":stage,"phase":"restart" if stage=="after-restart" else "initial",
                         "session":stage+mode if private else main,"serialized_body":json.dumps(b)})
    return rows


class AuditTests(unittest.TestCase):
    def test_all_gates_have_owned_assertions(self):
        self.assertEqual(set(GATES),{f"G{i:02d}" for i in range(1,13)})
        for owners, rows in GATES.values():
            self.assertTrue(owners)
            self.assertTrue(all(name and recipe and expected for name, recipe, expected in rows))
        self.assertEqual(group_status([{"status":"blocked"},{"status":"pass"}]),"partial")
        self.assertEqual(group_status([{"status":"fail"},{"status":"pass"}]),"fail")

    def test_capture_detects_private_extension_field(self):
        rows = fake_capture()
        self.assertEqual(inspect_t08(rows)["main"],16)
        data = json.loads(rows[-1]["serialized_body"])
        data["other_extension"] = {"tool_args":S["isolation"]["archive_only_canary"]}
        rows[-1]["serialized_body"] = json.dumps(data)
        with self.assertRaises(Mismatch):
            inspect_t08(rows)

    def test_missing_restart_or_absent_log_control_cannot_pass(self):
        rows = fake_capture()
        with self.assertRaises(Mismatch):
            inspect_t08(rows[:-1])
        body = json.loads(rows[0]["serialized_body"])
        body["dsh_session_log"]["events"] = []
        rows[0]["serialized_body"] = json.dumps(body)
        with self.assertRaises(Mismatch):
            inspect_t08(rows)
