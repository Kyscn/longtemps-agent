"""F7 isolated acceptance. No network except the dedicated loopback provider.
All writes from inherited runners go to disposable copies, never legacy reports.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import traceback
import uuid
import threading
from unittest.mock import patch

import run_f4a_regression as old
from test_f7_native_recall import OUT, R1, R2, R3, EXTRA, contracts, dataset, write
from persona_memory.ledger.hybrid_recall import OPERATING_POINT

ROOT=old.ROOT
HERE=old.HERE
REL=HERE.relative_to(ROOT)
PY=old.PY
PARENT="c6eaff94d726f46d3f3c97b368b580ee4fb76cdf"
BRANCH="feat/v2.0.6-stoploss-rebuild"
FILES={"persona_memory/store/api.py","persona_memory/app/conversation.py","dsh/src/index.ts",
       "dsh/src/host/plugin.ts",*("persona_memory/ledger/"+n+".py" for n in
       "fusion relations recall_request inventory inventory_identity hybrid_recall".split())}
NEW={"test_f7_"+n for n in ("exact_text.py","native_recall.py","turn_sequence.py",
                            "startup_generation.mjs","native_host.mjs")}|{"run_f7_seal.py"}
git=old.w4.git
read=old.read
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
opening=read(R1/"opening.json")
R3_PIN="9edcb4c5ae314378a1b11326c0cf757f02b1a0544c772b9a4115b53511fc697f"
R3_BOUNDARY_PIN="56e2a6c2f0f8fe8e9178980893a31ba9bfe28dc0140faa173e534b849d28268c"
ARCHIVES={
    R1:(21,"017d4679baf45f073b62904e3907bad198984f7a10e074fcaaedc1c997093a77"),
    R2:(67,"9c17b6f2345abe7ec3b60451a3e9f667a97d828276ae545cbc59e5f4de22583d"),
    R3:(69,"959ce2405a144e9c77e261585f90a4362af0b6af5e2f9acde4b2a06e7e959cbe")}
ARCHIVE_PIN="2e657b029cdb184aa35618f8e3c5e30a24d4918d37576d55c7e7e41f49f60113"
r3_boundary=read(R3/"boundary.json")
baseline=read(R3/"r3_baseline.json")
F4A=(REL/"run_f4a_regression.py").as_posix()
CAPTURE="dsh/tests/"+old.CAPTURE
OLD_F4A_SHA256="c15242335de18e942a8f572cad9668c5b9e298d95fc630a4681b05d0efac5ba5"
R4_F4A_SHA256="b33e0ead37c7bc3f818fa915441b6efb588eeb066f7ec7ab499e469cbc1a1839"
ADAPTERS={CAPTURE:old.R4_CAPTURE_SHA256,F4A:R4_F4A_SHA256}
os.environ.update(PYTHONUTF8="1",W5_MODE="fast",W5_RUN="fast",W5_PHASE="real",W5_ID=uuid.uuid4().hex,
                  NO_PROXY="127.0.0.1,localhost",OLLAMA_NO_CLOUD="1")
for name in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","F7_REAL","F7_PACKAGE"):
    os.environ.pop(name,None)
sys.path.insert(0,str(old.W5))
import base as w5
from audit5 import cold_ok
env5=w5.env
def localenv(tmp):
    return dict(OLLAMA_NO_CLOUD="1",NO_PROXY="127.0.0.1,localhost",F7_PYTHON=sys.executable,
                PERSONA_MEMORY_PYTHON=sys.executable,DSH_HOME=str(tmp))
w5.env=lambda root:{**env5(root),**localenv(root)}
subprocess.Popen=old.Utf8Child
assert Path.cwd()==ROOT and sys.flags.utf8_mode and sys.dont_write_bytecode and not sys.flags.optimize
assert os.environ["PYTHONDONTWRITEBYTECODE"]=="1"
assert old.EVIDENCE==dict(mask="0xfff",cores=12,priority=16384)


def scan(changed):
    names=set()
    ids=set()
    def add(strings):
        for word in strings:
            if isinstance(word,str) and re.search("[\u3400-\u9fff]",word):
                names.add(word)
    for row in dataset()+EXTRA:
        ids.add(row["id"])
        add([row["question"],*row["terms"],*row["rows"],*row["expected"]])
    f4=read(HERE/"gen600_dataset.json")
    assert len(f4["rows"])==600 and len(f4["extra"])==30
    for row in f4["rows"]+f4["extra"]:
        ids.add(row["id"])
        add([row["text"],row["domain"],*row.get("lines",[]),*row.get("members",[])])
    for row in read(ROOT/"tests/v206_bench/reports/dataset.json"):
        ids.add(row["id"])
        add(row["names"])
        add(r["text"] for r in row["rows"])
    # Scan additions as written, preserving indentation and intra-line spaces.
    token=re.compile(r"(?<![A-Za-z0-9_])(?:"+"|".join(map(re.escape,sorted(ids)))+r")(?![A-Za-z0-9_])")
    hex_literal=re.compile(r"(?<![A-Za-z0-9_])0[xX](?:_?[A-Fa-f0-9])+(?![A-Za-z0-9_])")
    hits=[]
    for path in sorted(changed):
        patch=subprocess.check_output(["git","-c","core.autocrlf=false","diff","--unified=0",
                                       "--no-color",PARENT,"--",path]).decode("utf8")
        lines=[line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++ ")]
        body="\n".join(lines)
        hits.extend([path,n] for n in sorted(names) if n in body)
        body=hex_literal.sub(lambda m:" "*len(m[0]),body)
        hits.extend([path,m[0]] for m in token.finditer(body))
    return dict(f4_main=len(f4["rows"]),f4_extra=len(f4["extra"]),identifiers=len(ids),chinese=len(names),hits=hits)


def archive_map():
    assert sha(R3/"f7_r3_manifest.json")==R3_PIN and sha(R3/"boundary.json")==R3_BOUNDARY_PIN
    manifest=read(R3/"f7_r3_manifest.json")
    expected={**manifest["archives"],R3.name:{**manifest["files"],"f7_r3_manifest.json":R3_PIN}}
    frozen={}
    for folder,(count,pin) in ARCHIVES.items():
        files={p.relative_to(folder).as_posix():sha(p) for p in w5.regular(folder)}
        assert len(files)==count and w5.digest(files)==pin
        frozen[folder.name]=files
    assert frozen==expected and w5.digest(frozen)==ARCHIVE_PIN
    assert frozen[R1.name]==read(R2/"r2_baseline.json")["r1"]
    return frozen


def pinned(root):
    hashes={k:sha(root/k) for k in sorted(FILES)}
    assert len(hashes)==10 and hashes==r3_boundary["files"]
    assert production(root)==r3_boundary["production"]
    assert {k:sha(root/k) for k in ADAPTERS}==ADAPTERS
    proof=old.dsh_proof(root/"dsh/tests")
    assert proof["reconstructed"]==r3_boundary["dsh"]
    assert old.w4.tree_hash(root/"dsh/tests")==old.R4_DSH_SHA256
    return dict(files=hashes,dsh_proof=proof,test_adapters=ADAPTERS)


def locks():
    contracts()
    dataset()
    frozen=archive_map()
    legacy=opening["legacy"].copy()
    assert legacy.pop(F4A)==OLD_F4A_SHA256
    assert len(legacy)==21 and all(sha(ROOT/k)==v for k,v in legacy.items())
    fixed=NEW-{"run_f7_seal.py","test_f7_native_recall.py"}
    scripts=read(R3/"f7_r3_manifest.json")["scripts"]
    assert len(fixed)==4 and all(sha(HERE/k)==scripts[k] for k in fixed)
    return dict(**pinned(ROOT),locked=10,legacy_frozen=21,unit_frozen=sorted(fixed),
                previous_adapters={CAPTURE:old.OLD_CAPTURE_SHA256,F4A:OLD_F4A_SHA256},
                archives={k:dict(count=len(v),sha256=w5.digest(v)) for k,v in frozen.items()},
                archive_sha256=w5.digest(frozen),r3_manifest=R3_PIN,r3_boundary=R3_BOUNDARY_PIN)


def expected_boundary(head):
    expected={**opening["boundary"],"head":head,"dsh":old.R4_DSH_SHA256,
              "production":r3_boundary["production"]}
    assert expected=={k:(head if k=="head" else old.R4_DSH_SHA256 if k=="dsh" else r3_boundary[k])
                      for k in opening["boundary"]}
    return expected


def boundary(name,*,head=PARENT,staged=None):
    assert git("branch","--show-current")==BRANCH and git("rev-parse","HEAD")==head
    assert opening["refs"]==baseline["refs"]
    assert git("show-ref")==opening["refs"].replace(PARENT+" refs/heads/"+BRANCH,head+" refs/heads/"+BRANCH)
    assert git("diff","--cached","--name-only").splitlines()==(staged or [])
    changed=set(git("-c","core.autocrlf=false","diff","--name-only","--diff-filter=M",PARENT).splitlines())
    assert changed==FILES|set(ADAPTERS)
    if head==PARENT and staged is None:
        assert not git("diff","--name-only","--diff-filter=AD",PARENT)
    git("-c","core.whitespace=cr-at-eol","-c","core.autocrlf=false","diff","--check")
    for path in git("ls-files","--others","--exclude-standard").splitlines():
        assert ROOT/path in {HERE/p for p in NEW} or (ROOT/path).parent in {*ARCHIVES,OUT},path
    checks=locks()
    current=old.boundary()
    expected=expected_boundary(head)
    assert current==expected and OPERATING_POINT.cosine_floor==.55
    report=dict(**current,**checks,branch=BRANCH,changes=sorted(changed),scan=scan(changed),legacy=len(opening["legacy"]))
    if name:write(name,report)
    assert not report["scan"]["hits"],report["scan"]
    return report


def clean():
    counts=old.hygiene()
    counts[".f7-*"]=sum(1 for p in ROOT.rglob(".f7-*"))
    for name in ("ollama","llama-server"):
        counts[name]=int(subprocess.check_output(["powershell.exe","-NoProfile","-Command",
            "(Get-Process -Name '"+name+"*' -ErrorAction SilentlyContinue | Measure-Object).Count"]))
    assert not any(counts.values()),counts
    port=w5.probe()
    assert port==10061,port
    return dict(counts=counts,blocking_connect_ex=port)


def run(cmd,root,env,log):
    print("running",log,flush=True)
    with (OUT/(log+".stdout.log")).open("xb") as out, (OUT/(log+".stderr.log")).open("xb") as err:
        p=subprocess.run(cmd,cwd=root,env=env,stdout=out,stderr=err,timeout=3600)
    if p.returncode:
        for stream in ("stdout","stderr"):
            print((OUT/(log+"."+stream+".log")).read_text("utf8",errors="replace")[-1200:],flush=True)
        p.check_returncode()
    stream="stderr" if "unittest" in cmd else "stdout"
    return (OUT/(log+"."+stream+".log")).read_text("utf8",errors="replace")


def unit(name,root,env,log):
    if name.endswith(".py"):
        cmd=PY+["-m","unittest","discover","-s",REL.as_posix(),"-p",name,"-v"]
        output=run(cmd,root,env,log)
        n=int(re.search(r"^Ran (\d+) tests?",output,re.M)[1])
        assert n>0 and re.search("^OK$",output,re.M) and len(re.findall(r" \.\.\. ok$",output,re.M))==n,output[-800:]
        required={"test_f7_turn_sequence.py":22,"test_f7_exact_text.py":6}
        if name in required:assert n==required[name],(name,n)
        return dict(discovered=n,passed=n)
    output=run(["node","--test","--test-timeout=180000","--test-reporter=tap",REL/name],root,env,log)
    data={k:int(v) for k,v in re.findall(r"^# (tests|pass|fail|cancelled|skipped|todo) (\d+)",output,re.M)}
    assert data["tests"]==data["pass"]>0 and sum(data.values())==2*data["tests"]
    row=dict(discovered=data["tests"],passed=data["pass"])
    if "startup_generation" in name:
        row.update(json.loads(re.search(r"^# matrix (.+)$",output,re.M)[1]))
        assert row["zero"]==json.loads(re.search(r"^# errors (.+)$",output,re.M)[1])
        assert row["passed"]==5 and row["races"]==1680 and row["eachStep"]==420
        assert len(row["zero"])==8 and not any(row["zero"].values()) and row["repeat"]>=20
    if "native_host" in name:
        host=row["host"]=json.loads(re.search(r"^# host (.+)$",output,re.M)[1])
        assert host["packaged"]==bool(env.get("F7_PACKAGE")) and host["real"]==(env.get("F7_REAL")=="1")
        if host["real"]:
            assert host["closed"]==sum(c["method"]=="health" and c["ready"] for c in host["calls"])==2
        assert host["closed"]>0 and any(c["method"]=="health" and c["ready"] for c in host["calls"])
    return row


def env(root,tmp):
    return {**old.environment(root,tmp),**localenv(tmp)}


def production(root):
    return {name:old.w4.tree_hash(root/name) for name in ("persona_memory","dsh/src")}


def checkout(tmp,log):
    for name in git("ls-files","-z").split("\0"):
        if not name or name.startswith("dsh/dist/"):continue
        dst=tmp/name
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/name,dst)
    e=env(tmp,tmp)
    run(["node","src/host/build.mjs"],tmp/"dsh",e,log)
    assert pinned(tmp)==pinned(ROOT)
    verify_dist(tmp/"dsh/dist",log)
    return e


def verify_dist(folder,log):
    def mapping(path):
        return {p.relative_to(path).as_posix():sha(p) for p in w5.regular(path)}
    built=mapping(folder)
    prior=mapping(ROOT/"dsh/dist")
    write(log+"_dist.json",dict(isolated=built,workspace=prior))
    assert len(built)==27 and built==prior, "dist mismatch"
    return built


def preflight():
    assert not list(OUT.iterdir())
    audit=boundary("preflight_boundary.json")
    results=dict(cpu=old.EVIDENCE,production=audit["production"],cloud_requests=0)
    with tempfile.TemporaryDirectory() as folder:
        tmp=Path(folder)
        root=tmp/"checkout"
        e=checkout(root,"preflight_build")
        wd=root/"dsh"
        isolation=sorted((wd/"tests/isolation").glob("*.test.mjs"))
        host=sorted((wd/"tests/host").glob("*.test.mjs"))
        def suite(label,files,total,ms,extra=None):
            cmd=["node","--test","--test-concurrency=4",f"--test-timeout={ms}","--test-reporter=tap",*files]
            output=run(cmd,wd,{**e,**(extra or {})},label)
            counts={k:int(v) for k,v in re.findall(r"^# (tests|pass|fail|skipped|cancelled|todo) (\d+)",output,re.M)}
            assert counts==dict(tests=total,**{"pass":total},fail=0,skipped=0,cancelled=0,todo=0),counts
            results[label]=dict(counts,timeout_ms=ms)
            write("preflight.json",results)
        capture=tmp/"captures.jsonl"
        suite("official",[wd/"tests/isolation/official.test.mjs"],1,180000,{"T08_CAPTURE_FILE":str(capture)})
        rows=[json.loads(line) for line in capture.read_text("utf8").splitlines()]
        assert len(rows)==24
        groups=results["captures"]={}
        for mode,phase,n,logs in (("off","initial",11,0),("off","restart",1,0),("on","initial",11,7),("on","restart",1,1)):
            batch=[r for r in rows if (r["mode"],r["phase"])==(mode,phase)]
            actual=sum("dsh_session_log" in json.loads(r["serialized_body"]) for r in batch)
            groups[mode+"/"+phase]=dict(requests=len(batch),logs=actual)
            assert (len(batch),actual)==(n,logs)
        write("official_bodies.json",rows)
        suite("dsh_isolation",isolation,15,180000)
        suite("DSH",host+isolation,236,90000)
        assert pinned(root)==pinned(ROOT)
    results["passed"]=True
    write("preflight.json",results)
    print(results,flush=True)


def quick():
    assert not (OUT/"f7_summary.json").exists() and not (OUT/"development.json").exists()
    assert read(OUT/"preflight.json")["passed"]
    result={"production":boundary("quick_boundary.json")["production"],"cpu":old.EVIDENCE}
    with tempfile.TemporaryDirectory() as folder:
        tmp=Path(folder)
        e=env(ROOT,tmp)
        shutil.copytree(ROOT/"dsh/src",tmp/"src")
        run(["node","src/host/build.mjs"],tmp,e,"dev_isolated_build")
        result["dist"]=verify_dist(tmp/"dist","quick")
        for name in ("test_f7_turn_sequence.py","test_f7_exact_text.py","test_f7_startup_generation.mjs"):
            result[name]=unit(name,ROOT,e,"dev_"+name)
        history=read(R2/"f4a_history.json")["history"]
        assert history["totals"]["new"]==15
        targeted=result["targeted"]={}
        for suite,count in (("RC060",6),("V20",1),("integration",1)):
            failures=history["suites"][suite]["new"]
            methods=sorted(set(failures))
            assert len(methods)==count
            cmd=PY+["-m","unittest","discover","-s","tests/"+suite,"-p","test_*.py","-v"]
            for method in methods:cmd.extend(["-k",method])
            log=run(cmd,ROOT,e,"dev_"+suite)
            passed=sorted(re.findall(r"^\w+ \(([\w.]+)\) \.\.\. ok$",log,re.M))
            assert passed==methods and re.search("^OK$",log,re.M) and f"Ran {count} test" in log,log[-1200:]
            targeted[suite]=dict(previous_failures=len(failures),passed=passed)
        assert sum(v["previous_failures"] for v in targeted.values())==15
    assert boundary("after_quick.json")==read(OUT/"quick_boundary.json")==read(OUT/"preflight_boundary.json")
    write("development.json",result)
    print(result,flush=True)


def native(report):
    log=report["server"]={}
    try:
        with tempfile.TemporaryDirectory() as d:
            tmp=Path(d)
            e={**w5.env(tmp),"F7_REAL":"1"}
            with patch.object(w5,"HERE",tmp),patch.object(w5,"OUT",OUT),w5.server(log):
                report["native_host"]=unit("test_f7_native_host.mjs",ROOT,e,"native_host")
                report["native_tests"]=unit("test_f7_native_recall.py",ROOT,e,"native_80_plus_4")
    finally:
        write("cold.json",log)
        if (OUT/"native_scores.json").is_file():
            scores=report["native"]=read(OUT/"native_scores.json")
            for k,group in scores["groups"].items():
                rows=[r for r in read(OUT/"f7_native_cases.json") if r["id"][0]==k]
                ok=group["recalled"]>=.9*group["positives"] and not any(any(r["issues"].values()) for r in rows)
                if k=="C":rows+=read(OUT/"supplemental_results.json")
                ok=ok and all(r["ok"] is True for r in rows if not r["positive"])
                if k=="A":ok=ok and group["passed"]==16 and group["recalled"]==8
                if k=="B":ok=ok and group["passed"]>=31 and group["recalled"]>=15 and scores["eligible"]==scores["covered"]==18
                if k=="C":
                    extra=scores["negative"]["supplemental_negative"]
                    ok=ok and group["passed"]==32 and extra["passed"]==extra["total"]==4
                    ok=ok and len(scores["errors"])==10 and not any(scores["errors"].values())
                report["gates"]["G"+str(3+"ABC".index(k))]="PASS" if ok else "HOLD"
    assert cold_ok(read(OUT/"cold.json"))


F4_FILES=("f4a_summary.json","f4a_cases.json")


def prepare_f4(root,stage):
    # Move only the two disposable copies so no pre-existing output can pass.
    for name in F4_FILES:
        path=root/REL/"reports"/name
        assert root!=ROOT and path.resolve().is_relative_to(root)
        path.rename(root/(stage+"_input_"+name))
        assert not path.exists()


def capture_f4(root,stage,report):
    for name in F4_FILES:
        path=root/REL/"reports"/name
        if path.is_file():
            shutil.copyfile(path,OUT/(stage+"_"+name))
    if sys.exc_info()[0] is not None:
        # Preserve partial artifacts, but never mask a failed child with a missing report.
        return
    summary=read(OUT/(stage+"_f4a_summary.json"))
    assert len(read(OUT/(stage+"_f4a_cases.json")))==630
    assert production(root)==report["production"]
    report[stage]=dict(production=production(root),summary=summary)
    assert summary["passed"] and summary["main"]["n"]==600 and summary["main"]["ok"]>=599
    assert summary["standard"]["ok"]==summary["standard"]["n"]==30
    assert set(summary["failed_ids"])<={"G2-011"} and not any(summary[k] for k in
        ("permission","fabrication","early_bytes","wrong_exact","false_refusals"))


# The historical runner imports its own immutable code from the disposable tree.
# Redirect its report writer and replace direct unittest launches with discovery.
RUNNER=r"""
import sys,subprocess,re,shutil
from pathlib import Path
sys.path.insert(0,str(Path("tests/v206_w5b_fix").resolve()))
import run_f4a_regression as f
f.OUT=f.ROOT/"fresh"
original=f.run
def launch(args,wd,env):
    if args[:len(f.PY)]!=f.PY or not Path(args[-1]).name.startswith("test_f"):
        return original(args,wd,env)
    name=Path(args[-1]).name
    cmd=f.PY+["-m","unittest","discover","-s","tests/v206_w5b_fix","-p",name,"-v"]
    prefix=f.OUT/("special_"+name)
    err=Path(str(prefix)+".stderr.log")
    with Path(str(prefix)+".stdout.log").open("xb") as stdout, err.open("xb") as stderr:
        subprocess.run(cmd,cwd=wd,env=env,stdout=stdout,stderr=stderr,timeout=1800,check=True)
    text=err.read_text("utf8")
    n=int(re.search(r"^Ran (\d+) tests?",text,re.M)[1])
    assert len(re.findall(r" \.\.\. ok$",text,re.M))==n>0 and re.search("^OK$",text,re.M)
    if name.startswith("test_f4"):
        for file in ("f4a_summary.json","f4a_cases.json"):
            assert not (f.OUT/file).exists()
            shutil.copyfile(f.HERE/"reports"/file,f.OUT/file)
    return text
f.run=launch
f.main()
"""


def regression(root,e,report):
    tests=report["legacy"]={}
    files=sorted(p for p in HERE.glob("test_f[1-6]*") if p.suffix in (".py",".mjs"))
    assert len(files)==10
    for p in files:
        is_f4=p.name.startswith("test_f4")
        if is_f4:prepare_f4(root,"first")
        try:
            tests[p.name]=unit(p.name,root,e,p.name)
        finally:
            write("legacy.json",tests)
            if is_f4:capture_f4(root,"first",report)
    assert sum(v["passed"] for v in tests.values())==102
    fresh=root/"fresh"
    fresh.mkdir()
    child={**e,"GIT_DIR":str(ROOT/".git"),"GIT_WORK_TREE":str(root),"GIT_OPTIONAL_LOCKS":"0"}
    for section in ("history","behavior","special","combine"):
        p=fresh/("f4a_"+("regression" if section=="combine" else section)+".json")
        assert not p.exists() and not (OUT/p.name).exists()
        if section=="special":prepare_f4(root,"special")
        try:
            run(PY+["-c",RUNNER,"--section",section],root,child,section)
        finally:
            if p.exists():shutil.copyfile(p,OUT/p.name)
            if section=="special":
                for log in fresh.glob("special_*.log"):shutil.copyfile(log,OUT/log.name)
                capture_f4(root,"special",report)
        data=read(OUT/p.name)
        assert data["opening"]==expected_boundary(PARENT)
        assert data["opening"]["production"]==report["production"]==production(root)
        assert pinned(root)==pinned(ROOT)
        assert data["passed"] and data["unchanged"]
        if section=="behavior":
            assert data["privacy"]["passed"]==60 and data["wave3_P"]["checkpoints"]==48
            assert data["wave4"]["total"]==112 and data["wave3_R"]["total"]==60
            assert data["wave3_R"]["passed"]>=50 and not data["wave3_R"]["wrong"]
            assert data["wave3_P"]["passed"]==16 and data["wave3_S"]["passed"]==64
        if section=="special":
            assert data["wave5a"]["early_bytes"]==0 and len(data["wave5a"]["cases"])==34
            assert data["generalization"]==report["special"]["summary"]
        report[section+"_sha256"]=sha(p)


def replay_all(root,e,recall,cases):
    expired=threading.Event()
    with subprocess.Popen(["node","tests/v206_bench/host.mjs"],cwd=root,env=e,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding="utf8",bufsize=1) as node:
        def stop():
            expired.set()
            node.kill()
        timer=threading.Timer(1800,stop)
        timer.start()
        try:
            for case in recall.cases():
                cases[case["id"]]=recall.replay(node,root,case,"A0",{})
                w5.save("w5_cases.json",cases)
                if len(cases)%5==0:print("replayed",len(cases),flush=True)
            node.stdin.close()
            assert node.wait(30)==0
        finally:
            timer.cancel()
            timer.join()
            if node.poll() is None:
                node.kill()
                node.wait(30)
            if expired.is_set():raise TimeoutError("W5A replay exceeded 1800s")


def guard_worker():
    # Do not spawn descendants before the supervisor owns the entire job.
    assert sys.stdin.readline().strip()=="start"
    import guards
    root=Path(sys.argv[2])
    here=root/"tests/v206_w5a"
    assert pinned(root)==pinned(ROOT)
    with patch.object(w5,"HERE",here),patch.object(guards,"HERE",here), \
         patch.object(w5,"OUT",OUT),patch.object(guards,"OUT",OUT):
        guards.guardrails(root,w5.env(root))


def supervised_guards(root,e):
    import ctypes as ct
    from time import monotonic
    k=ct.WinDLL("kernel32",use_last_error=True)
    k.CreateJobObjectW.restype=ct.c_void_p
    job=ct.c_void_p(k.CreateJobObjectW(None,None))
    if not job:raise ct.WinError(ct.get_last_error())
    started=monotonic()
    state=dict(timeout_seconds=1800,timed_out=False,assigned=False)
    child=None
    try:
        with (OUT/"guards.stdout.log").open("xb") as out,(OUT/"guards.stderr.log").open("xb") as err:
            child=subprocess.Popen(PY+[__file__,"guard_worker",str(root)],cwd=ROOT,env=e,
                                   stdin=subprocess.PIPE,stdout=out,stderr=err)
            state["pid"]=child.pid
            if not k.AssignProcessToJobObject(job,ct.c_void_p(int(child._handle))):
                raise ct.WinError(ct.get_last_error())
            state["assigned"]=True
            child.stdin.write(b"start\n")
            child.stdin.close()
            try:
                state["exit"]=child.wait(timeout=state["timeout_seconds"])
            except subprocess.TimeoutExpired:
                state["timed_out"]=True
                raise
            assert state["exit"]==0,state
            result=read(OUT/"arm_guardrails.json")
            assert result["finished"] and not result["errors"] and len(result["rows"])==124
    finally:
        state["terminated_job"]=bool(k.TerminateJobObject(job,1))
        k.CloseHandle(job)
        if child is not None:
            if not state["assigned"] and child.poll() is None:child.kill()
            state["exit"]=child.wait(30)
        state["elapsed_seconds"]=monotonic()-started
        write("guard_supervision.json",state)
        assert state["terminated_job"]


def w5_check(root,report):
    import experiment,recall,guards,audit5
    log=report["w5_cold"]={}
    study=dict(production=w5.snapshot(),arms={"A0":{}},finished=False,
               predeclared={n:sha(old.W5/n) for n in ("negatives.py","arms.py")})
    result=report["quality"]={}
    here=root/"tests/v206_w5a"
    assert w5.ADDR==("127.0.0.1",11434) and production(root)==report["production"]
    cases={}
    with patch.object(w5,"HERE",here),patch.object(guards,"HERE",here), \
         patch.object(w5,"OUT",OUT),patch.object(guards,"OUT",OUT),patch.object(audit5,"OUT",OUT), \
         patch.object(experiment,"OUT",OUT),patch.object(recall,"OUT",OUT):
        try:
            with w5.server(log):
                study.update(digest=log["digest"])
                experiment.negatives(root,study)
                neg=study["arms"]["A0"]["negative"]
                assert neg["false_positives"]<=9 and neg["scored"]==32
                assert all(len(row["cosines"])==512 for row in neg["rows"])
                e=w5.env(root)
                supervised_guards(root,e)
                replay_all(root,e,recall,cases)
        finally:
            write("w5_cold.json",log)
        assert cold_ok(read(OUT/"w5_cold.json")) and len(cases)==60
        totals=report["w5_recall"]=recall.totals(cases)
        study.update(finished=True)
        w5.save("recall_ablation.json",study)
        actual=dict(A=cases,totals=totals,floor=OPERATING_POINT.cosine_floor,finished=True,guard_status=0)
        assert audit5.quality(result,actual),result
        assert all(r["passed"]>=52 and r["paraphrase"]>=2 and r["other"]==50
                   and not r["wrong"] and not r["foreign"] for r in totals.values())
        assert production(root)==report["production"]
        write("w5_quality.json",result)


def package(root,e,report):
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        cmd="from dsh.package_plugin import runtime_files,pack;import sys,hashlib,json;"+\
            "files=runtime_files()[1];print(json.dumps([str(pack(__import__('pathlib').Path(sys.argv[1]))),"+\
            "{'package/'+k:hashlib.sha256(v).hexdigest() for k,v in files.items()}]))"
        path,want=json.loads(run(PY+["-c",cmd,d],root,e,"package"))
        with tarfile.open(path) as tar:
            assert len(tar.getmembers())==len(want)==198 and all(m.isfile() for m in tar)
            assert not any("tests" in Path(k).parts for k in want)
            assert sorted(tar.getnames())==sorted(want)
            assert all(w5.relative(k).parts[0]=="package" for k in want)
            assert {m.name:hashlib.sha256(tar.extractfile(m).read()).hexdigest() for m in tar}==want
            tar.extractall(tmp,filter="data")
        unpacked={p.relative_to(tmp).as_posix():sha(p) for p in w5.regular(tmp/"package")}
        assert unpacked==want
        write("package_members.json",unpacked)
        report["package"]=dict(verified=len(want),sha256=sha(Path(path)),mode="offline")
        assert "F7_REAL" not in e
        report["package"]["host"]=unit("test_f7_native_host.mjs",ROOT,
                                       {**e,"F7_PACKAGE":str(tmp/"package")},"unpacked_host")


def seal():
    summary=OUT/"f7_summary.json"
    assert not summary.exists() and not (OUT/"f7_native_cases.json").exists(),"first attempt already exists"
    gates={"G"+str(i):"NOT_RUN" for i in range(10)}
    report=dict(verdict="HOLD",parent=PARENT,branch=BRANCH,gates=gates,cpu=old.EVIDENCE,
                cloud_requests=0,cloud_cost_cny=0,commit=None)
    def start(gate):
        report["active"]=gate
        print(gate,flush=True)
        write(summary.name,report)
    try:
        start("G0")
        report["production"]=boundary("boundary.json")["production"]
        assert read(OUT/"development.json")["production"]==report["production"]
        assert read(OUT/"after_quick.json")==read(OUT/"boundary.json") and read(OUT/"preflight.json")["passed"]
        assert read(OUT/"quick_boundary.json")==read(OUT/"boundary.json")
        report["opening_clean"]=clean()
        gates["G0"]="PASS"
        with tempfile.TemporaryDirectory() as scratch:
            e=env(ROOT,Path(scratch))
            for gate,name in (("G1","turn_sequence.py"),("G2","startup_generation.mjs")):
                start(gate)
                report[gate]=unit("test_f7_"+name,ROOT,e,gate)
                gates[gate]="PASS"
            start("G3-G5")
            report["exact_controls"]=unit("test_f7_exact_text.py",ROOT,e,"exact")
            native(report)
            assert all(gates[k]=="PASS" for k in ("G3","G4","G5"))
        with tempfile.TemporaryDirectory() as scratch:
            root=Path(scratch)
            start("G6")
            e=checkout(root,"G6_build")
            regression(root,e,report)
            gates["G6"]="PASS"
            start("G7")
            assert pinned(root)==pinned(ROOT)
            w5_check(root,report)
            assert pinned(root)==pinned(ROOT)
            gates["G7"]="PASS"
        start("G8")
        with tempfile.TemporaryDirectory() as scratch:
            root=Path(scratch)
            package(root,checkout(root,"G8_build"),report)
            assert pinned(root)==pinned(ROOT)
        gates["G8"]="PASS"
        start("G9")
    except BaseException:
        gate=report["active"]
        if gate in gates:gates[gate]="HOLD"
        elif gate=="G3-G5" and "HOLD" not in gates.values():
            gates[next((k for k in ("G3","G4","G5") if gates[k]!="PASS"),"G5")]="HOLD"
        report["failure"]=traceback.format_exc()
        raise
    finally:
        errors=report["closing_errors"]={}
        for label,check in (("closing_clean",clean),("refs_unchanged",lambda:git("show-ref")==baseline["refs"]),
                            ("closing_production",lambda:boundary("closing_boundary.json")["production"])):
            try:
                report[label]=check()
                if label=="refs_unchanged":assert report[label]
                if label=="closing_production" and "production" in report:assert report[label]==report["production"]
            except BaseException:
                errors[label]=traceback.format_exc()
        if errors or "failure" in report:
            report["verdict"]="HOLD"
            if report["active"]=="G9":gates["G9"]="HOLD"
        elif all(gates["G"+str(i)]=="PASS" for i in range(9)):
            gates["G9"]="PRE_COMMIT_CHECKS_PASS"
            report["verdict"]="READY_FOR_LOCAL_COMMIT"
        write(summary.name,report)
    assert report["verdict"]=="READY_FOR_LOCAL_COMMIT",report["closing_errors"]


MESSAGE="v2.0.6 Wave 5B F7: turn-sequence, startup generation, subtractive recall, and DSH 0.3.0-rc.2 test compatibility"


def commit():
    summary=read(OUT/"f7_summary.json")
    assert summary["verdict"]=="READY_FOR_LOCAL_COMMIT" and not summary["closing_errors"]
    assert all(summary["gates"]["G"+str(i)]=="PASS" for i in range(9))
    assert summary["gates"]["G9"]=="PRE_COMMIT_CHECKS_PASS"
    audit=boundary(None)
    assert audit==read(OUT/"closing_boundary.json")==read(OUT/"boundary.json")
    assert audit["production"]==summary["production"]==summary["closing_production"]
    assert clean()==summary["closing_clean"]
    manifest=OUT/"f7_r4_manifest.json"
    reports={p.name:sha(p) for p in sorted(w5.regular(OUT)) if p!=manifest}
    assert all(p.parent==OUT and p.suffix in {".log",".json"} for p in w5.regular(OUT))
    archives=archive_map()
    data=dict(production=summary["production"],files=reports,archives=archives,test_adapters=ADAPTERS,
              archive_sha256=ARCHIVE_PIN,report_count_including_manifest=len(reports)+1,
              production_files=audit["files"],scripts={k:sha(HERE/k) for k in sorted(NEW)})
    if not manifest.exists():w5.exclusive(manifest,data)
    assert read(manifest)==data
    paths={ROOT/k for k in FILES|set(ADAPTERS)}|{HERE/k for k in NEW}
    for folder in ARCHIVES:
        paths.update(folder/k for k in archives[folder.name])
    paths.update({manifest,*(OUT/n for n in reports)})
    names=sorted(p.relative_to(ROOT).as_posix() for p in paths)
    assert len(names)==175+len(reports)+1
    assert len(names)==175+len(list(w5.regular(OUT)))
    assert expected_boundary(PARENT)=={k:audit[k] for k in opening["boundary"]}
    def raw(*args):return git("-c","core.autocrlf=false","-c","core.safecrlf=false",*args)
    expected=dict(zip(names,raw("hash-object","--no-filters","--",*names).splitlines(),strict=True))
    raw("add","-f","--",*names)
    assert raw("diff","--cached","--name-only").splitlines()==names
    index={row.split("\t")[1]:row.split()[1] for row in raw("ls-files","--stage","--",*names).splitlines()}
    assert index==expected
    assert not raw("diff","--name-only") and not raw("ls-files","--others","--exclude-standard")
    assert git("show-ref")==baseline["refs"] and git("rev-parse","HEAD")==PARENT
    assert boundary(None,staged=names)==audit and clean()==summary["closing_clean"]
    assert raw("write-tree") and read(manifest)==data
    assert all(sha(OUT/k)==v for k,v in reports.items())
    assert all(sha(HERE/k)==v for k,v in data["scripts"].items())
    raw("commit","-m",MESSAGE)
    head=git("rev-parse","HEAD")
    assert git("rev-list","--parents","-n1",head).split()==[head,PARENT]
    assert git("branch","--show-current")==BRANCH
    assert git("show-ref")==baseline["refs"].replace(PARENT+" refs/heads/"+BRANCH,head+" refs/heads/"+BRANCH)
    assert not git("status","--porcelain=v1","--untracked-files=all")
    assert raw("diff","--name-only",PARENT,head).splitlines()==names
    blobs={row.split("\t")[1]:row.split()[2] for row in raw("ls-tree","-r",head,"--",*names).splitlines()}
    assert dict(zip(names,raw("hash-object","--no-filters","--",*names).splitlines(),strict=True))==expected
    assert blobs==expected and locks()["files"]==audit["files"]
    assert git("rev-list","--count",PARENT+"..HEAD")=="1"
    assert boundary(None,head=head)=={**audit,"head":head}
    assert not git("status","--porcelain=v1","--untracked-files=all")
    print(json.dumps(dict(verdict="PASS_SEALED",head=head,parent=PARENT,files=len(names),
                          clean=clean(),cpu=old.EVIDENCE,hashes=locks())),flush=True)


if __name__=="__main__":
    {"preflight":preflight,"quick":quick,"seal":seal,"commit":commit,"guard_worker":guard_worker}[sys.argv[1]]()
