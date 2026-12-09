"""Replay one fictional case, or validate the raw response returned by T07."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from persona_memory.consolidation import ProposalError, interpret, keys_for_lookup, prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, default=Path(__file__).with_name("noodle.json"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--job", action="store_true")
    mode.add_argument("--response", type=Path, help="raw model JSON (UTF-8) from the same fixed job")
    parser.add_argument("--registered-job", type=Path,
                        help="use a frozen ModelJob or a host report containing registered_job")
    args = parser.parse_args()
    if args.registered_job and not args.response:
        parser.error("--registered-job requires --response")
    if args.registered_job:
        saved = json.loads(args.registered_job.read_text(encoding="utf-8-sig"))
        job = saved.get("registered_job", saved)
        reply = args.response.read_text(encoding="utf-8-sig")
        result = {"mode": "registered_job_replay", "result": interpret(job, reply)}
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return
    case = json.loads(args.case.read_text(encoding="utf-8-sig"))
    job = prepare(case["batch"], case["previous"], case["policy"])
    if args.job:
        result = job
    else:
        reply = args.response.read_text(encoding="utf-8-sig") if args.response else case["recorded_output"]
        result = {"mode": "supplied_response" if args.response else "recorded_fixture",
                  "lookup": keys_for_lookup(case["batch"]), "job": job,
                  "result": interpret(job, reply)}
    # The command can be piped directly to T07 on Windows.
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


if __name__ == "__main__":
    try:
        main()
    except ProposalError as exc:
        problem = {"validation": "rejected", "path": exc.path, "detail": exc.detail}
        sys.stderr.buffer.write((json.dumps(problem, ensure_ascii=False) + "\n").encode("utf-8"))
        raise SystemExit(1)
