"""Run the independent G01–G12 matrix from the prototype root."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timezone

from . import audit_probes, audit_service
from .audit_contract import GATES
from .audit_probes import Missing, Mismatch, ROOT, SAMPLE_PATH


def probe(group, name, recipe, expected, owners):
    item = {"probe":name,"input":recipe,"expected":expected,"owners":owners.split(),
            "reproduce":f"python -m evaluation.audit --gate {group} --probe {name}"}
    fn = next((getattr(m,name) for m in (audit_probes,audit_service) if hasattr(m,name)), None)
    try:
        if fn is None:
            raise Missing("缺少可独立检查的本项联调实证。")
        item.update(actual=fn(),status="pass")
    except (Missing, ModuleNotFoundError) as exc:
        item.update(actual=str(exc),status="blocked")
    except Mismatch as exc:
        item.update(actual=exc.detail,status="fail")
    except Exception as exc:
        item.update(actual=f"{type(exc).__name__}: {exc}",status="error")
    return item


def group_status(rows):
    statuses = {r["status"] for r in rows}
    if "fail" in statuses or "error" in statuses:
        return "fail"
    if statuses == {"pass"}:
        return "pass"
    return "partial" if "pass" in statuses else "blocked"


def owner_tests(owner):
    directory = ROOT / "tests" / owner
    files = sorted(directory.glob("test_*.py"))
    cmd = [sys.executable,"-B","-X","utf8","-m","unittest","discover","-s",f"tests/{owner}","-p","test_*.py","-v"]
    result = {"group":owner,"command":subprocess.list2cmdline(["python",*cmd[1:]])}
    if not files:
        return dict(result,status="blocked",actual="无可发现的单测文件")
    result["files"] = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    try:
        run = subprocess.run(cmd,cwd=ROOT,env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1","PYTHONUTF8":"1"},
                             capture_output=True,encoding="utf-8",errors="replace",timeout=120)
    except subprocess.TimeoutExpired:
        return dict(result,status="error",actual="单组超过120秒")
    matches = re.search(r"Ran (\d+) tests? in ",run.stderr)
    n = int(matches.group(1)) if matches else 0
    result.update(exit_code=run.returncode,executed=n,actual=(run.stderr+run.stdout).strip(),
                  status="pass" if not run.returncode and n else "fail")
    return result


def node_tests(owner, directory):
    cwd = ROOT/"dsh"
    files = [p.relative_to(cwd).as_posix() for p in sorted((cwd/"tests"/directory).glob("*.test.mjs"))]
    cmd = ["node","--test",*files]
    detail = {"group":owner+"-TS","command":subprocess.list2cmdline(cmd),"cwd":"原型/dsh"}
    if not files:
        return dict(detail,status="blocked",actual="无可发现的 Node 测试文件")
    try:
        run=subprocess.run(cmd,env={**os.environ,"PYTHONDONTWRITEBYTECODE":"1"},cwd=cwd,capture_output=True,
                           encoding="utf-8",errors="replace",timeout=90)
    except (FileNotFoundError,subprocess.TimeoutExpired) as exc:
        return dict(detail,status="error",actual=str(exc))
    log=run.stdout+run.stderr
    summary=re.search(r"(?:ℹ |# )pass (\d+)\s",log)
    n=int(summary.group(1)) if summary else 0
    skipped=re.search(r"(?:ℹ |# )skipped (\d+)",log)
    missed=int(skipped.group(1)) if skipped else 0
    return dict(detail,status="fail" if run.returncode else "partial" if missed or not n else "pass",
                executed=n,skipped=missed,exit_code=run.returncode,actual=log)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate",choices=list(GATES))
    parser.add_argument("--probe")
    parser.add_argument("--output",type=Path)
    parser.add_argument("--owner-tests",action="store_true",help="另外复跑T01至T08的Python专项测例")
    parser.add_argument("--require-complete",action="store_true")
    args = parser.parse_args(argv)
    if args.probe and (not args.gate or args.probe not in [r[0] for r in GATES[args.gate][1]]):
        parser.error("--probe requires --gate and a probe belonging to it")
    report = {"schema":1,"utc":datetime.now(timezone.utc).isoformat(),"python":sys.version,
              "oracle":"冻结的G01-G12断言与公共JSON；虚构数据；天数为虚拟回放时钟",
              "sample_sha256":hashlib.sha256(SAMPLE_PATH.read_bytes()).hexdigest(),
              "assertions_sha256":hashlib.sha256(Path(__file__).with_name("audit_contract.py").read_bytes()).hexdigest(),
              "slice":bool(args.probe),"gates":{}}
    for gate,(owners,checks) in GATES.items():
        if args.gate and args.gate != gate:
            continue
        rows = [probe(gate,*p,owners) for p in checks if not args.probe or args.probe==p[0]]
        report["gates"][gate] = {"status":group_status(rows),"probes":rows}
    if args.owner_tests:
        report["supplier_suites"] = [owner_tests(f"T{n:02}") for n in (1,2,3,4,5,6,8)]
        report["supplier_suites"].extend([node_tests("T07","host"),node_tests("T08","isolation")])
        report["supplier_scope"] = "专项自测为旁证。DSH 使用现有产物和测试源，独立桌面实际请求另见 G05/G07/G10/G12。"
    if args.output:
        args.output.parent.mkdir(exist_ok=True,parents=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print({g:r["status"] for g,r in report["gates"].items()})
    else:
        print(json.dumps(report,ensure_ascii=False,indent=2))
    statuses = [g["status"] for g in report["gates"].values()]
    return int("fail" in statuses or (args.require_complete and any(s!="pass" for s in statuses))
               or any(r["status"]=="fail" for r in report.get("supplier_suites",[])))


if __name__ == "__main__":
    raise SystemExit(main())
