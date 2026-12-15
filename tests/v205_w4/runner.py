"""Compare full verdicts against W3 with the frozen public scorer."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
B = HERE.parent/"v205_bench"
sys.path.insert(0, str(B))
from scorer import score

BASE = "f47ef5a922e5d61f8f47a4a0191a159747c27042"
OUT = HERE/"reports"
CASES = json.loads((B/"datasets/dev_synthetic_v1.json").read_bytes())
W3 = json.loads((HERE.parent/"v205_w3/reports/v205_w3_report.json").read_bytes())["candidate"]


def run(mask, mode="det_fake", cases=CASES, source=ROOT):
    with TemporaryDirectory(dir=ROOT) as d:
        shutil.copytree(source/"persona_memory", Path(d)/"persona_memory")
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC","PATHEXT"}}
        env.update(PYTHONDONTWRITEBYTECODE="1", TEMP=d, TMP=d, TMPDIR=d, HOME=d, USERPROFILE=d)
        inputs = [{k:v for k,v in c.items() if k not in ("expect","names","scenario")} for c in cases]
        out,times = json.loads(subprocess.check_output(
            [sys.executable,"-B","-I","-S",str(HERE/"adapter.py"),mask,mode],
            input=json.dumps(inputs).encode(), cwd=d, env=env))
        metrics = score(cases,out,"v2")
        changed = [k for k,v in out.items() if v["verdict"] != W3["cases"][k]["verdict"]]
        print(mask, mode, metrics.get("inventory"),
              "changes",len(changed), flush=True)
        return dict(metrics=metrics, cases=out, changed=changed, times=times)


def digest(record):
    return sha256(json.dumps(record,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()


def quality(record):
    # No clocks, process scheduling, SQLite audit or synthetic service timings.
    keys = ("verdict","text","proof_ids","ranking","native","bytes","mode","status","evidence","tail","batch_sizes")
    return {k:{name:v.get(name) for name in keys} for k,v in record["cases"].items()}


def delta(old, new):
    gains, losses = [], []
    for key,v in new.items():
        a,b = old[key]["verdict"], v["verdict"]
        def check(field,x,y):
            if x != y:
                (gains if y>x else losses).append(key+"/"+field)
        for label,(actual,_) in b["metrics"].items():
            sign = -1 if label in ("misattribution","unsupported_exact","silent") else 1
            check(label,sign*a["metrics"][label][0],sign*actual)
        for left,right in zip(a["members"],b["members"],strict=True):
            assert left["target"]==right["target"]
            for field in ("top8","delivered"):
                check(field+"/"+left["target"],left[field],right[field])
            for word in set(left["missing"] + right["missing"]):
                check("detail/"+left["target"]+"/"+word,word not in left["missing"],word not in right["missing"])
    return dict(gain=sorted(gains), regression=sorted(losses),
                improved=sorted({s.split("/")[0] for s in gains}),
                regressed=sorted({s.split("/")[0] for s in losses}))



def extra(out):
    counts = dict(exact=0,empty=0,numeric=0,truncated=0,aligned=0,ghost=0)
    for c in CASES:
        if c["category"]!="inventory":
            continue
        item = out["cases"][c["id"]]
        inv = item["trace"]["inventory"]
        expected = c["expect"]["count"]
        counts["truncated"] += inv["scan_truncated"]
        if expected:
            match = inv["bounds"]==[expected]*2
            counts["numeric"] += match
            counts["exact"] += match and inv["inventory_state"]=="ExactCount"
        else:
            counts["empty"] += inv["inventory_state"]=="Unresolved" and not item["proof_ids"]
        fragments = inv.get("delivered",[])
        shown = {key for x in fragments for key in x["ids"] if x["line"] in item["text"]}
        if "delivered" in inv:
            counts["ghost"] += len(set(item["proof_ids"])-shown)
        for member in c["expect"]["proof"]:
            keys = {member["id"],*member.get("also",[])}
            counts["aligned"] += any(keys.intersection(x["ids"]) and x["line"] in item["text"] and
                all(word in x["line"] for word in member["all"]) and
                any(r["id"] in keys.intersection(x["ids"]) and r["text"].rstrip("。") in x["line"]
                    for r in c["rows"]) for x in fragments)
    return counts


def gates(r):
    for name in ("retrieval","packing","companion","privacy","concurrency"):
        assert r["metrics"][name]==W3["metrics"][name],(name,r["metrics"][name])
    for c in CASES:
        k = c["id"]
        row = r["cases"][k]
        if c["category"]!="inventory":
            assert quality(r)[k]==quality(W3)[k],k
        else:
            inv=row["trace"]["inventory"]
            assert not inv["clipped"] and inv["certificate"]["delivery_complete"]
            assert inv["verified_bounds"]==inv["bounds"]
            assert row["native"]["proof_ids"]==row["proof_ids"]
            if c["expect"]["count"] is None:
                assert not row["proof_ids"] and row["evidence"]=="NO_CONFIRMED_RECORD"
            else:
                assert row["evidence"]=="EVIDENCE_PRESENT" and all(inv["certificate"].values())
        assert row["native"]["bytes"]<=600
        if c["options"].get("probe") in ("delta","synced"):
            t = row["trace"]
            partial = c["options"]["probe"]=="delta"
            assert (t["query_embed_calls"],t["passage_embed_calls"])==(1,0)
            assert t["vector_coverage"]==dict(eligible=37,available=36 if partial else 37,pending=int(partial))
            assert (t["provider_status"],t["index_freshness"],t["retrieval_status"])==(
                "HEALTHY","PARTIAL" if partial else "FRESH","OK")
            counts = row["audit"]["index"]["counts"]
            assert [counts["indexed_spans"],counts["span_vectors"]]==c["expect"]["vector_counts"]
            assert not t["index_rebuilt"]
    assert extra(r)==dict(exact=16,empty=2,numeric=16,truncated=0,aligned=25,ghost=0),extra(r)
    for field,(n,d) in r["metrics"]["inventory"].items():
        assert n==(0 if field in ("misattribution","silent","unsupported_exact") else d),field


def write_json(name, obj):
    (OUT/name).write_bytes((json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode())


def fingerprint(r):
    return digest([quality(r),{k:v["trace"]["inventory"] for k,v in r["cases"].items()
                               if "inventory" in v["trace"]}])


def main(baseline):
    from concurrent.futures import ThreadPoolExecutor
    assert __debug__ and sys.dont_write_bytecode and len(CASES)==120
    base = run("base",source=baseline)
    assert quality(base)==quality(W3) and base["metrics"]==W3["metrics"]
    assert fingerprint(base)==fingerprint(W3)
    masks = {"1"*i+"0"*(5-i):[f"A{i}" if i else "W4-0"] for i in range(6)}
    for kind in ("only","without"):
        for i in range(5):
            mask = "".join(str(int((i==j)==(kind=="only"))) for j in range(5))
            masks.setdefault(mask,[]).append(f"{kind}_S{i+1}")
    assert len(masks)==14
    matrix = {}
    previous = quality(base)
    with ThreadPoolExecutor(3) as pool:
        jobs = {m:pool.submit(run,m) for m in masks if m!="00000"}
        for mask,names in masks.items():
            r = jobs[mask].result() if mask in jobs else base
            data = quality(r)
            additional = extra(r)
            change = delta(previous,data)
            matrix[mask] = dict(names=names,metrics=r["metrics"],extra=additional,sha256=fingerprint(r),
                                changed=r["changed"],vs_base=delta(quality(base),data))
            if names[0].startswith("A"):
                matrix[mask]["step"]=change
                assert not change["regression"],change
                previous = data
                step=int(names[0][1:])
                if step>=1:
                    assert not additional["truncated"]
                    assert all(r["cases"][c["id"]]["verdict"]["metrics"]["complete"]==[1,1]
                               for c in CASES if c["family"]=="I5")
                if step>=2:
                    assert additional["aligned"]==25 and r["metrics"]["inventory"]["misattribution"]==[0,3]
                if step>=3:
                    assert additional["numeric"]==16
                if step>=4:
                    assert additional["empty"]==2 and r["metrics"]["inventory"]["honest"]==[18,18]
                if step==5:
                    candidate=r
                    gates(r)
    hashes=[fingerprint(candidate)]
    controls={}
    with ThreadPoolExecutor(2) as pool:
        for mode,r in zip(("det_fake","det_fake","none","failing"),
                          pool.map(lambda mode:run("11111",mode),("det_fake","det_fake","none","failing"))):
            if mode=="det_fake":
                gates(r)
                hashes.append(fingerprint(r))
            if mode!="det_fake":
                assert extra(r)==dict(exact=0,empty=2,numeric=16,truncated=0,aligned=25,ghost=0)
                assert all(r["cases"][c["id"]]["trace"]["inventory"]["inventory_state"]==
                           ("LowerBound" if c["expect"]["proof"] else "Unresolved")
                           for c in CASES if c["category"]=="inventory")
            controls[mode]=dict(metrics=r["metrics"],extra=extra(r),sha256=fingerprint(r),
                                statuses={k:v["status"] for k,v in r["cases"].items()})
    assert len(set(hashes))==1,hashes
    OUT.mkdir(exist_ok=True)
    write_json("v205_w4_ablation.json",dict(matrix=matrix,controls=controls,run_sha256=hashes))
    write_json("v205_w4_report.json",dict(base=BASE,baseline=base["metrics"],baseline_extra=extra(base),
        candidate=candidate,extra=extra(candidate),quality_sha256=hashes,cloud_cost=0))
    return hashes


if __name__=="__main__":
    from zipfile import ZipFile
    with TemporaryDirectory(dir=ROOT) as tmp:
        archive=Path(tmp)/"w3.zip"
        subprocess.run(["git","archive","--format=zip","-o",archive,BASE,"persona_memory"],cwd=ROOT,check=True)
        with ZipFile(archive) as source:
            source.extractall(tmp)
        main(Path(tmp))
