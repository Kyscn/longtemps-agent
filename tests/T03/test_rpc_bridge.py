"""Exercise T00's real RPC dispatch with an isolated SQLite file and fictional text."""
from copy import deepcopy
from importlib.util import find_spec
import itertools
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class RpcBridge(unittest.TestCase):
    def test_bad_quote_reclaims_batch_and_commit_replays_across_restart(self):
        for module in ("app.service", "store.api", "workspaces.api", "policy.api", "persona.api",
                       "retrieval.api", "sessions.api"):
            try:
                installed = find_spec("persona_memory." + module)
            except ModuleNotFoundError:
                installed = None
            if installed is None:
                self.skipTest(f"required integration module is not installed: {module}")
        from persona_memory.app import Service

        case = json.loads(Path(__file__).with_name("noodle.json").read_text(encoding="utf-8"))
        turn = case["batch"]["writable_turns"][0]
        main = {"audience_context":"private", "local_judgment":"ok", "role_id": turn["role_id"], "session_id": turn["session_id"],
                "turn_id": "synthetic-12", "origin": "main"}
        worker = dict(main, session_id="worker-synthetic", turn_id="job-1", origin="worker")
        request_numbers = itertools.count()

        def rpc(service, method, ctx, payload, *, error=None):
            rid = f"synthetic-r{next(request_numbers)}"
            answer = service.handle({"type": "request", "contract": "1.0", "request_id": rid,
                                     "method": method, "context": ctx, "payload": payload})
            self.assertEqual(answer["request_id"], rid)
            if error:
                self.assertFalse(answer["ok"], (method, answer))
                self.assertEqual(answer["error"]["code"], error)
                return answer["error"]
            self.assertTrue(answer["ok"], (method, answer))
            return answer["result"]

        with TemporaryDirectory() as folder:
            db = Path(folder) / "synthetic.db"
            workspace = Path(folder) / "fictional-workspace"
            query = {"purpose": "extract", "source_session_id": main["session_id"], "reason": "manual"}
            with Service(db, workspace, clock=lambda: turn["at"]) as service:
                rpc(service, "turn.append", main, {
                    "op_id": "append-first", "user_event_ref": turn["ref"], "user_text": turn["text"],
                    "assistant_event_ref": "s007/125", "assistant_text": "原来是在那家吃的。",
                    "completed_at": turn["at"]})
                job = rpc(service, "job.prepare", worker, query)["job"]
                self.assertEqual(job["source_refs"], [turn["ref"]])
                out = case["recorded_output"]
                policy = json.loads(job["messages"][1]["content"])["policy"]
                fields = out["proposals"][0]["fields"]
                fields.update(owner_role="user", owner_name=None)
                fields["trait_matches"] = {d: v for d, v in fields["trait_matches"].items()
                                           if d in policy["directions"]}
                good = {"job_id": job["job_id"], "op_id": "apply-meal", "output": out}
                bad = deepcopy(good)
                bad["output"]["proposals"][0]["quotes"][0]["quote"] = "这句虚构的话没有出现过。"
                good["output"]["proposals"] += bad["output"]["proposals"]
                receipt = rpc(service, "job.complete", worker, good)
                self.assertEqual(1,receipt["rejected_proposals"])
                self.assertIsNone(rpc(service, "job.prepare", worker, query)["job"])
                self.assertEqual(receipt["state"], "complete")
                self.assertEqual(receipt["epoch"], job["expected_epoch"] + 1)

            with Service(db, workspace, clock=lambda: turn["at"]) as restarted:
                self.assertEqual(rpc(restarted, "job.complete", worker, good), receipt)
                self.assertIsNone(rpc(restarted, "job.prepare", worker, query)["job"])
                rows = list(restarted.store.records(main, "memories").values())
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["evidence_refs"], [turn["ref"]])
                self.assertEqual(rows[0]["confirmations_after_creation"], 0)
                self.assertEqual(rows[0]["revision"], 1)
                self.assertEqual(rows[0]["event_date"], "2026-11-24")
                self.assertEqual(restarted.store.role_snapshot(main)["epoch"], receipt["epoch"])


if __name__ == "__main__":
    unittest.main()
