"""Reproduce W2 on offline copies. The checked-in evidence stays byte-for-byte intact."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
BASE = "61f450e8d094c853f4c1de0738944e645a6f6c48"
SUITES = ("RC060","integration","V20","RC044","RC050","T01","T02","T03","T04","T05","T06",
          "T08","T09","v205_bench","v205_w1","v205_w2")
EXISTING = {"test_preferences","test_preferences_before_refinement","test_prefetch"}


@contextmanager
def isolated(candidate):
    with TemporaryDirectory(dir=ROOT) as tmp:
        path = Path(tmp)
        archive = path/"src.zip"
        subprocess.run(["git","-c","core.autocrlf=false","archive","--format=zip","-o",archive,BASE],
                       cwd=ROOT,check=True)
        with ZipFile(archive) as source:
            source.extractall(path)
        if candidate:
            for name in ("persona_memory","tests/v205_w2"):
                shutil.copytree(ROOT/name,path/name,dirs_exist_ok=True)
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT"}}
        env.update(PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1",HOME=tmp,APPDATA=tmp,LOCALAPPDATA=tmp,
                   USERPROFILE=tmp,TEMP=tmp,TMP=tmp,TMPDIR=tmp)
        subprocess.run(["node","src/host/build.mjs"],cwd=path/"dsh",env=env,check=True)
        yield path,env


def suite(path,env,name,expected=None):
    cmd = [sys.executable,"-B","-m","unittest","discover","-s",name,"-p","test_*.py"]
    run = subprocess.run(cmd,cwd=path,env=env,capture_output=True,encoding="utf8",errors="replace")
    text = run.stderr
    print(name,*re.findall(r"^(?:Ran |OK|FAILED|FAIL: |ERROR: ).*",text,re.M),flush=True)
    failures = re.findall(r"^(?:FAIL: |AssertionError: ).*",text,re.M)
    if name=="tests/RC060":
        assert run.returncode==1 and "FAILED (failures=3)" in text and "Ran 248 tests" in text
        assert {line.split()[1] for line in failures if line.startswith("FAIL: ")}==EXISTING
        if expected is not None:
            assert failures==expected
    elif run.returncode or not re.search(r"Ran [1-9]",text):
        raise RuntimeError(text)
    return failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full",action="store_true",help="include historical baseline, all Python and DSH suites")
    full = parser.parse_args().full
    if not __debug__ or not sys.dont_write_bytecode:
        raise RuntimeError("use python -B without optimization")
    with socket.socket() as sock:
        result=sock.connect_ex(("127.0.0.1",11434))
        if result!=10061:
            raise RuntimeError(f"Expected offline Windows loopback refusal, got {result}")
    expected = None
    if full:
        with isolated(False) as (path,env):
            expected=suite(path,env,"tests/RC060")
    with isolated(True) as (path,env):
        subprocess.run([sys.executable,"-B","tests/v205_w2/runner.py"],cwd=path,env=env,check=True)
        for item in SUITES if full else SUITES[-3:]:
            suite(path,env,"tests/"+item,expected)
        if full:
            suite(path,env,"evaluation/formal_retrieval_v2")
            suite(path,env,"benchmarks")
            dsh=path/"dsh"
            tests=[file for folder in ("host","isolation") for file in sorted((dsh/"tests"/folder).glob("*.test.mjs"))]
            out=subprocess.check_output(["node","--test","--test-timeout=40000","--test-reporter=tap",*tests],
                                        cwd=dsh,env=env)
            assert b"# pass 222" in out and b"# fail 0" in out
            print("DSH 222/222")


if __name__=="__main__":
    main()
