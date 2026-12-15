"""Offline cold-start gate. Never execute a report writer in the frozen checkout."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
REPORTS=HERE/"reports"
BASE="af0dc317ad8068aa61738a6f685d32fc586d0f9f"
BRANCH="feat/v2.0.6-stoploss-rebuild"
FROZEN=["persona_memory/store/migrations","tests/v205_bench",*[f"tests/v205_w{i}" for i in range(1,5)],
        "tests/v206_bench","tests/v206_bench/reports","tests/v206_w1","tests/v206_w1/reports"]
PROTECTED=["dsh","persona_memory/ledger/stage_manager.py","persona_memory/ledger/hybrid_recall.py",
           "persona_memory/ledger/fusion.py","persona_memory/ledger/span_recall.py",
           "persona_memory/ledger/evidence_unit.py","persona_memory/ledger/inventory*.py",
           ":(glob)persona_memory/**/evidence_pack.py",":(glob)persona_memory/**/extractor.py"]
sys.path[:0]=[str(ROOT/"tests/v206_w1"),str(ROOT)]
from resource_limit import CPU_LIMIT,EVIDENCE,THREADS,isolated
from persona_memory.store.ledger_index import PRIVACY_POLICY_VERSION,_SCHEMA
from persona_memory.store.api import Store


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(data):
    return sha(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode())


def git(*args,cwd=ROOT):
    return subprocess.check_output(["git",*args],cwd=cwd,stderr=subprocess.PIPE).decode().strip()


def boundary():
    assert git("branch","--show-current")==BRANCH
    trees={p:git("rev-parse",BASE+":"+p) for p in FROZEN}
    for p,v in trees.items():
        assert git("rev-parse","HEAD:"+p)==v,p
    assert not git("status","--porcelain","-uall","--",*FROZEN,*PROTECTED)
    assert not git("diff","--name-only",BASE,"--",*PROTECTED)
    script=git("show",BASE+":persona_memory/store/ledger_index.py")
    assert _SCHEMA==next(ast.literal_eval(n.value) for n in ast.parse(script).body if
        isinstance(n,ast.Assign) and getattr(n.targets[0],"id",None)=="_SCHEMA")
    db=Store(":memory:")
    try:
        main=db._db.execute("pragma user_version").fetchone()[0]
        with db.ledger_index.connection() as c:
            side=int(c.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0])
            tables=("idx_meta","indexed_spans","span_fts","span_entities","span_slots","span_sessions","span_vectors")
            ddl={k:sha(c.execute("SELECT sql FROM sqlite_master WHERE name=?",(k,)).fetchone()[0].encode()) for k in tables}
        assert (main,side,PRIVACY_POLICY_VERSION)==(13,1,20501)
    finally:
        db.close()
    return dict(trees=trees,ddl_sha256=ddl,main=main,side=side,policy=PRIVACY_POLICY_VERSION)


def files():
    return [p for p in git("ls-files","-z","--cached","--others","--exclude-standard").split("\0")
            if p and not p.startswith(("tests/v206_w2/.cold-","tests/v206_w2/reports/","dsh/dist/"))]


def fingerprint():
    return digest({p:sha((ROOT/p).read_bytes()) for p in files()})


def run(args,root,env,**kw):
    p=subprocess.run(args,cwd=root,env=env,capture_output=True,encoding="utf8",errors="replace",**kw)
    if p.returncode:
        raise RuntimeError((args,p.returncode,p.stdout[-1200:],p.stderr[-1500:]))
    return p.stdout


@contextmanager
def cold():
    names=files()
    with TemporaryDirectory(prefix=".cold-",dir=HERE) as tmp:
        root=Path(tmp)/"src"
        # Read real Git objects locally. The disposable index, HEAD and all
        # reports belong exclusively to this sandbox. No transport or remotes.
        git("init","--initial-branch",BRANCH,str(root))
        objects=(ROOT/git("rev-parse","--git-path","objects")).resolve()
        assert objects.is_relative_to(ROOT)
        (root/".git/objects/info/alternates").write_bytes((objects.as_posix()+"\n").encode())
        git("update-ref","HEAD",git("rev-parse","HEAD"),cwd=root)
        git("config","core.autocrlf",git("config","--get","core.autocrlf"),cwd=root)
        git("read-tree","HEAD",cwd=root)
        for p in names:
            target=root/p
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/p,target)
        assert not git("status","--porcelain","-uall","--",*FROZEN,cwd=root)
        env=isolated(root)
        run(["node","src/host/build.mjs"],root/"dsh",env)
        yield root,env


def write(name,value):
    REPORTS.mkdir(exist_ok=True)
    (REPORTS/name).write_bytes((json.dumps(value,sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode())


def races(root,env):
    # paths imports the frozen bench's own verify module.
    bench=root/"tests/v206_bench"
    sys.path.insert(0,str(bench))
    try:
        from paths import plans
        from scorer import judge
    finally:
        sys.path.pop(0)
    data=json.loads((bench/"reports/dataset.json").read_text("utf8"))
    cases=[c for c in data if c["id"].startswith("C")]
    def one(c):
        with TemporaryDirectory(dir=root) as tmp:
            dest=Path(tmp)/"result.gz"
            spec=dict(dest=str(dest),input=plans(c,"v2")["probe"])
            log=run([sys.executable,"-B",str(bench/"worker.py"),"batch"],root,
                    {**env,"TEMP":tmp,"TMP":tmp,"TMPDIR":tmp},input=json.dumps(spec)+"\n",timeout=300)
            assert not json.loads(log)["error"],log
            with gzip.open(dest,"rt",encoding="utf8") as stream:
                obs=json.load(stream)
            verdict=judge(c,obs,"v2","probe")
            assert verdict["ok"] and verdict["native"],(c["id"],verdict["detail"])
            d=verdict["detail"]
            assert d["status"]=="OK"
            probe=obs["probe"]
            assert not probe["recovery"]["passage_embed_calls"] or c["gold"]["operation"]=="add"
            if c["gold"]["operation"]=="hot":
                assert d["reencoded"]==0
            return c["id"],dict(status=verdict["status"],native=verdict["native"],
                 retrieval=d["status"],operation=c["gold"]["operation"],point=c["gold"].get("point"),
                 **{k:d[k] for k in ("available","unchanged","warm","reencoded","after_hash","restored",
                                      "published","post","proof","during") if k in d})
    with ThreadPoolExecutor(max(1,CPU_LIMIT//2)) as pool:
        rows=dict(pool.map(one,cases))
    assert set(rows)=={f"C{i:02}" for i in range(1,41)}
    return rows

def specials(root,env,rows):
    # Exclusive process. No concurrent timing probes or suite workers.
    cases=json.loads(run([sys.executable,"-B","tests/v206_w2/probes.py"],root,env,timeout=360))
    combinations=sorted((r["point"],r["operation"]) for r in rows.values() if r["operation"]!="hot")
    assert combinations==sorted((f"H{i}",op) for i in range(1,8) for op in ("read","add","revoke","other"))
    cases["W2-12"]=dict(ok=True,evidence=dict(matrix=combinations))
    assert len(cases)==20 and all(r["ok"] for r in cases.values())
    return cases


def scale_gate(root,env):
    # Its __main__ writes beside __file__. Isolate that output from the copy
    # which will subsequently be checked by the W1 verifier.
    with TemporaryDirectory(dir=root) as tmp:
        script=Path(tmp)/"scale.py"
        shutil.copyfile(root/"tests/v205_w4/scale.py",script)
        search=os.pathsep.join((env["PYTHONPATH"],str(root),str(root/"tests/v205_bench")))
        run([sys.executable,"-B",str(script)],Path(tmp),{**env,"PYTHONPATH":search},timeout=600)
        scale=json.loads((Path(tmp)/"reports/v205_w4_scale_report.json").read_text("utf8"))
    assert [x["n"] for x in scale]==[128,192,194,512,2048,10000]
    for group in scale:
        assert len(group["samples"])==7 and len(group["races"])==3
        for race in group["races"]:
            assert race["ms"]<=race["limit"],(group["n"],race)
        assert group["races"][-1]["withdraw"] and group["races"][-1]["slow"]
    return [dict(n=g["n"],ms=g["ms"],races=g["races"]) for g in scale]


def privacy(root,env):
    cmd=[sys.executable,"-B","tests/v206_w1/verify.py","--fast"]
    # Yield progress without copying any original dialog or model input.
    p=subprocess.Popen(cmd,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                       encoding="utf8",errors="replace")
    log=[]
    try:
        for line in p.stdout:
            log.append(line)
            if line.startswith(("P24 ","P33 ","P37 ","P40 ","fast ","integration ","DSH ","v205_w")):
                print(line.split("[")[0].strip(),flush=True)
        if p.wait():
            raise RuntimeError("Wave 1 gate failed: "+"".join(log)[-1800:])
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    reports=root/"tests/v206_w1/reports"
    entry=json.loads((reports/"summary.json").read_text("utf8"))["fast"]
    contract=json.loads((reports/"regression_contract.json").read_text("utf8"))
    expected={"P33","P34","P37","P38","P39","P40"}
    assert entry["ok"] and entry["status"]=="PASS_WITH_WAVE3_DEFERRAL"
    assert entry["passed"]==entry["native"]==54
    assert set(json.loads((reports/"failures.json").read_text("utf8")))==expected
    assert entry["rounds"][0]["privacy"]=={k:True for k in expected}
    cases=entry["cases"]
    workers=[w for r in cases.values() for w in r.get("workers",[])]
    assert len(workers)==24 and all(w["cores"]<=CPU_LIMIT and w["priority"]==16384 for w in workers)
    assert contract["candidate"]==entry["candidate"] and contract["results"]==entry["regressions"]
    suites=contract["results"]
    assert set(suites)==set(contract["contract"]["suites"])|{"v206_w1"}
    assert all(s["ok"] and not s["new"] for s in suites.values())
    for name,n in dict(DSH=236,v205_w2=45,v205_w3=37,v205_w4=44,v205_bench=8,v206_w1=23).items():
        assert suites[name]["passed"]==suites[name]["actual"]==n
    # The frozen v206_w1 discovery includes every test_safety and replacement case.
    physical={}
    for i in range(53,61):
        r=cases[f"P{i}"]
        assert r["ok"] and r["native"]
        for plane in ("detail","native_detail"):
            d=r[plane]
            assert not d["leaks"]
            if i in (53,54,59,60):
                assert d["pre_hits"]>0 and d["residual_bytes_hits"]==d["wal_hits"]==0
        physical[f"P{i}"]=dict(leaks=0,erased_bytes_hits=0 if i in (53,54,59,60) else None,
                                affected_turns=r.get("affected_turns"))
    return dict(status=entry["status"],passed=54,native=54,privacy=entry["rounds"][0]["privacy"],
                quality=entry["hashes"][0],physical=physical,workers=workers),contract


def trial():
    started=monotonic()
    with cold() as (root,env):
        c=races(root,env)
        print("C",len(c),flush=True)
        w=specials(root,env,c)
        perf=w["W2-06"]["evidence"]
        print("W2",len(w),"10K",perf["ms"],flush=True)
        scale=scale_gate(root,env)
        print("scale",scale[-1]["races"][-1]["ms"],flush=True)
        previous,contract=privacy(root,env)
        # Only measured time, lock/check counters and process inventories vary.
        # All semantic outcomes, hashes, counts and regressions stay in the digest.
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
        outcome=dict(c=c,w=semantic,w1={k:v for k,v in previous.items() if k!="workers"},
                     regression=contract["results"],scale=[(x["n"],len(x["races"])) for x in scale])
        row=dict(quality=digest(outcome),seconds=round(monotonic()-started,2),c=c,w=w,w1=previous)
        return row,dict(frozen=scale,independent=perf),w["W2-19"]["evidence"],contract


def main():
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fast",action="store_true")
    group.add_argument("--full",action="store_true")
    args=parser.parse_args()
    assert sys.flags.dont_write_bytecode and sys.flags.utf8_mode
    source=fingerprint()
    audit=boundary()
    print("candidate",source,"CPU",CPU_LIMIT,EVIDENCE,flush=True)
    names=["summary.json","scale_report.json","overlap_evidence.json","regression_contract.json"]
    if args.full:
        summary,scale,overlap,prior=[json.loads((REPORTS/n).read_text("utf8")) for n in names]
        assert summary["candidate"]==source and summary["fast"]["ok"] and summary["boundary"]==audit
        for data in (scale,overlap):
            data["full"]=[]
    else:
        summary=dict(candidate=source,base=BASE,boundary=audit,limit=CPU_LIMIT,cpu=EVIDENCE,threads=THREADS)
        scale,overlap={},{}
    mode="full" if args.full else "fast"
    group=summary[mode]=dict(ok=False,rounds=[])
    write("summary.json",summary)
    for i in range(3 if args.full else 1):
        row,timing,events,contract=trial()
        assert fingerprint()==source and boundary()==audit
        group["rounds"].append(row)
        scale.setdefault(mode,[]).append(timing)
        overlap.setdefault(mode,[]).append(events)
        for name,report in zip(names,(summary,scale,overlap,contract)):
            write(name,report)
        print(mode,i+1,row["quality"],flush=True)
    hashes=[r["quality"] for name in ("fast","full") for r in summary.get(name,{}).get("rounds",[])]
    assert len(set(hashes))==1,hashes
    group["ok"]=True
    write("summary.json",summary)
    print(mode,"PASS",flush=True)


if __name__=="__main__":
    main()
