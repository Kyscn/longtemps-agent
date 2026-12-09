"""Replay the exact fictional provider output against the production proposal validator."""
import argparse
import json
from pathlib import Path

from persona_memory.consolidation.api import prepare, interpret


def diagnose(report):
    call = report["backend_model_calls"][0]
    payload = json.loads(call["messages"][1]["content"])
    inputs = [dict(row, origin="main", role_id=call["case_id"], speaker="user", completed=True)
              for row in payload["writable"]]
    batch = {"role_id":call["case_id"], "expected_epoch":1, "purpose":"extract",
             "batch_id":"t09-diagnostic", "writable_turns":inputs, "overlap_turns":[],
             "topic_table":payload["policy"]["topic_catalog"]}
    job = prepare(batch, [], payload["policy"])
    try:
        result = interpret(job, call["text"])
        return {"accepted":True, "count":len(result["proposals"])}
    except ValueError as exc:
        return {"accepted":False, "reason":str(exc)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    print(json.dumps(diagnose(json.loads(parser.parse_args().capture.read_text(encoding="utf-8"))),
                     ensure_ascii=False))
