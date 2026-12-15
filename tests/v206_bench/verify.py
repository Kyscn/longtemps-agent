"""Offline release gate. Every full invocation starts with a clean temporary export."""
import argparse, json, sys, time, subprocess, tempfile, os, gzip
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from isolate import export, HERE, ROOT
from corpus import longs

def one(path,env,job):
    dest,config=job
    start=time.monotonic()
    try:
        run=subprocess.run([sys.executable,"-B",HERE/"worker.py","batch"],cwd=path,env=env,
            input=json.dumps(dict(dest=str(dest),input=config))+"\n",capture_output=True,encoding="utf8",timeout=10800,check=True)
        record=json.loads(run.stdout)
        if record.get("error"):print(dest.name,record["error"][-500:],flush=True)
    except Exception as exc:
        with gzip.open(dest,"wt") as f:json.dump(dict(exception=str(exc)),f)
        record=dict(seconds=round(time.monotonic()-start,3),error=str(exc))
    return dest.name,record

def dispatch(exports,jobs,limit=16):
    result={}
    with ThreadPoolExecutor(limit) as pool:
        futures=[pool.submit(one,*exports[v],(d,c)) for v,d,c in jobs]
        for i,f in enumerate(as_completed(futures),1):
            name,record=f.result()
            result[name]=record
            if len(jobs)<100 or i%50==0 or len(name.split('-'))==3:print(i,len(jobs),name,record["seconds"],flush=True)
    return result

def burst(c):
    return dict(rows=c["rows"],mode=True,delay=True)

def full():
    from contextlib import ExitStack
    with ExitStack() as stack:
        work=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="lt206-traces-")))
        exports={(v,k):stack.enter_context(export(v)) for k in range(3) for v in ("v1","v2")}
        jobs=[((v,k),work/f"{v}-{k}-{c['id']}.gz",burst(c)) for c in reversed(list(longs()))
              for k in range(3) for v in ("v2","v1")]
        print("Cold replay: long sessions",flush=True)
        from gates import finish
        code=finish(exports,work,{},jobs)
    assert not work.exists() and all(not p.exists() for p,env in exports.values())
    print("Temporary copies removed",flush=True)
    return code

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--full",action="store_true",required=True)
    parser.parse_args()
    assert sys.dont_write_bytecode and __debug__
    from gates import boundary
    from report import OUT,manifest
    boundary()
    frozen=OUT/"dataset_manifest.json"
    if frozen.exists():assert json.loads(frozen.read_bytes())["files"]==manifest()
    code=full()
    boundary()
    if code==0:
        from recheck import check
        check()
    sys.exit(code)


