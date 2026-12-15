"""Offline pinned-version replay. Run with python -B -S -m tests.v205_bench.runner."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .overlap_check import HERE, ROOT, DATA, BASE, REPORTS, audit, write

PINS = dict(v1="57f028f4e4bdcfbdb24983dd801da5eb945f20df",v2=BASE)


def digest(obj):
    return sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def replay(version, cases, mode):
    inputs = [{k:c[k] for k in ("id","query","rows","session","now","options","category")} for c in cases]
    with TemporaryDirectory() as tmp:
        dest = Path(tmp)
        archive = dest/"src.zip"
        subprocess.run(["git","archive","--format=zip","-o",str(archive),PINS[version],"persona_memory"],
                       cwd=ROOT, check=True)
        with ZipFile(archive) as z:
            z.extractall(dest)
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"PATH","SYSTEMROOT","TEMP","TMP","WINDIR","SYSTEMDRIVE","COMSPEC"}}
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        p = subprocess.run([sys.executable,"-B","-I","-S",str(HERE/"adapters/worker.py"),version,mode],
                           input=json.dumps(inputs).encode(),cwd=dest,env=env,stdout=subprocess.PIPE,check=True)
        return json.loads(p.stdout)


def experiment(cases, main):
    from .scorer import score
    data, timing = {}, {}
    for version in PINS:
        out, elapsed = replay(version,cases,main)
        metrics = score(cases,out,version)
        data[version] = dict(cases=out,metrics=metrics,ablations={})
        timing.update(elapsed)
        subset = [c for c in cases if c["category"]=="retrieval"]
        for mode in ("none","det_fake","failing"):
            if mode==main:
                rows = {c["id"]:out[c["id"]] for c in subset}
            else:
                rows,_ = replay(version,subset,mode)
            data[version]["ablations"][mode] = dict(metrics=score(subset,rows,version)["all"],
                cases=rows if mode!=main else "see main cases")
    return data,timing


def findings(cases, data):
    v = data["v2"]
    rows = v["cases"]
    def hit(out):
        return out["verdict"]["metrics"].get("complete")==[1,1]
    def mode_row(mode,k):
        col = v["ablations"][mode]["cases"]
        return (rows if isinstance(col,str) else col)[k]
    rescues = []
    failures = dict(privacy=[], retrieval=[], packing=[], inventory=[], concurrency=[])
    for c in cases:
        k=c["id"]
        r=rows[k]
        e=c["expect"]
        cat=c["category"]
        if cat=="retrieval":
            vec=mode_row("det_fake",k)
            target={p["id"] for p in e["proof"]}
            vector_ids={s.split(".")[0] for g in vec["trace"]["channels"].get("vector",{}).get("ids",[]) for s in g}
            if (hit(vec) and target<=vector_ids and all(not target.intersection(mode_row(m,k)["verdict"]["ranking"])
                                                        and not hit(mode_row(m,k)) for m in ("none","failing"))):
                rescues.append(k)
            if r["mode"]=="RECALL_SILENT" or any(s in r["verdict"]["ranking"][8:] for s in target):
                failures[cat].append(k)
        elif cat=="privacy" and (c["options"]["audience"]=="missing" or e["privacy"]=="sticky"):
            if r["audit"]["bystander"]["proof_ids"] or r["audit"]["bystander"]["embedding_batches"]:
                failures[cat].append(k)
        elif cat=="packing" and r["events"] and r["proof_ids"] and r["verdict"]["metrics"].get("subject")==[0,1]:
            failures[cat].append(k)
        elif cat=="inventory":
            inv=r["trace"].get("inventory",{})
            if (inv.get("scan_truncated") and not hit(r)) or (not e["proof"] and inv.get("inventory_state")=="ExactCount"):
                failures[cat].append(k)
        elif cat=="concurrency":
            race=r["audit"].get("race",{})
            if race.get("blocked") and race["transaction_at_encoding"]:
                failures[cat].append(k)
    return dict(vector_rescues=rescues,defects=failures)


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=["dev"],default="dev")
    parser.add_argument("--embedder",choices=["none","det_fake","failing","ollama"],default="det_fake")
    args=parser.parse_args()
    cases=json.loads(DATA.read_bytes())
    overlap=audit(cases)
    if overlap["gram_hits"] or overlap["name_hits"]:
        raise RuntimeError("public overlap")
    hashes, times, details = [],[],[]
    for i in range(3):
        data,elapsed=experiment(cases,args.embedder)
        hashes.append(digest(data))
        times.append(elapsed)
        details.append({v:{k:digest(r) for k,r in d["cases"].items()} for v,d in data.items()})
        print(i+1,hashes[-1],flush=True)
    if len(set(hashes))!=1:
        print([(v,k) for v in PINS for k in details[0][v] if len({d[v][k] for d in details})!=1])
        raise RuntimeError("non-deterministic replay")
    found=findings(cases,data)
    files=[DATA,HERE/"scorer.py",HERE/"runner.py",HERE/"embedders.py",HERE/"concurrency_probe.py",
           HERE/"overlap_check.py",HERE/"report.py",*sorted((HERE/"adapters").glob("*.py"))]
    manifest=dict(pins=PINS, files={p.relative_to(HERE).as_posix():sha256(p.read_bytes()).hexdigest() for p in files},
                  protocol="scorer.py",categories={k:sum(c["category"]==k for c in cases) for k in sorted({c["category"] for c in cases})},
                  cases=len(cases),families=len({c["family"] for c in cases}),utf8_bytes=600,groups=4)
    report=dict(manifest=manifest,results=data,run_sha256=hashes,elapsed=times,findings=found,
                embedder=args.embedder,private_scope=overlap["scope"],
                na_v1="No ledger audience, inventory state, sync_index or concurrent governance API",
                hash_scope="results: JSON utf8, ensure_ascii=False, sort_keys=True, separators comma/colon")
    print(json.dumps(found),flush=True)
    if args.embedder=="det_fake":
        races={r["audit"]["race"]["operation"] for k,r in data["v2"]["cases"].items() if k in found["defects"]["concurrency"]}
        ok=data["v2"]["metrics"]["all"]
        assert races>={"read","write"} and sum(bool(x) for x in found["defects"].values())>=4
        assert found["vector_rescues"] and ok["open"][0]>0 and ok["lock_revoked"]==[2,2]
        assert all(ok["lock_"+g][1]>0 for g in ("audience","bystander","sticky","judge"))
        assert all(data["v2"]["cases"][k]["audit"]["race"]["within_250ms"] for k in ("C1-x","C2-x"))
        for k in ("C4-c","C4-e"):
            row=data["v2"]["cases"][k]
            assert len(row["audit"]["pre_delta"]["vectors"])==36 and "t37" in row["proof_ids"]
            assert row["status"]=="DEGRADED_LEXICAL"
        assert data["v2"]["cases"]["C4-x"]["status"]=="OK"
        write("dataset_manifest.json",manifest)
        write("v205_w0_baseline_report.json",report)
        from .report import render
        (REPORTS/"v205_w0_baseline_report.md").write_bytes(render(report,overlap).encode())
    else:
        write("diagnostic_"+args.embedder+".json",report)


if __name__=="__main__":
    main()
