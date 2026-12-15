"""Offline W2 comparison. Never execute the W0 runner or overlap audit."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
B=HERE.parent/"v205_bench"
sys.path.insert(0,str(B))
from scorer import score

BASE="61f450e8d094c853f4c1de0738944e645a6f6c48"
OUT=HERE/"reports"
cases=json.loads((B/"datasets/dev_synthetic_v1.json").read_bytes())
baseline=json.loads((HERE.parent/"v205_w1/reports/v205_w1_report.json").read_bytes())["candidate"]


def run(version):
    with TemporaryDirectory(dir=ROOT) as d:
        path=Path(d)
        shutil.copytree(ROOT/"persona_memory",path/"persona_memory")
        env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC"}}
        env.update(PYTHONDONTWRITEBYTECODE="1",W2=version,TEMP=d,TMP=d,TMPDIR=d)
        inputs=[{k:v for k,v in c.items() if k not in ("expect","names","scenario")} for c in cases]
        out,times=json.loads(subprocess.check_output([sys.executable,"-B","-I","-S",str(HERE/"worker.py"),version,"det_fake"],
                                                   input=json.dumps(inputs).encode(),cwd=d,env=env))
        metrics=score(cases,out,"v2")
        diff=[c["id"] for c in cases if c["category"]!="concurrency"
              and out[c["id"]]["verdict"]!=baseline["cases"][c["id"]]["verdict"]]
        print(version,metrics["all"],"changed",diff,flush=True)
        return dict(metrics=metrics,changed=diff,cases=out,times=times)


def main():
    if not __debug__: raise RuntimeError("optimization disabled for assertions")
    files=json.loads((B/"reports/dataset_manifest.json").read_bytes())["files"]
    hashes={p:sha256((B/p).read_bytes()).hexdigest() for p in files}
    assert hashes==files and len(files)==10
    assert len(cases)==120 and sum(c["category"]!="concurrency" for c in cases)==108
    ref=baseline
    new=run("candidate")
    targets=dict(open=11,lock_audience=4,lock_bystander=3,lock_sticky=6,lock_judge=4,lock_revoked=2,
                 isolation=19,no_bystander=19,no_encoding=19,no_extraction=19,recall8=11,complete=11)
    passed=not new["changed"] and all(new["metrics"]["privacy"][k]==[n,n] for k,n in targets.items())
    expected=dict(responsive=9,withdrawn=2,incremental=3,recall8=10,complete=10,native_complete=10)
    passed &= all(new["metrics"]["concurrency"][k]==[n,n] for k,n in expected.items())
    for case in cases:
        if case["category"]!="concurrency" or case["options"]["probe"] not in ("delta","synced"):
            continue
        record=new["cases"][case["id"]]
        trace=record["trace"]
        delta=case["options"]["probe"]=="delta"
        for phase,counts in (("index",(36,36) if delta else (37,37)),
                             ("on_read",(37,36) if delta else (37,37))):
            data=record["audit"][phase]["counts"]
            assert (data["indexed_spans"],data["span_vectors"])==counts
        assert (trace["query_embed_calls"],trace["passage_embed_calls"])==(1,0)
        assert (trace["provider_status"],trace["index_freshness"],trace["retrieval_status"])==(
            "HEALTHY","PARTIAL" if delta else "FRESH","OK")
        assert not trace["index_rebuilt"]
    OUT.mkdir(exist_ok=True)
    report=dict(base=BASE,hashes=hashes,baseline=ref["metrics"],candidate=new,passed=passed)
    (OUT/"v205_w2_report.json").write_bytes((json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode())
    lines=["# W2 并发与权限离线复测","",f"基准 {BASE}，非并发判定变化 {new['changed']}。候选通过判定 {passed}。",
           "", "|类别|指标|基准|候选|","|---|---|---:|---:|"]
    for cat,m in ref["metrics"].items():
        for k,(a,b) in m.items():
            x,y=new["metrics"][cat][k]
            lines.append(f"|{cat}|{k}|{a}/{b}|{x}/{y}|")
    lines.extend(["","## 逐题判定","","|类别|题号|W1|W2|","|---|---|---|---|"])
    for c in cases:
        key=c["id"]
        verdicts=[json.dumps(r["cases"][key]["verdict"],sort_keys=True) for r in (ref,new)]
        lines.append(f"|{c['category']}|{key}|{verdicts[0]}|{verdicts[1]}|")
    lines.extend(["","## 冻结指纹","",*[f"- {p} `{v}`" for p,v in hashes.items()]])
    (OUT/"v205_w2_report.md").write_bytes(("\n".join(lines)+"\n").encode())
    assert passed


if __name__=="__main__":
    main()
