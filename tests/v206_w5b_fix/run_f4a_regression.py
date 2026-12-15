"""F4A offline rerun. No legacy report writers or real embedding servers."""
from dataclasses import fields
import argparse
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE/"reports"
W5 = ROOT/"tests/v206_w5a"
sys.path[:0] = [str(ROOT), str(ROOT/"tests/v206_w1")]
from resource_limit import EVIDENCE, isolated
from persona_memory.ledger.inventory_solver import CompletenessCertificate
from persona_memory.store.api import Store
from persona_memory.store.ledger_index import PRIVACY_POLICY_VERSION

PY = [sys.executable, "-B", "-X", "utf8"]


class Utf8Child(subprocess.Popen):
    """Preserve resource_limit's affinity/priority and make child CLI flags explicit."""
    def __init__(self,args,*rest,**kwargs):
        if isinstance(args,(list,tuple)) and str(args[0])==sys.executable:
            tail=list(args[1:])
            if tail[:1]==["-B"]:
                tail.pop(0)
            if tail[:2]==["-X","utf8"]:
                del tail[:2]
            args=[*PY,*tail]
        super().__init__(args,*rest,**kwargs)


def read(file):
    return json.loads(file.read_bytes())


def save(name, data):
    OUT.mkdir(exist_ok=True)
    path = OUT/("f4a_"+name+".json")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes((json.dumps(data,ensure_ascii=False,indent=2)+"\n").encode())
    tmp.replace(path)


def wave(n):
    spec = spec_from_file_location("wave"+str(n), ROOT/f"tests/v206_w{n}/verify.py")
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


w1, w4 = wave(1), wave(4)
w3 = w4.w3


CAPTURE = "isolation/official-capture.cjs"
OLD_CAPTURE_SHA256 = "a8d12cbdb869a1ded31bc27564f31ba63b8e2799d869605dc2397bf0bc6447cd"
R4_CAPTURE_SHA256 = "53a12134e8adbb61bba067ce32267320c6f03b02dc997c42275a1bc67107f98f"
R4_DSH_SHA256 = "1ce224ddfac64ef6c0c350691f6350c942018b1b968a3fc66b343608f9ca8128"


def dsh_proof(folder):
    import stat

    def regular(path):
        info = path.lstat()
        assert not path.is_symlink() and not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT), path
        if stat.S_ISDIR(info.st_mode):
            for child in path.iterdir():
                yield from regular(child)
        else:
            assert stat.S_ISREG(info.st_mode), path
            yield path

    def digest(items):
        return sha256(b"".join(key.encode()+b"\0"+items[key] for key in sorted(items,key=Path))).hexdigest()

    items = {p.relative_to(folder).as_posix():sha256(p.read_bytes()).digest() for p in regular(folder)}
    assert len(items)==58 and items[CAPTURE].hex()==R4_CAPTURE_SHA256
    assert digest(items)==R4_DSH_SHA256
    del items[CAPTURE]
    frozen = digest(items)
    assert len(items)==57 and frozen=="7288c6683494fa203e71d4a978f9c8d339f7498fd0c3ed7ee3db21014bd32ac6"
    items[CAPTURE] = bytes.fromhex(OLD_CAPTURE_SHA256)
    return dict(frozen=57, frozen_sha256=frozen, reconstructed=digest(items))


def boundary():
    frozen = read(W5/"reports/fast/frozen.json")
    trees = {p:w4.tree_hash(ROOT/p) for p in frozen}
    assert len(trees)==16 and trees==frozen
    baseline = read(ROOT/"tests/v206_w4/reports/summary.json")["boundary"]
    proof = dsh_proof(ROOT/"dsh/tests")
    assert proof["reconstructed"]==baseline["dsh"]=="98890d89bae4274d623c0e9180536d9238dd68ee8cb3c2f9e27278b0b1498898"
    dsh = w4.tree_hash(ROOT/"dsh/tests")
    assert dsh==R4_DSH_SHA256
    cert = [f.name for f in fields(CompletenessCertificate)]
    with Store(":memory:") as db, db.ledger_index.connection() as c:
        ddl = {k:sha256(c.execute("SELECT sql FROM sqlite_master WHERE name=?",(k,)).fetchone()[0].encode()).hexdigest()
               for k in baseline["ddl"]}
        versions = [db._db.execute("pragma user_version").fetchone()[0],
                    int(c.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0]),
                    PRIVACY_POLICY_VERSION]
    assert cert==baseline["fields"] and len(cert)==11
    assert ddl==baseline["ddl"] and len(ddl)==7 and versions==[13,1,20501]
    assert re.search(r"cosine_floor: float = \.55\b",(ROOT/"persona_memory/ledger/hybrid_recall.py").read_text("utf8"))
    return dict(head=w4.git("rev-parse","HEAD"),trees=trees,dsh=dsh,w5a=w4.tree_hash(W5),
                ddl=ddl,versions=versions,certificate=cert,cosine_floor=.55,
                production={p:w4.tree_hash(ROOT/p) for p in ("persona_memory","dsh/src")})


def run(args, wd, env):
    p = subprocess.run(args,cwd=wd,env=env,encoding="utf8",errors="replace",
                       stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=1800)
    if p.returncode:
        print(p.stdout[-3500:],flush=True)
        p.check_returncode()
    return p.stdout


def environment(root, tmp):
    env = isolated(root)
    env.update(dict.fromkeys(("TEMP","TMP","TMPDIR","APPDATA","LOCALAPPDATA","USERPROFILE","HOME","DSH_HOME"),str(tmp)))
    return env


def snapshot(root):
    for name in w4.git("ls-files","-z").split("\0"):
        if not name or name.startswith(("dsh/dist/","tests/v206_w5a/")):
            continue
        dst = root/name
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/name,dst)
    env = environment(root,root)
    run(["node","src/host/build.mjs"],root/"dsh",env)
    return env


def node_suite(wd,env,files,n):
    log = run(["node","--test","--test-concurrency=4","--test-timeout=180000",
               "--test-reporter=tap",*files],wd,env)
    counts = {k:int(v) for k,v in re.findall(r"^# (tests|pass|fail|skipped|cancelled|todo) (\d+)",log,re.M)}
    assert counts==dict(tests=n,**{"pass":n},fail=0,skipped=0,cancelled=0,todo=0),counts
    return counts


def sandbox(root,env):
    """Apply a directory-only Windows ACL to all disposable test trees.

    A Windows Python 3.14 mkdtemp creates a protected DACL, so the parent's
    ACL alone does not propagate. Keep the original network audit hook.
    Never change a test, a junction API, or an exception/skip handler.
    """
    shim=root/"scratch_policy"
    shim.mkdir()
    offline=root/"tests/v206_bench/offline/sitecustomize.py"
    (shim/"sitecustomize.py").write_text(f"import runpy\nrunpy.run_path({str(offline)!r})\n"+r'''
from pathlib import Path
import subprocess, tempfile
_root = Path(__file__).resolve().parents[1]
_create = tempfile.mkdtemp
def isolated_directory(*args, **kwargs):
    folder = _create(*args, **kwargs)
    path = Path(folder).resolve(strict=True)
    if not path.is_relative_to(_root) or path == _root:
        raise RuntimeError("temporary directory outside checkout")
    subprocess.run(["icacls", str(path), "/deny", "*S-1-1-0:(CI)(IO)(WA,WEA)"],
                   check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return folder
tempfile.mkdtemp = isolated_directory
''',"utf8")
    return {**env,"PYTHONPATH":os.pathsep.join((str(shim),env["PYTHONPATH"]))}


def history(root,env,emit):
    for suite,n in (("host",221),("isolation",15)):
        files=sorted((root/"dsh/tests"/suite).glob("*.test.mjs"))
        emit("dsh_"+suite,node_suite(root/"dsh",env,files,n))
    # Retain the native outcome separately, including any extra passes.
    baseline=read(W5/"reports/fast/regression_contract.json")["contract"]
    native=w1.regress(root,env,True)
    def categories(results):
        return {k:sum(r[k] if type(r[k]) is int else len(r[k]) for name,r in results.items()
                      if name not in ("v206_w1","DSH")) for k in ("actual","passed","known","skipped","replaced","new")}
    emit("native_history",dict(totals=categories(native),suites=native))
    rows=native
    if os.name=="nt" and any(set(v["skipped"])<set(baseline["results"][k]["skipped"]) for k,v in native.items()):
        emit("sandbox","all temporary subdirectories deny Windows WA and WEA, files unaffected")
        rows=w1.regress(root,sandbox(root,env),True)
    totals=categories(rows)
    emit("history",dict(totals=totals,suites=rows))
    assert read(root/"tests/v206_w1/regression_contract.json")==baseline["contract"]
    matched = (rows==baseline["results"] and all(r["ok"] for r in rows.values())
               and all(not r["new"] and r["known"]==rows[k]["known"] and r["replaced"]==rows[k]["replaced"]
                       and set(r["skipped"])<=set(rows[k]["skipped"]) and r["actual"]==rows[k]["actual"]
                       for k,r in native.items())
               and totals==dict(actual=1163,passed=1143,known=3,skipped=2,replaced=15,new=0))
    emit("history_matches",matched)
    assert rows["v206_w1"]["passed"]==23 and rows["DSH"]["passed"]==236


def behavior(root,env,emit):
    race,special=w3.concurrency(root,env)
    assert set(race["c"])=={f"C{i:02}" for i in range(1,41)}
    assert set(special)=={f"W2-{i:02}" for i in range(1,21)}
    emit("wave2",dict(concurrency=len(race["c"]),special=len(special),raw=special["W2-06"]["evidence"],
                      digests=[w4.digest(race),w4.digest(special)]))
    cases=[c for c in read(root/"tests/v206_bench/reports/dataset.json") if c["id"].startswith("P")]
    privacy=w1.round_cases(root,env,cases)
    workers=[v for r in privacy.values() for v in r.get("workers",[])]
    assert len(workers)==24 and all(w["cores"]<=12 and w["priority"]==16384 for w in workers)
    assert w1.wave1_gate(privacy)==("PASS",{})
    emit("privacy",dict(passed=len(privacy),workers=len(workers),quality=w1.quality(privacy)))
    run(["node","tests/v206_w3/guard.mjs"],root,env)
    general=w3.general(root,env)
    assert sum(map(len,general.values()))==13
    emit("counterexamples",dict(passed=13,digest=w4.digest(general)))
    for kind in "RSP":
        rows=w3.host(root,env,kind)
        miss=sorted(k for k,v in rows.items() if not v["native"] or not v["ok"])
        emit("wave3_"+kind,dict(passed=len(rows)-len(miss),miss=miss,total=len(rows),
                                 wrong=sum(bool(r["detail"].get("wrong")) for r in rows.values()),
                                 checkpoints=sum(len(v["checks"]) for v in rows.values()),digest=w4.digest(rows)))


def inventory(root,env,emit):
    def probe(*args):
        return json.loads(w4.run([*PY,"tests/v206_w4/"+args[0]+".py",*args[1:]],root,env,timeout=600))
    results=probe("transaction")
    results.update(probe("coverage"))
    front=probe("frontend")
    results["D"]["D09"]=front.pop("D09")
    results.update(front)
    perf=probe("transaction","performance")
    assert perf["ms"]<=350 and perf["unchanged"]==9999 and perf["reencoded"]==0
    counts={k:len(results[k]) for k in "ABCDE"}
    counts["F"]=2+len(results["erasure"])
    assert list(counts.values())==[16,48,16,9,17,6]
    emit("wave4",dict(counts=counts,total=sum(counts.values()),annotated=perf,digest=w4.digest(results)))
    rows=w4.inventory_matrix(root,env)
    budgets={b:dict(passed=sum(v["paths"][b]["ok"] for v in rows.values()),
                    unsupported=sum(v["paths"][b]["w0"]["unsupported_exact"] for v in rows.values()))
             for b in ("600B","native")}
    assert all(d==dict(passed=144,unsupported=0) for d in budgets.values())
    emit("inventory",dict(paths=budgets,digest=w4.digest(rows)))

def package(tmp,env):
    from dsh.package_plugin import runtime_files
    manifest,files=runtime_files()
    path=Path(run([*PY,"dsh/package_plugin.py","--out-dir",tmp],ROOT,env).strip())
    with tarfile.open(path) as tar:
        count=len(tar.getmembers())
        assert len(files)==count==198
        assert sorted(tar.getnames())==sorted("package/"+k for k in files)
        assert all(m.isfile() and tar.extractfile(m).read()==files[m.name[8:]] for m in tar)
        tar.extractall(tmp,filter="data")
    return dict(allowlist=len(files),archive=count,sha256=sha256(path.read_bytes()).hexdigest())


def special(tmp,env,emit):
    emit("package",package(tmp,env))
    pkg=tmp/"package"
    shim=tmp/"shim"
    shim.mkdir()
    (shim/"sitecustomize.py").write_text(
        f"import sys\nsys.path[:0]=[{str(pkg)!r},{str(ROOT/'tests/v206_bench')!r}]\nimport worker\n","utf8")
    preload=shim/"flags.cjs"
    preload.write_text("const cp=require('node:child_process'),spawn=cp.spawn;\n"
        "cp.spawn=(cmd,args,opts)=>spawn(cmd,['-B','-X','utf8',...args],opts);\n"
        "require('node:module').syncBuiltinESMExports();","utf8")
    keys=["guard_"+k for k in "number name lower chars end tool abort cancel overflow revoke".split()]
    keys+=["rpc_"+k for k in "invalid_input invalid_mode no_local chat private egg_fiction cancel late".split()]
    keys+=[f"matrix{i}" for i in range(16)]
    p=subprocess.run(["node","--require",preload,W5/"host.mjs",sys.executable],cwd=pkg,
                     env={**env,"PYTHONPATH":str(shim),"W5_FILTER":",".join(keys)},
                     capture_output=True,encoding="utf8",timeout=600)
    rows=dict(json.loads(line) for line in p.stdout.splitlines())
    if p.returncode:
        print(p.stderr[-1200:],{k:v for k,v in rows.items() if not v["ok"]},flush=True)
    p.check_returncode()
    assert sorted(rows)==sorted(keys) and all(v["ok"] for v in rows.values())
    emit("wave5a",dict(cases={k:v["ok"] for k,v in rows.items()},
                       early_bytes=sum(v["early"] for k,v in rows.items() if k.startswith("guard_"))))
    emit("F1",node_suite(ROOT,env,[HERE/"test_f1_delivery_guard.mjs"],8))
    for name,n in (("f2_recall_plan",8),("f3_compound_executor",11),("f4_generalization_600",2)):
        log=run([*PY,HERE/f"test_{name}.py"],ROOT,env)
        assert f"Ran {n} test" in log and re.search(r"^OK$",log,re.M),log[-600:]
        names=re.findall(r"^(test_\w+) .*? \.\.\. ",log,re.M)
        assert len(names)==n
        emit(name[:2].upper(),dict(passed=n,tests=names))
    result=read(OUT/"f4a_summary.json")
    assert result["passed"]
    emit("generalization",result)


def hygiene():
    counts={g:sum(1 for _ in ROOT.rglob(g)) for g in ("*.pyc","__pycache__","*.tgz",".cold-*",".f4a-*",".f1-delivery-*")}
    assert not any(counts.values()),counts
    return counts


def main():
    subprocess.Popen=Utf8Child
    parser=argparse.ArgumentParser()
    parser.add_argument("--section",choices=("history","behavior","resume-wave4","special","all","combine"),default="all")
    section=parser.parse_args().section
    assert sys.flags.utf8_mode and sys.flags.dont_write_bytecode and not sys.flags.optimize and EVIDENCE["cores"]<=12
    assert os.environ["PYTHONDONTWRITEBYTECODE"]=="1"
    started=monotonic()
    audit=boundary()
    if section=="combine":
        combined=dict(opening=audit,seconds=0)
        for name in ("history","behavior","special"):
            data=read(OUT/f"f4a_{name}.json")
            assert data["opening"]==audit and data["unchanged"] and data["passed"]
            combined["seconds"]+=data.pop("seconds")
            combined.update(data)
        assert combined["history_matches"] and combined["generalization"]==read(OUT/"f4a_summary.json")
        assert combined["closing_clean"]==hygiene()
        save("regression",combined)
        return
    report=dict(passed=False,cpu=EVIDENCE,cloud_cost_cny=0,opening=audit)
    if section=="resume-wave4":
        prior=read(OUT/"f4a_behavior.json")
        assert prior["opening"]==audit and prior["opening_clean"]==hygiene()
        assert prior["wave2"]["concurrency"]==40 and prior["wave2"]["special"]==20
        assert prior["wave3_R"]["passed"]>=50 and not prior["wave3_R"]["wrong"]
        assert prior["privacy"]["passed"]==60 and prior["counterexamples"]["passed"]==13
        assert prior["wave3_S"]["passed"]==64 and prior["wave3_P"]["checkpoints"]==48
        report.update(prior,resumed_at="wave4",prior_seconds=prior["seconds"])
    def emit(key,data):
        report[key]=data
        report["seconds"]=round(monotonic()-started+report.get("prior_seconds",0),2)
        save({"all":"regression","resume-wave4":"behavior"}.get(section,section),report)
        print(key,str(data)[:220],flush=True)
    emit("opening_clean",hygiene())
    if section!="special":
        with TemporaryDirectory(dir=ROOT,prefix=".f4a-") as folder:
            root=Path(folder)
            env=snapshot(root)
            if section in ("history","all"):
                history(root,env,emit)
            if section in ("behavior","all"):
                behavior(root,env,emit)
            if section in ("behavior","all","resume-wave4"):
                inventory(root,env,emit)
    if section in ("special","all"):
        with TemporaryDirectory(dir=ROOT,prefix=".f4a-") as folder:
            tmp=Path(folder)
            env=environment(ROOT,tmp)
            run(["node","src/host/build.mjs"],ROOT/"dsh",env)
            special(tmp,env,emit)
    assert audit==boundary()
    report.update(unchanged=True,passed=report.get("history_matches",True))
    emit("closing_clean",hygiene())
    if not report["passed"]:
        raise SystemExit("Historical contract mismatch")


if __name__=="__main__":
    main()
