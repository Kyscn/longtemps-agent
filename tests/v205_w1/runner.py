"""Offline W1 comparison. Never execute the W0 runner or overlap audit."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
B=HERE.parent/"v205_bench"
sys.path.insert(0,str(B))
from scorer import score

BASE="fb6bac540bc1543f2cf80e15500dd877b36ad878"
OUT=HERE/"reports"
cases=json.loads((B/"datasets/dev_synthetic_v1.json").read_bytes())
baseline=json.loads((B/"reports/v205_w0_baseline_report.json").read_bytes())["results"]["v2"]


def run(version):
    with TemporaryDirectory(dir=ROOT) as d:
        path=Path(d)
        if version=="baseline":
            archive=path/"src.zip"
            subprocess.run(["git","archive","--format=zip","-o",str(archive),BASE,"persona_memory"],cwd=ROOT,check=True)
            with ZipFile(archive) as z:
                z.extractall(path)
        else:
            shutil.copytree(ROOT/"persona_memory",path/"persona_memory")
        env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","PATH","WINDIR","SYSTEMDRIVE","COMSPEC"}}
        env.update(PYTHONDONTWRITEBYTECODE="1",W1=version,TEMP=d,TMP=d,TMPDIR=d)
        inputs=[{k:v for k,v in c.items() if k not in ("expect","names","scenario")} for c in cases]
        out,times=json.loads(subprocess.check_output([sys.executable,"-B","-I","-S",str(HERE/"worker.py"),version,"det_fake"],
                                                   input=json.dumps(inputs).encode(),cwd=d,env=env))
        metrics=score(cases,out,"v2")
        diff=[c["id"] for c in cases if (version=="baseline" or c["category"]!="privacy")
              and out[c["id"]]["verdict"]!=baseline["cases"][c["id"]]["verdict"]]
        print(version,metrics["all"],"changed",diff,flush=True)
        return dict(metrics=metrics,changed=diff,cases=out,times=times)


def main():
    if not __debug__: raise RuntimeError("optimization disabled for assertions")
    files=json.loads((B/"reports/dataset_manifest.json").read_bytes())["files"]
    hashes={p:sha256((B/p).read_bytes()).hexdigest() for p in files}
    assert hashes==files and len(files)==10
    ref=run("baseline")
    assert not ref["changed"] and ref["metrics"]==baseline["metrics"]
    if "--baseline-only" in sys.argv:return
    new=run("candidate")
    targets=dict(open=11,lock_audience=4,lock_bystander=3,lock_sticky=6,lock_judge=4,lock_revoked=2,
                 isolation=19,no_bystander=19,no_encoding=19,no_extraction=19,recall8=11,complete=11)
    passed=not new["changed"] and all(new["metrics"]["privacy"][k]==[n,n] for k,n in targets.items())
    OUT.mkdir(exist_ok=True)
    report=dict(base=BASE,hashes=hashes,baseline=ref["metrics"],candidate=new,passed=passed)
    (OUT/"v205_w1_report.json").write_bytes((json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode())
    lines=["# W1 权限离线复测","",f"基准 {BASE} 逐题判定一致。候选通过判定 {passed}。",
           "", "|类别|指标|基准|候选|","|---|---|---:|---:|"]
    for cat,m in ref["metrics"].items():
        for k,(a,b) in m.items():
            x,y=new["metrics"][cat][k]
            lines.append(f"|{cat}|{k}|{a}/{b}|{x}/{y}|")
    lines.extend(["","## 冻结指纹","",*[f"- {p} `{v}`" for p,v in hashes.items()]])
    (OUT/"v205_w1_report.md").write_bytes(("\n".join(lines)+"\n").encode())
    assert passed


if __name__=="__main__":
    main()
