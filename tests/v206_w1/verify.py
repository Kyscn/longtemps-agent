"""Two-stage offline gate for the current worktree, including new source files."""
import argparse,hashlib,json,subprocess,sys,tempfile,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from resource_limit import ROOT, CPU_LIMIT, EVIDENCE
from candidate import candidate
from regress import regress

HERE=ROOT/"tests/v206_w1"
REPORTS=HERE/"reports"
START="af79ac179bc6bc057b0453e2f371d27f7e421e73"
FROZEN=["persona_memory/store/migrations","tests/v205_bench",*[f"tests/v205_w{i}" for i in range(1,5)],
        "tests/v206_bench","tests/v206_bench/reports"]

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()

def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,stderr=subprocess.PIPE).decode().strip()

def candidate_hash():
    files=git("ls-files","-z","--cached","--others","--exclude-standard","--",
              "dsh/src","dsh/tests","persona_memory","tests/integration","tests/v206_w1").split("\0")
    return digest({name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                   for name in files if name and (ROOT/name).is_file()
                   and not name.startswith(("tests/v206_w1/.cold-","tests/v206_w1/reports/"))})


def check():
    assert git("branch","--show-current")=="feat/v2.0.6-stoploss-rebuild"
    trees={p:git("rev-parse",START+":"+p) for p in FROZEN}
    assert all(git("rev-parse","HEAD:"+p)==v for p,v in trees.items())
    assert not git("status","--porcelain","--untracked-files=all","--",*FROZEN)
    return trees

def write(name,obj):
    REPORTS.mkdir(exist_ok=True)
    (REPORTS/name).write_bytes((json.dumps(obj,sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode())

def run_case(root,env,c):
    start=time.monotonic()
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        switch=c["group"]==2
        cmd=(["node","tests/v206_w1/switch_host.mjs",tmp,sys.executable] if switch else
             [sys.executable,"-B","tests/v206_w1/runner.py"])
        p=subprocess.run(cmd,input=json.dumps(c),cwd=root,env={**env,"TEMP":tmp,"TMP":tmp,"TMPDIR":tmp},
                         capture_output=True,encoding="utf8",errors="replace",timeout=10800)
        if p.returncode:
            print(c["id"],"execution failed",p.returncode,p.stderr[-360:],flush=True)
            return dict(ok=False,native=False,status="ERROR")
        row=json.loads(p.stdout)
        if not row["ok"]:print(p.stderr[-680:],flush=True)
        if switch:
            assert all(w["cores"]<=CPU_LIMIT and w.get("priority",16384)==16384 for w in row["workers"])
            if row["protected"]:
                for f in Path(tmp).rglob("*"):
                    if f.is_file():
                        raw=f.read_bytes()
                        assert all(x["text"].encode(enc) not in raw for enc in ("utf8","utf-16-le") for x in c["rows"])
        print(c["id"],row["status"],round(time.monotonic()-start,1),row.get("checks",""),flush=True)
        return row

def round_cases(root,env,cases):
    results={}
    # Python+Node pairs. Switch tests launch two Python services and run alone.
    for mode in (1,2,3):
        group=[c for c in cases if (2 if c["group"]==2 else 3 if c["group"]==3 else 1)==mode]
        workers=1 if mode==2 else max(1,CPU_LIMIT//2)
        with ThreadPoolExecutor(workers) as pool:
            futures={pool.submit(run_case,root,env,c):c["id"] for c in sorted(group,key=lambda c:-len(c["rows"]))}
            for future in as_completed(futures):
                key=futures[future]
                try: results[key]=future.result()
                except Exception as error:
                    print(key,type(error).__name__,flush=True)
                    results[key]=dict(ok=False,native=False,status="ERROR")
    return results

def quality(results):
    # File layout (e.g. pre-deletion WAL frame counts) is not a quality score.
    # Preserve exact evidence in the reports, including positive residual counts.
    clean=json.loads(json.dumps(results))
    for row in clean.values():
        row.pop("workers",None)
        row.pop("residual_files",None)
        for plane in ("detail","native_detail"):
            d=row.get(plane,{})
            if "pre_hits" in d:
                d["pre_hits"]=d["pre_hits"]>0
            if d.get("table_hits") and "affected_turns" in row and d.get("residual_bytes_hits"):
                d["residual_bytes_hits"]=bool(d["residual_bytes_hits"])
    return digest(clean)


WAVE3_DEFERRED={"P33","P34","P37","P38","P39","P40"}

def privacy_intact(row):
    def intact(d):
        return (isinstance(d,dict)
                and all(type(d.get(k)) is int for k in ("locked","locked_after","recorded_after","normal_after"))
                and d["locked"]==1 and d["locked_after"]==0 and d["recorded_after"]==d["normal_after"]
                and d.get("leaks")==[] and d.get("checks")==[True,True,False]
                and all(type(v) is bool for v in d["checks"]))
    return (row.get("status")=="FAIL" and row.get("ok") is False and row.get("native") is False
            and row.get("source_recorded") is True
            and all(intact(row.get(plane)) for plane in ("detail","native_detail")))

def wave1_gate(results):
    # Never change either frozen score. Only the reviewed final-probe misses qualify.
    deferred={k:privacy_intact(results.get(k,{})) for k in sorted(WAVE3_DEFERRED)}
    complete=set(results)=={f"P{i:02}" for i in range(1,61)}
    green={k for k,r in results.items() if r.get("status")=="PASS"
           and r.get("ok") is True and r.get("native") is True}
    if complete and len(green)==60:
        return "PASS",{}
    if complete and green==set(results)-WAVE3_DEFERRED and all(deferred.values()):
        return "PASS_WITH_WAVE3_DEFERRAL",deferred
    return "FAIL",deferred


def main():
    a=argparse.ArgumentParser()
    modes=a.add_mutually_exclusive_group(required=True)
    modes.add_argument("--fast",action="store_true")
    modes.add_argument("--full",action="store_true")
    modes.add_argument("--history",action="store_true",help="diagnostics only, never seals a candidate")
    args=a.parse_args()
    source=candidate_hash()
    full=args.full
    if args.history:
        check()
        with candidate() as (root,env):
            runs=regress(root,env,True)
        write("regression_contract.json",dict(contract=json.loads((HERE/"regression_contract.json").read_text("utf8")),
            results=runs,diagnostic=True,candidate=source))
        return int(not all(r["ok"] for r in runs.values()))
    trees=check()
    data=ROOT/"tests/v206_bench/reports/dataset.json"
    cases=[c for c in json.loads(data.read_text("utf8")) if c["id"].startswith("P")]
    assert len(cases)==60
    write("dataset_reference.json",dict(trees=trees,source=str(data.relative_to(ROOT)),base=START,
        sha256=hashlib.sha256(data.read_bytes()).hexdigest(),turns={c["id"]:len(c["rows"]) for c in cases}))
    print("CPU",CPU_LIMIT,EVIDENCE,flush=True)
    state=json.loads((REPORTS/"summary.json").read_text("utf8")) if full else {}
    if full: assert state["fast"]["ok"] and state["fast"]["candidate"]==source
    mode="full" if full else "fast"
    entry=state[mode]=dict(candidate=source,cpu=EVIDENCE,limit=CPU_LIMIT,hashes=[],rounds=[],ok=False)
    started=time.monotonic()
    for n in range(3 if full else 1):
        with candidate() as (root,env):
            if n==0:
                entry["regressions"]=regress(root,env,True)
                path=REPORTS/"regression_contract.json"
                previous=json.loads(path.read_text("utf8")) if path.exists() else {}
                if full or not previous.get("diagnostic") or previous.get("candidate")!=source:
                    write("regression_contract.json",dict(contract=json.loads((HERE/"regression_contract.json").read_text("utf8")),
                        results=entry["regressions"],candidate=source))
            results=round_cases(root,env,cases)
            entry["hashes"].append(quality(results))
            entry["cases"]=results
            entry["passed"]=sum(r["ok"] for r in results.values())
            entry["native"]=sum(r["native"] for r in results.values())
            status,privacy=wave1_gate(results)
            entry["rounds"].append(dict(status=status,privacy=privacy,passed=entry["passed"],native=entry["native"]))
            entry["seconds"]=round(time.monotonic()-started,1)
            print(mode,n,entry["passed"],entry["hashes"][-1],flush=True)
            write("summary.json",state)
            write("failures.json",{key:v for key,v in results.items() if not v["ok"] or not v["native"]})
    assert check()==trees and candidate_hash()==source
    entry["ok"]=(all(x["ok"] and not x["new"] for x in entry["regressions"].values())
                 and all(r["status"]!="FAIL" for r in entry["rounds"])
                 and len(set(entry["hashes"]))==1)
    entry["status"]=status if entry["ok"] else "FAIL"
    print(mode,entry["status"],flush=True)
    write("summary.json",state)
    return 0 if entry["ok"] else 1

if __name__=="__main__":
    sys.exit(main())
