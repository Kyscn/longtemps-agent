"""Offline reproduction from the W3 archive. Never write to tracked reports."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from runner import BASE, ROOT, HERE, B, OUT

SUITES = ("RC060","integration","V20","RC044","RC050","T01","T02","T03","T04","T05","T06",
          "T08","T09","v205_bench","v205_w1","v205_w2","v205_w3","v205_w4")
TREES = {"tests/v205_bench":"e48a8e56cac977533e5d2f263a17fb5e7e89c2b9",
         "tests/v205_w1":"abc659b5e7ee05e097e441186eb4ae7870315235",
         "tests/v205_w2":"e3dd8aa9978d93a77bbd110eb60b035553eee721",
         "tests/v205_w3":"0d27494eaa6323f3a42afa293e80b4a86404c4b0",
         "dsh":"0712eab61b86d4bd02dc6646b41049c23d6614b8",
         "persona_memory/store/migrations":"d19e36a9c24307ed8a227948707aa4fd6c3cc249"}
FROZEN = tuple(TREES)
KNOWN = {"test_preferences","test_preferences_before_refinement","test_prefetch"}


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT).decode("utf8").strip()


def check():
    assert __debug__ and sys.dont_write_bytecode
    assert git("branch","--show-current")=="feat/v2.0.5-architecture-rebuild"
    assert git("merge-base",BASE,"HEAD")==BASE and (git("rev-parse","HEAD")==BASE or
            git("show","-s","--format=%P","HEAD") in (BASE,"01c4c13fa5d9418aef9c3f670ac351131229cc3a"))
    assert not git("diff","--name-only",BASE,"--",*FROZEN)
    for path in git("diff","--name-only",BASE,"--","tests").splitlines():
        assert "tests/v205_w4/" in path,path
    assert len(TREES)==6 and all(git("rev-parse",BASE+":"+k)==git("rev-parse","HEAD:"+k)==v
                                  for k,v in TREES.items())
    assert not git("ls-files","--others","--exclude-standard","--",*FROZEN)
    files = json.loads((B/"reports/dataset_manifest.json").read_bytes())["files"]
    assert len(files)==10 and all(sha256((B/p).read_bytes()).hexdigest()==h for p,h in files.items())
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1",11434))==10061
    for pattern in ("*.pyc","__pycache__"):
        assert not any(ROOT.rglob(pattern)),pattern
    return {p:git("rev-parse",BASE+":"+p) for p in FROZEN}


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
            for name in ("persona_memory","tests/v205_w4"):
                shutil.copytree(ROOT/name,path/name,dirs_exist_ok=True,ignore=shutil.ignore_patterns("reports"))
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT"}}
        env.update(PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1",HOME=tmp,APPDATA=tmp,LOCALAPPDATA=tmp,
                   USERPROFILE=tmp,TEMP=tmp,TMP=tmp,TMPDIR=tmp)
        subprocess.run(["node","src/host/build.mjs"],cwd=path/"dsh",env=env,check=True)
        yield path,env


def suite(path,env,name):
    cmd = [sys.executable,"-B","-m","unittest","discover","-s",name,"-p","test_*.py","-v"]
    run = subprocess.run(cmd,cwd=path,env=env,capture_output=True,encoding="utf8",errors="replace")
    text = run.stderr
    failures = re.findall(r"^(?:FAIL: |AssertionError: ).*",text,re.M)
    skipped = re.findall(r"^(\w+) .*? \.\.\. skipped (.+)$",text,re.M)
    total = re.search(r"Ran (\d+) tests?",text)
    if name=="tests/RC060":
        assert run.returncode==1 and "FAILED (failures=3)" in text and "Ran 248 tests" in text,text[-2000:]
        assert {line.split()[1] for line in failures if line.startswith("FAIL: ")}==KNOWN
        assert len(failures)==6
    elif run.returncode or not total or not int(total[1]):
        raise RuntimeError(text[-4500:])
    assert len(skipped)==(int(m[1]) if (m:=re.search(r"skipped=(\d+)",text)) else 0),text[-900:]
    record = dict(total=int(total[1]),failed=len(failures)//2,skipped=len(skipped),
                  failures=failures,skips=skipped)
    record["passed"]=record["total"]-record["failed"]-record["skipped"]
    print(name,record["passed"],"/",record["total"],"skips",skipped,flush=True)
    return record


def regression(base, path, env, full):
    results = {}
    history = {}
    if full:
        for name in ("RC060","V20","T06"):
            history[name]=suite(*base,"tests/"+name)
    for item in [k for k in SUITES if k!="integration"] if full else SUITES[-5:]:
        result=results[item]=suite(path,env,"tests/"+item)
        if item in history:
            assert result==history[item],(item,history[item],result)
        elif item not in ("V20","T06"):
            assert not result["skipped"],item
    for key,n in dict(v205_bench=8,v205_w1=19,v205_w2=45,v205_w3=37,integration=197).items():
        if key in results:
            assert results[key]["passed"]==n
    if full:
        for name in ("evaluation/formal_retrieval_v2","benchmarks"):
            results[name]=suite(path,env,name)
            assert not results[name]["skipped"]
        dsh=path/"dsh"
        tests=[file for folder in ("host","isolation") for file in sorted((dsh/"tests"/folder).glob("*.test.mjs"))]
        run=subprocess.run(["node","--test","--test-timeout=40000","--test-reporter=tap",*tests],
                           cwd=dsh,env=env,capture_output=True)
        assert not run.returncode and b"# pass 222" in run.stdout and b"# fail 0" in run.stdout,(
            re.findall(rb"not ok .*",run.stdout),run.stderr[-1000:])
        print("DSH 222/222",flush=True)
        results["DSH"]=dict(total=222,passed=222,failed=0,skipped=0)
    return dict(suites=results,history=history)


def main(full,export=None):
    frozen = check()
    with isolated(False) as base, isolated(True) as (path,env):
        work = path/"tests/v205_w4"
        command = [sys.executable,"-B","-c",
                   "import sys;sys.path.insert(0,'tests/v205_w4');from runner import main,Path;main(Path(sys.argv[1]))",base[0]]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(2) as pool:
            def integration():
                with isolated(True) as isolated_src:
                    return suite(*isolated_src,"tests/integration")
            if full:
                integration_result = pool.submit(integration)
            suites = pool.submit(regression,base,path,env,full)
            subprocess.run(command,cwd=path,env=env,check=True)
            evidence = suites.result()
            if full:
                result = integration_result.result()
                assert result["total"] == result["passed"] == 197
                evidence["suites"]["integration"]=result
        evidence["frozen"]=frozen
        evidence["schema"]=json.loads(subprocess.check_output([sys.executable,"-B","-c","""
from persona_memory.ledger import LedgerStore
from persona_memory.store.ledger_index import _TABLES, PRIVACY_POLICY_VERSION
import json
with LedgerStore(':memory:') as db, db.ledger_index.connection() as conn:
    version=db.store._db.execute('PRAGMA user_version').fetchone()[0]
    schema=conn.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0]
    tables={k:conn.execute('SELECT sql FROM sqlite_master WHERE name=?',(k,)).fetchone()[0] for k in _TABLES}
    assert (version,schema,PRIVACY_POLICY_VERSION,len(tables))==(13,'1',20501,6)
    print(json.dumps(dict(version=version,index_schema_version=schema,privacy=PRIVACY_POLICY_VERSION,tables=tables)))
"""],cwd=path,env=env))
        index="persona_memory/store/ledger_index.py"
        assert (base[0]/index).read_text().split("class LedgerIndex:")[0]==(path/index).read_text().split("class LedgerIndex:")[0]
        reports=work/"reports"
        summary=reports/"v205_w4_report.json"
        report=json.loads(summary.read_bytes())
        report.update(evidence)
        summary.write_bytes((json.dumps(report,sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode())
        if full:
            subprocess.run([sys.executable,"-B",work/"scale.py"],cwd=path,env=env,check=True)
            scale=json.loads((reports/"v205_w4_scale_report.json").read_bytes())
            if export:
                assert export.parent==ROOT and export.name.startswith(".runtime-w4-")
                shutil.copytree(reports,export)
            for row in scale:
                assert all(x["ms"]<=x["limit"] for x in row["races"]),row["races"]
                goal={194:150,512:250,2048:500}.get(row["n"])
                if goal:
                    assert row["ms"]["total"][1]<=goal
        if not export and (OUT/"v205_w4_ablation.json").exists():
            expected=json.loads((OUT/"v205_w4_ablation.json").read_bytes())
            assert expected==json.loads((reports/"v205_w4_ablation.json").read_bytes())
    assert check()==frozen
    print("W4 verified",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--full",action="store_true")
    parser.add_argument("--export",type=Path,help="fresh, untracked .runtime-w4-* folder only")
    args=parser.parse_args()
    main(args.full,args.export.resolve() if args.export else None)
