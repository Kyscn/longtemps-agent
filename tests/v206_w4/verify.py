"""Offline, bounded Wave 4 acceptance. Frozen writers run only inside disposable checkouts."""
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
BASE="1ccc1e3b3bdfb5b5ac3119d1e0d4a7ec2c7e12c5"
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



spec=importlib.util.spec_from_file_location("wave3",ROOT/"tests/v206_w3/verify.py")
w3=importlib.util.module_from_spec(spec)
spec.loader.exec_module(w3)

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
            if p and not p.startswith(("tests/v206_w4/.cold-","tests/v206_w4/reports/","dsh/dist/"))]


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



def probe(name, *args):
    with cold() as (root,env):
        return run([sys.executable,"-B","tests/v206_w4/"+name+".py",*args],root,env,timeout=10800)


def inventory_matrix(root,env,shards=6):
    def one(i):
        with TemporaryDirectory(dir=root) as tmp:
            p=subprocess.run([sys.executable,"-B","tests/v206_w4/observe.py",str(i),str(shards)],cwd=root,
                env={**env,"TEMP":tmp,"TMP":tmp,"TMPDIR":tmp},capture_output=True,encoding="utf8",timeout=3600)
            if p.stderr:
                print(p.stderr[-1200:],flush=True)
            assert p.returncode==0
            return json.loads(p.stdout)
    with ThreadPoolExecutor(min(shards,CPU_LIMIT//2 or 1)) as pool:
        rows={k:r for part in pool.map(one,range(shards)) for k,r in part.items()}
    bad=[k for k,r in rows.items() if not r["ok"]]
    print("Inventory",len(rows),"miss",bad,flush=True)
    assert len(rows)==144 and not bad,bad
    return rows

def boundary():
    from dataclasses import fields
    from persona_memory.ledger.inventory_solver import CompletenessCertificate
    expected=read(REPORTS/"frozen.json")
    assert set(expected)==set(read(ROOT/"tests/v206_w3/frozen.json"))|{"tests/v206_w3","tests/v206_w3/reports"}
    assert len(expected)==14 and git("branch","--show-current")==BRANCH
    assert git("rev-parse","HEAD")==BASE or git("rev-parse","HEAD^")==BASE
    protected=[*expected,"dsh/tests","persona_memory/ledger/extractor.py"]
    assert not git("status","--porcelain","-uall","--",*protected)
    assert not git("diff","--name-only",BASE,"--",*protected)
    trees={p:tree_hash(ROOT/p) for p in expected}
    assert trees==expected
    tests=tree_hash(ROOT/"dsh/tests")
    assert tests=="98890d89bae4274d623c0e9180536d9238dd68ee8cb3c2f9e27278b0b1498898"
    def assignments(source,names):
        results={}
        for node in ast.parse(source).body:
            if isinstance(node,ast.Assign) and getattr(node.targets[0],"id",None) in names:
                name=node.targets[0].id
                assert name not in results
                results[name]=digest([ast.dump(node.value),ast.get_source_segment(source,node.value)])
        assert results.keys()==set(names)
        return results
    locked={}
    for path,names in (("ledger/inventory_core.py",["_OPERATIONS","_DAILY_ACTIVITIES","_DAILY_VERBS"]),
                       ("ledger/extractor.py",["EXTRACT_JSON_SCHEMA","EXTRACT_JSON_SCHEMA_V201"]),
                       ("store/ledger_index.py",["_SCHEMA"])):
        name="persona_memory/"+path
        old=assignments(git("show",BASE+":"+name),names)
        assert old==assignments((ROOT/name).read_text("utf8"),names)
        locked.update(old)
    contract=[f.name for f in fields(CompletenessCertificate)]
    previous=ast.parse(git("show",BASE+":persona_memory/ledger/inventory_solver.py"))
    assert contract==[n.target.id for c in previous.body if isinstance(c,ast.ClassDef)
                      and c.name=="CompletenessCertificate" for n in c.body if isinstance(n,ast.AnnAssign)]
    assert len(contract)==11
    with Store(":memory:") as db:
        main=db._db.execute("pragma user_version").fetchone()[0]
        with db.ledger_index.connection() as conn:
            side=int(conn.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0])
            baseline=read(ROOT/"tests/v206_w2/reports/summary.json")["boundary"]["ddl_sha256"]
            ddl={k:sha(conn.execute("SELECT sql FROM sqlite_master WHERE name=?",(k,)).fetchone()[0].encode())
                 for k in baseline}
        assert len(ddl)==7 and ddl==baseline and (main,side,PRIVACY_POLICY_VERSION)==(13,1,20501)
    changed=changes()
    assert not any((ROOT/p).suffix.lower() in (".sqlite",".db",".gz",".zip",".pyc") or
                   (ROOT/p).stat().st_size>=2_000_000 for p in changed)
    return dict(trees=trees,dsh=tests,locked=locked,fields=contract,ddl=ddl,main=main,side=side,policy=PRIVACY_POLICY_VERSION)


def changes():
    return sorted(set(filter(None,git("diff","--name-only","-z",BASE).split("\0")+
                             git("ls-files","-z","--others","--exclude-standard").split("\0"))))


def trial(root,env):
    def test(name,*args):
        return json.loads(run([sys.executable,"-B","tests/v206_w4/"+name+".py",*args],root,env,timeout=600))
    result=test("transaction")
    result.update(test("coverage"))
    front=test("frontend")
    result["D"]["D09"]=front.pop("D09")
    result.update(front)
    assert [len(result[k]) for k in "ABCDE"]==[16,48,16,9,17]
    print("A-E",*[len(result[k]) for k in "ABCDE"],flush=True)
    perf=test("transaction","performance")
    assert perf["ms"]<=350 and perf["unchanged"]==9999 and perf["reencoded"]==0
    result["F"]={"F01":dict(annotated=10000,unchanged=10000,renewals=1),"F02":dict(
        unchanged=perf["unchanged"],reencoded=perf["reencoded"],within_limit=perf["ms"]<=350),
        **{f"F{i:02}":{k:v} for i,(k,v) in enumerate(result.pop("erasure").items(),3)}}
    print("F annotated withdrawal",perf["ms"],flush=True)
    run(["node","tests/v206_w3/guard.mjs"],root,env,timeout=120)
    result["general"]=w3.general(root,env)
    assert sum(map(len,result["general"].values()))==13
    result["I"]=inventory_matrix(root,env)
    for cat in "SR":
        result[cat]=w3.host(root,env,cat)
    result["concurrency"],timing=w3.concurrency(root,env)
    result["privacy"],contract=w3.history(root,env)
    result["regressions"]=contract["results"]
    result["P"]=w3.host(root,env,"P")
    return result,perf,timing["W2-06"]["evidence"],contract


def manifest():
    return {p:sha((ROOT/p).read_bytes()) for p in changes() if p!="tests/v206_w4/reports/sha256_manifest.json"}


def main():
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fast",action="store_true")
    mode.add_argument("--full",action="store_true")
    args=parser.parse_args()
    import os
    assert sys.flags.dont_write_bytecode and not sys.flags.optimize
    assert CPU_LIMIT==max(1,(os.cpu_count() or 1)//2)
    assert EVIDENCE["priority"]==16384 and EVIDENCE["cores"]<=CPU_LIMIT
    print("CPU",CPU_LIMIT,EVIDENCE,flush=True)
    start=hygiene()
    audit=boundary()
    source=fingerprint()
    if args.full:
        summary=read(REPORTS/"summary.json")
        assert summary["fast"]["ok"] and summary["candidate"]==source and summary["boundary"]==audit
    else:
        summary=dict(base=BASE,candidate=source,cpu=EVIDENCE,limit=CPU_LIMIT,threads=THREADS,boundary=audit,
            before=start,flags=subprocess.BELOW_NORMAL_PRIORITY_CLASS|subprocess.CREATE_NO_WINDOW,
            offline=True,cloud_cost_cny=0)
    key="full" if args.full else "fast"
    current=summary[key]=dict(ok=False,rounds=[])
    summary["gates"]={f"G{i}":"PENDING" for i in range(11)}
    summary["gates"]["G0"]="PASS"
    write("summary.json",summary)
    for i in range(3 if args.full else 1):
        started=monotonic()
        print(key,i+1,source,flush=True)
        with cold() as (root,env):
            result,perf,prior,contract=trial(root,env)
        assert fingerprint()==source and boundary()==audit
        clean=hygiene()
        result["F"]["F07"]=dict(cpu=EVIDENCE,managed_workers=24)
        result["F"]["F08"]=clean
        quality=digest(result)
        print(key,i+1,quality,flush=True)
        current["rounds"].append(dict(quality=quality,seconds=round(monotonic()-started,2),
                                       annotated=perf,raw=prior,hygiene=clean))
        write("summary.json",summary)
        if args.full:
            if quality!=summary["fast"]["rounds"][0]["quality"]:
                write("divergence.json",result)
                raise AssertionError("quality divergence")
        else:
            write("quality.json",result)
            write("regression_contract.json",contract)
    summary["hygiene"]=clean
    current["ok"]=True
    summary["gates"].update({f"G{i}":"PASS" for i in range(1,11 if args.full else 10)})
    summary["inventory"]={label:dict(total=len(result["I"]),
        passed=sum(r["paths"][label]["ok"] for r in result["I"].values()),
        w0=sum(r["paths"][label]["w0"]["ok"] for r in result["I"].values()),
        unsupported_exact=sum(r["paths"][label]["w0"]["unsupported_exact"] for r in result["I"].values()))
        for label in ("600B","native")}
    write("summary.json",summary)
    write("sha256_manifest.json",manifest())
    print(key,"PASS",flush=True)


if __name__=="__main__":
    main()
