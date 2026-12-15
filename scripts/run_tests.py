"""Build the DSH host renderer and run the discovered Python suites and optional Node suites."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def ensure_dsh_build() -> bool:
    """Build dsh/dist from dsh/src before running suites (dsh/dist is gitignored on clean clones)."""
    dsh_dir = REPO / "dsh"
    build_script = dsh_dir / "src" / "host" / "build.mjs"
    if not build_script.is_file():
        return True
    node_bin = shutil.which("node")
    if not node_bin:
        if (dsh_dir / "dist" / "host" / "expression.js").is_file():
            print("  [BUILD] node not found; reusing existing dsh/dist/", flush=True)
            return True
        print("  [BUILD] FAIL: node (>=24) is required to build dsh/dist/ on a clean checkout.", flush=True)
        return False
    proc = subprocess.run(
        [node_bin, "src/host/build.mjs"],
        cwd=dsh_dir,
        env=ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    ok = proc.returncode == 0
    print(f"  [BUILD] dsh/src/host/build.mjs {'PASS' if ok else 'FAIL'}", flush=True)
    if not ok:
        print((proc.stdout + "\n" + proc.stderr)[-1200:], flush=True)
    return ok


def run_python_suites() -> tuple[int, int, int, bool]:
    suite_dirs = [p for p in sorted((REPO / "tests").iterdir()) if p.is_dir() and p.name != "fixtures"]
    eval_suite = REPO / "evaluation" / "formal_retrieval_v2"
    if (eval_suite / "test_gates.py").is_file():
        suite_dirs.append(eval_suite)

    total_pass = 0
    total_fail = 0
    total_skip = 0
    all_ok = True
    for suite_dir in suite_dirs:
        rel = suite_dir.relative_to(REPO).as_posix()
        cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-s", rel, "-p", "test_*.py"]
        proc = subprocess.run(cmd, cwd=REPO, env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = proc.stdout + "\n" + proc.stderr
        m_ran = re.search(r"Ran (\d+) tests?", out)
        ran = int(m_ran.group(1)) if m_ran else 0
        m_skip = re.search(r"skipped=(\d+)", out)
        m_fail = re.search(r"failures=(\d+)", out)
        m_err = re.search(r"errors=(\d+)", out)
        skipped = int(m_skip.group(1)) if m_skip else 0
        failed = (int(m_fail.group(1)) if m_fail else 0) + (int(m_err.group(1)) if m_err else 0)
        passed = max(0, ran - skipped - failed)
        total_pass += passed
        total_fail += failed
        total_skip += skipped
        ok = proc.returncode == 0 and failed == 0
        status = "PASS" if (ok and skipped == 0) else (f"PASS ({skipped} skipped)" if ok else "FAIL")
        print(f"  [PY] {rel:34s} {status} (pass={passed}, fail={failed}, skipped={skipped})", flush=True)
        if not ok:
            all_ok = False
            print(out[-1200:], flush=True)
    return total_pass, total_fail, total_skip, all_ok


def run_node_suites() -> tuple[int, int, int, bool]:
    dsh_dir = REPO / "dsh"
    total_pass = 0
    total_fail = 0
    total_skip = 0
    all_ok = True
    for sub in ("tests/host", "tests/isolation"):
        files = sorted(str(p.relative_to(dsh_dir)) for p in (dsh_dir / sub).glob("*.test.*"))
        proc = subprocess.run(["node", "--test", *files], cwd=dsh_dir, env=ENV, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = proc.stdout + "\n" + proc.stderr
        m_pass = re.search(r"(?:^|\s)pass\s+(\d+)", out, re.M)
        m_fail = re.search(r"(?:^|\s)fail\s+(\d+)", out, re.M)
        m_skip = re.search(r"(?:^|\s)skipped\s+(\d+)", out, re.M)
        m_cancel = re.search(r"(?:^|\s)cancelled\s+(\d+)", out, re.M)
        p_cnt = int(m_pass.group(1)) if m_pass else 0
        f_cnt = int(m_fail.group(1)) if m_fail else -1
        s_cnt = (int(m_skip.group(1)) if m_skip else 0) + (int(m_cancel.group(1)) if m_cancel else 0)
        total_pass += p_cnt
        total_fail += max(0, f_cnt)
        total_skip += s_cnt
        ok = proc.returncode == 0 and f_cnt == 0
        status = "PASS" if (ok and s_cnt == 0) else (f"PASS ({s_cnt} skipped)" if ok else "FAIL")
        print(f"  [JS] dsh/{sub:30s} {status} (pass={p_cnt}, fail={f_cnt}, skipped={s_cnt})", flush=True)
        if not ok:
            all_ok = False
            print(out[-1200:], flush=True)
    return total_pass, total_fail, total_skip, all_ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-node", action="store_true", help="Also run the 189 Node host and isolation tests under dsh/.")
    parser.add_argument("--skip-build", action="store_true", help="Skip running dsh/src/host/build.mjs before tests.")
    args = parser.parse_args()

    if not args.skip_build:
        if not ensure_dsh_build():
            return 1

    py_pass, py_fail, py_skip, py_ok = run_python_suites()
    print(f"Python summary: pass={py_pass}, fail={py_fail}, skipped={py_skip} -> {'PASS' if py_ok else 'FAIL'}", flush=True)
    ok = py_ok

    if args.with_node:
        js_pass, js_fail, js_skip, js_ok = run_node_suites()
        print(f"Node summary  : pass={js_pass}, fail={js_fail}, skipped={js_skip} -> {'PASS' if js_ok else 'FAIL'}", flush=True)
        ok = ok and js_ok

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
