"""Compare full verdicts against W2 with the frozen public scorer."""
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

BASE = "c5a83d0fe1c14448bbc5a3f19966eb87fd3ebc85"
OUT = HERE/"reports"
CASES = json.loads((B/"datasets/dev_synthetic_v1.json").read_bytes())
W2 = json.loads((HERE.parent/"v205_w2/reports/v205_w2_report.json").read_bytes())["candidate"]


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
        changed = [k for k,v in out.items() if v["verdict"] != W2["cases"][k]["verdict"]]
        print(mask, mode, metrics.get("retrieval"), metrics.get("packing"), metrics.get("companion"),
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


def gates(r):
    expected = dict(
        retrieval=dict(recall8=29,complete=24,native_complete=24,subject=3,silent=0),
        packing=dict(recall8=26,complete=18,native_complete=18,subject=9,unique=3,silent=0),
        companion=dict(quiet=6,recall8=10,complete=10,native_complete=10,abstain=2,misattribution=0,silent=0))
    for name,values in expected.items():
        for k,n in values.items():
            assert r["metrics"][name][k]==[n,W2["metrics"][name][k][1]], (name,k,r["metrics"][name])
    for cat in ("privacy","inventory","concurrency"):
        assert r["metrics"][cat]==W2["metrics"][cat],cat
    for c in CASES:
        key = c["id"]
        entry = r["cases"][key]
        assert entry["native"]["bytes"]<=600
        if c["category"]=="inventory":
            for k in ("verdict","proof_ids","text","native","ranking"):
                assert entry[k]==W2["cases"][key][k],(key,k)
        if c["options"].get("probe") in ("delta","synced"):
            t = entry["trace"]
            partial = c["options"]["probe"]=="delta"
            assert (t["query_embed_calls"],t["passage_embed_calls"])==(1,0)
            assert t["vector_coverage"]==dict(eligible=37,available=36 if partial else 37,pending=int(partial))
            assert (t["provider_status"],t["index_freshness"],t["retrieval_status"])==(
                "HEALTHY","PARTIAL" if partial else "FRESH","OK")
            counts = entry["audit"]["index"]["counts"]
            assert [counts["indexed_spans"],counts["span_vectors"]]==c["expect"]["vector_counts"]
            assert not t["index_rebuilt"]


def write_json(name, obj):
    (OUT/name).write_bytes((json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode())


def main(baseline=None):
    assert sys.dont_write_bytecode and __debug__
    files = json.loads((B/"reports/dataset_manifest.json").read_bytes())["files"]
    assert len(files)==10 and all(sha256((B/p).read_bytes()).hexdigest()==h for p,h in files.items())
    assert len(CASES)==120
    if baseline:
        base = run("base",source=baseline)
        assert not base["changed"]
    matrix = {}
    previous = W2["cases"]
    final = "111111"
    for i in range(7):
        mask = "1"*i+"0"*(6-i)
        name = f"A{i}" if i else "W3-0"
        result = run(mask)
        current = quality(result)
        change = delta(previous,current)
        assert not change["regression"], (name,change)
        if not i:
            assert not result["changed"], result["changed"]
        if 1<=i<=4:
            assert any("/silent" not in s for s in change["gain"])
        if i>=4:
            gates(result)
        matrix[name] = dict(mask=mask,metrics=result["metrics"],sha256=digest(current),
                            vs_previous=change,vs_w2=delta(W2["cases"],current),changed=result["changed"])
        previous = current
    candidate = result
    hashes = [digest(previous)]
    for i in range(2):
        repeat = run(final)
        gates(repeat)
        hashes.append(digest(quality(repeat)))
    assert len(set(hashes))==1,hashes
    # Only the independent ablations overlap. Each gets its own isolated
    # interpreter, source copy, database, service and model plan.
    from concurrent.futures import ThreadPoolExecutor
    jobs = [(f"{kind}_E{i+1}", "".join(str(int((i==j)==(kind=="only"))) for j in range(6)))
            for kind in ("only","without") for i in range(6)]
    with ThreadPoolExecutor(3) as pool:
        for (name,mask),r in zip(jobs,pool.map(run,[m for _,m in jobs]),strict=True):
            current=quality(r)
            matrix[name] = dict(mask=mask,metrics=r["metrics"],sha256=digest(current),
                                           vs_w2=delta(W2["cases"],current),vs_final=delta(current,previous))
    controls={}
    for mode in ("none","failing"):
        r=run(final,mode)
        assert r["metrics"]["companion"]["abstain"]==[2,2]
        controls[mode]=dict(metrics=r["metrics"],sha256=digest(quality(r)),
                            statuses={k:v["status"] for k,v in r["cases"].items()})
    OUT.mkdir(exist_ok=True)
    write_json("v205_w3_ablation.json",dict(matrix=matrix,controls=controls,run_sha256=hashes))
    write_json("v205_w3_report.json",dict(base=BASE,hashes=files,baseline=W2["metrics"],
        candidate=candidate,quality_sha256=hashes,real_vectors="未在本轮离线验收"))
    return hashes


if __name__=="__main__":
    main()
