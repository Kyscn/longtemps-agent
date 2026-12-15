from pathlib import Path
import subprocess, sys, json, gzip, os, re, socket
from hashlib import sha256

from audit import audit,ROOT,BASE,OLD,HERE
from paths import plans
from corpus import cases
from verify import dispatch

TREES={"dsh":"0712eab61b86d4bd02dc6646b41049c23d6614b8",
 "persona_memory/store/migrations":"d19e36a9c24307ed8a227948707aa4fd6c3cc249",
 "tests/v205_bench":"e48a8e56cac977533e5d2f263a17fb5e7e89c2b9",
 "tests/v205_w1":"abc659b5e7ee05e097e441186eb4ae7870315235",
 "tests/v205_w2":"e3dd8aa9978d93a77bbd110eb60b035553eee721",
 "tests/v205_w3":"0d27494eaa6323f3a42afa293e80b4a86404c4b0",
 "tests/v205_w4":"92a14825074c891c9d722e591be7c87781583f0a"}
BRANCH="feat/v2.0.6-stoploss-rebuild"
def git(*cmd):
    return subprocess.check_output(["git",*cmd],cwd=ROOT).decode().strip()

def boundary():
    head=git("rev-parse","HEAD")
    assert git("branch","--show-current")==BRANCH
    assert head==BASE or git("show","-s","--format=%P",head)==BASE
    assert git("rev-parse","v1.0.1^{commit}")==OLD
    assert git("rev-parse","feat/v2.0.5-architecture-rebuild")==BASE
    assert not git("diff","--name-only",BASE,"--",".",":(exclude)tests/v206_bench")
    assert not git("ls-files","--others","--exclude-standard","--",".",":(exclude)tests/v206_bench")
    for k,v in TREES.items():
        assert git("rev-parse",BASE+":"+k)==git("rev-parse","HEAD:"+k)==v
    assert all(not any(ROOT.rglob(pattern)) for pattern in ("*.pyc","__pycache__"))
    with socket.socket() as client:
        code=client.connect_ex(("127.0.0.1",11434))
        assert code==10061,code
    return dict(trees=TREES,base=BASE,old=OLD,port=code,pyc=0,cache=0)

def batch(data,work,exports):
    jobs=[]
    for c in data:
        for v,k in exports:
            for label,cfg in plans(c,v).items():
                if not cfg or c["id"][0]=="P" and c["group"]==3:continue
                dest=work/f"{v}-{k}-{c['id']}-{label}.gz"
                jobs.append(((v,k),dest,cfg))
    return sorted(jobs,key=lambda x:-len(x[2]["rows"]))

def finish(exports,work,times,long_jobs=None):
    from regression import regress
    bounds=boundary()
    import runpy
    data=cases()
    if data!=runpy.run_path(str(HERE/"corpus.py"))["cases"]():
        print("Corpus changed during development. Discarding the exploratory batch.",flush=True)
        return 2
    from checks import validate
    validate(data)
    overlap=audit(data)
    jobs=batch(data,work,exports)
    assert len(long_jobs)==96 and not times
    assert not overlap["gram_hits"] and not overlap["name_hits"]
    jobs=sorted(long_jobs+jobs,key=lambda job:-len(job[2]["rows"]))
    print("Independent host and service paths",len(jobs),flush=True)
    # Several frozen host tests use 300ms deadlines. Give them an idle machine
    # and a separate export, with the exact published fixture timeouts.
    from isolate import export
    with export("v2") as pair:
        suites=regress(*pair)
    times.update(dispatch(exports,jobs,16))
    from report import seal
    return seal(data,work,times,overlap,bounds,suites)

