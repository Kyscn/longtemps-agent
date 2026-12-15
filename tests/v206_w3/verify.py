"""Offline, bounded Wave 3 acceptance. Frozen writers run only inside disposable checkouts."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
REPORTS=HERE/"reports"
BASE="0601c88b127f9e17caa32cfbfa5d9f0feaa4791b"
BRANCH="feat/v2.0.6-stoploss-rebuild"
sys.path[:0]=[str(ROOT/"tests/v206_w1"),str(ROOT)]
from resource_limit import CPU_LIMIT,EVIDENCE,THREADS,isolated
from persona_memory.store.ledger_index import _SCHEMA,PRIVACY_POLICY_VERSION
from persona_memory.store.api import Store

# Import the independent race and probe functions only. Never call W2.main or W2.privacy.
spec=importlib.util.spec_from_file_location("wave2",ROOT/"tests/v206_w2/verify.py")
w2=importlib.util.module_from_spec(spec)
spec.loader.exec_module(w2)
sha,digest,git,run=w2.sha,w2.digest,w2.git,w2.run


def read(path):
    return json.loads(path.read_text("utf8"))


def write(name,value):
    REPORTS.mkdir(exist_ok=True)
    (REPORTS/name).write_bytes((json.dumps(value,sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode())


def tree_hash(path):
    return sha(b"".join(f.relative_to(path).as_posix().encode()+b"\0"+hashlib.sha256(f.read_bytes()).digest()
                        for f in sorted(path.rglob("*")) if f.is_file()))


def boundary():
    expected=read(HERE/"frozen.json")
    assert len(expected)==12 and git("branch","--show-current")==BRANCH
    assert git("rev-parse","HEAD")==BASE or git("rev-parse","HEAD^")==BASE
    protected=[*expected,"dsh/tests","persona_memory/ledger/inventory*.py",":(glob)persona_memory/**/extractor.py"]
    assert not git("status","--porcelain","-uall","--",*protected)
    assert not git("diff","--name-only",BASE,"--",*protected)
    trees={p:tree_hash(ROOT/p) for p in expected}
    assert trees==expected
    old=git("show",BASE+":persona_memory/store/ledger_index.py")
    assert _SCHEMA==next(ast.literal_eval(n.value) for n in ast.parse(old).body if isinstance(n,ast.Assign)
                         and getattr(n.targets[0],"id",None)=="_SCHEMA")
    db=Store(":memory:")
    try:
        main=db._db.execute("pragma user_version").fetchone()[0]
        with db.ledger_index.connection() as conn:
            side=int(conn.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0])
            previous=read(ROOT/"tests/v206_w2/reports/summary.json")["boundary"]["ddl_sha256"]
            ddl={k:sha(conn.execute("SELECT sql FROM sqlite_master WHERE name=?",(k,)).fetchone()[0].encode())
                 for k in previous}
        assert len(ddl)==7 and ddl==previous and (main,side,PRIVACY_POLICY_VERSION)==(13,1,20501)
    finally:
        db.close()
    return dict(trees=trees,ddl=ddl,main=main,side=side,policy=PRIVACY_POLICY_VERSION)


def hygiene():
    counts={pattern:sum(1 for _ in ROOT.rglob(pattern)) for pattern in ("*.pyc","__pycache__",".cold-*")}
    assert not any(counts.values()),counts
    with socket.socket() as sock:
        sock.setblocking(True)
        error=sock.connect_ex(("127.0.0.1",11434))
    assert error==10061,error
    return dict(counts=counts,loopback=error)


def files():
    return [p for p in git("ls-files","-z","--cached","--others","--exclude-standard").split("\0")
            if p and not p.startswith(("tests/v206_w3/.cold-","tests/v206_w3/reports/","dsh/dist/"))]


def fingerprint():
    return digest({p:sha((ROOT/p).read_bytes()) for p in files()})


@contextmanager
def cold():
    names=files()
    with TemporaryDirectory(prefix=".cold-",dir=HERE) as tmp:
        root=Path(tmp)/"src"
        git("init","--initial-branch",BRANCH,str(root))
        objects=(ROOT/git("rev-parse","--git-path","objects")).resolve()
        assert objects.is_relative_to(ROOT)
        (root/".git/objects/info/alternates").write_bytes((objects.as_posix()+"\n").encode())
        git("update-ref","HEAD",BASE,cwd=root)
        git("config","core.autocrlf",git("config","--get","core.autocrlf"),cwd=root)
        git("read-tree","HEAD",cwd=root)
        for p in names:
            target=root/p
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/p,target)
        env=isolated(root)
        run(["node","src/host/build.mjs"],root/"dsh",env)
        yield root,env


def host(root,env,kind):
    bench=root/"tests/v206_bench/reports"
    cases=[c for c in read(bench/"dataset.json") if c["id"][0]==kind and (kind!="P" or c["group"]==3)]
    def one(job):
        c,path=job
        with TemporaryDirectory(dir=root) as tmp:
            log=run([sys.executable,"-B","tests/v206_w3/observe.py"],root,
                    {**env,"TEMP":tmp,"TMP":tmp,"TMPDIR":tmp},input=json.dumps([c,path]),timeout=10800)
        row=json.loads(log)
        if kind=="P" or not row["ok"] and kind!="R":
            print(c["id"],path,row["ok"],flush=True)
        return c["id"]+("/"+path if kind=="S" else ""),row
    jobs=[(c,path) for c in sorted(cases,key=lambda c:-len(c["rows"])) for path in
          (("on","off") if kind=="S" else ("main",))]
    with ThreadPoolExecutor(max(1,CPU_LIMIT//2)) as pool:
        rows=dict(pool.map(one,jobs))
    bad=[k for k,v in rows.items() if not v["native"] or not v["ok"]]
    print(kind,len(rows),"miss",bad,flush=True)
    checks=[item for r in rows.values() for item in r["checks"]]
    assert all(x["clean"] and x["state"] for x in checks),[k for k,v in rows.items()
        if not all(x["clean"] and x["state"] for x in v["checks"])]
    if kind=="S":
        assert len(rows)==64 and not bad
        assert all(x["gate"]=="QUIET" for x in checks)
        assert not any(x["detail"]["challenge_query"] or x["detail"]["challenge_exposed"] for x in rows.values())
    if kind=="R":
        baseline=read(bench/"v206_w0_baseline_report.json")["rows"]["v1"]
        for k,v in rows.items():
            v["v1"]=baseline[k]["ok"]
        assert len(rows)==60 and len(bad)<=10 and sum(v["v1"] for v in rows.values())==44
        assert not any(rows[k]["v1"] for k in bad)
        assert not any(x["detail"]["wrong"] for x in rows.values())
        assert all(v["checks"][0]["pure"] for v in rows.values())
        assert all(rows[k]["checks"][0]["status"]=="EXTERNAL_REFERENCE_ONLY" for k in ("R44","R49"))
        unmatched={k:v["checks"] for k,v in rows.items() for x in v["checks"]
                   if x["ids"] and not (x["literal"] and x["quote"] and x["backed"])}
        assert not unmatched,unmatched
        assert all(x["gate"]=="RECALL" for x in checks)
    if kind=="P":
        assert len(rows)==16 and not bad and len(checks)==48
        assert all(x["literal"] and x["quote"] and x["backed"] and x["pure"] for x in checks),checks
    return rows


def history(root,env):
    cmd=[sys.executable,"-B","tests/v206_w1/verify.py","--fast"]
    with subprocess.Popen(cmd,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          encoding="utf8",errors="replace") as child:
        for line in child.stdout:
            print(line[:220].strip(),flush=True)
        assert child.wait()==0
    out=root/"tests/v206_w1/reports"
    entry=read(out/"summary.json")["fast"]
    contract=read(out/"regression_contract.json")
    assert entry["ok"] and entry["status"]=="PASS" and entry["passed"]==entry["native"]==60
    assert entry["candidate"]==contract["candidate"] and entry["regressions"]==contract["results"]
    workers=[w for r in entry["cases"].values() for w in r.get("workers",[])]
    assert len(workers)==24 and all(w["cores"]<=CPU_LIMIT and w["priority"]==16384 for w in workers)
    suites=contract["results"]
    assert sum(v["actual"] for k,v in suites.items() if k not in ("DSH","v206_w1"))==1163
    assert all(r["ok"] and not r["new"] for r in suites.values())
    assert len(suites["v205_w1"]["replaced"])<=6
    for name,n in dict(DSH=236,v205_w2=45,v205_w3=37,v205_w4=44,v205_bench=8,v206_w1=23).items():
        assert suites[name]["passed"]==suites[name]["actual"]==n
    return dict(status=entry["status"],passed=entry["passed"],native=entry["native"],quality=entry["hashes"][0]),contract


def general(root,env):
    out=json.loads(run([sys.executable,"-B","tests/v206_w3/general.py"],root,env,timeout=360))
    assert len(out)==9 and all(out.values())
    return out


def concurrency(root,env):
    c=w2.races(root,env)
    print("C",len(c),flush=True)
    w=w2.specials(root,env,c)
    perf=w["W2-06"]["evidence"]
    assert perf["ms"]<=350 and perf["reencoded"]==0
    print("W2",len(w),perf["ms"],flush=True)
    semantic={}
    for k,v in w.items():
        obj=v["evidence"]
        if k=="W2-06":
            obj={key:obj[key] for key in ("unchanged","reencoded")}
        if k=="W2-19":
            obj={mode:dict(orders=[sorted(t,key=t.get) for t in obj[mode]["timeline_ms"]],
                    rpc_errors=obj[mode]["rpc_errors"],internal_degradations=obj[mode]["internal_degradations"],
                    outputs=[{field:m[field] for field in ("published","already_published","discarded","provider_error")}
                             for m in obj[mode]["metrics"]]) for mode in ("single","dual")}
        semantic[k]=dict(ok=v["ok"],evidence=obj)
    return dict(c=c,w=semantic),w


def main():
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fast",action="store_true")
    mode.add_argument("--full",action="store_true")
    mode.add_argument("--diagnose",choices=["G0","G9","S","R","P","history","concurrency"])
    args=parser.parse_args()
    assert sys.flags.dont_write_bytecode and sys.flags.utf8_mode
    print("CPU",CPU_LIMIT,EVIDENCE,flush=True)
    assert EVIDENCE==dict(mask="0xfff",priority=16384,cores=12) and CPU_LIMIT==12
    if args.diagnose:
        key=args.diagnose
        if key=="G0":
            print(boundary(),hygiene())
            return
        with cold() as (root,env):
            if key in ("R","S","P"):
                host(root,env,key)
            else:
                print(str(dict(G9=general,history=history,concurrency=concurrency)[key](root,env))[:1000])
        return
    audit=boundary()
    source=fingerprint()
    if args.full:
        summary=read(REPORTS/"summary.json")
        assert summary["fast"]["ok"] and summary["candidate"]==source and summary["boundary"]==audit
    else:
        summary=dict(base=BASE,candidate=source,cpu=EVIDENCE,threads=THREADS,boundary=audit)
    mode="full" if args.full else "fast"
    current=summary[mode]=dict(ok=False,rounds=[])
    write("summary.json",summary)
    for i in range(3 if args.full else 1):
        start=monotonic()
        with cold() as (root,env):
            result=dict(general=general(root,env))
            print("G9",sum(map(len,result["general"].values())),flush=True)
            for cat in "SR":
                result[cat]=host(root,env,cat)
            result["concurrency"],timing=concurrency(root,env)
            result["privacy"],contract=history(root,env)
            result["regressions"]=contract["results"]
            result["P"]=host(root,env,"P")
        assert fingerprint()==source and boundary()==audit
        quality=digest(result)
        print(mode,i+1,quality,flush=True)
        current["rounds"].append(dict(quality=quality,seconds=round(monotonic()-start,2),
            revocation=timing["W2-06"]["evidence"],overlap=timing["W2-19"]["evidence"]))
        if args.full:
            assert quality==summary["fast"]["rounds"][0]["quality"]
        else:
            write("quality.json",result)
            write("regression_contract.json",contract)
        write("summary.json",summary)
    summary["hygiene"]=hygiene()
    current["ok"]=True
    write("summary.json",summary)
    print(mode,"PASS",flush=True)


if __name__=="__main__":
    main()
