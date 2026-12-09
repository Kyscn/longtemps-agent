"""Run the frozen gate audit plus the service and evaluator regression suites (no paid model calls)."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ,"PYTHONUTF8":"1","PYTHONDONTWRITEBYTECODE":"1"}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "gates.json"
        command = [sys.executable,"-B","-m","evaluation.audit","--owner-tests",
                   "--require-complete","--output",str(path)]
        audit = subprocess.run(command,cwd=root,env=env,check=False)
        report = json.loads(path.read_text(encoding="utf-8"))
    expected = {f"G{i:02d}" for i in range(1, 13)}
    failed = (bool(audit.returncode) or set(report["gates"]) != expected
              or any(row["status"] != "pass" for row in report["gates"].values())
              or any(row["status"] != "pass" for row in report["supplier_suites"]))
    report["additional_suites"] = []
    for name in ("integration","T09"):
        command = [sys.executable,"-B","-m","unittest","discover","-s",f"tests/{name}",
                   "-p","test_*.py","-v"]
        run = subprocess.run(command,cwd=root,env=env,check=False,capture_output=True,encoding="utf-8")
        report["additional_suites"].append({"suite":name,"exit_code":run.returncode,"output":run.stdout+run.stderr})
        print(f"{name}: {run.returncode}",flush=True)
        failed |= bool(run.returncode)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return int(failed)


if __name__=="__main__":
    raise SystemExit(main())
