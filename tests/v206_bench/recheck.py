"""Read-only verification of all committed inputs, egress and scores. No benchmark cache."""
import json,zipfile
from pathlib import Path
from report import OUT,NAME,manifest,filename,flags,hashfile,plans,judge,digest,check_inputs,ddl
from gates import git,boundary
from corpus import cases
from audit import audit
from checks import validate,negative

def check():
    data=cases()
    frozen=json.loads((OUT/"dataset_manifest.json").read_bytes())
    assert manifest()==frozen["files"]
    assert json.loads((OUT/"dataset.json").read_bytes())==data
    assert validate(data)
    record=json.loads((OUT/(NAME+".json")).read_bytes())
    assert record["controls"]==negative(data)
    assert record["bounds"]==boundary()
    saved=json.loads((OUT/"overlap_audit.json").read_bytes())
    assert all(saved[k]==v for k,v in audit(data).items())
    assert record["BENCH_ACCEPTANCE"]=="PASS" and all(record["gates"].values())
    assert not record["errors"] and len(set(record["hashes"]))==1
    schema=ddl()
    with zipfile.ZipFile(OUT/"wire.zip") as z:
        assert len(z.namelist())==len(set(z.namelist()))==1992
        for k in range(3):
            trial={}
            for v in ("v1","v2"):
                rows=trial[v]={}
                for c in data:
                    scores={}
                    for label,spec in plans(c,v).items():
                        obs=None
                        if spec:
                            name=filename(v,k,c,label)
                            obs=json.loads(z.read(name[:-3]+".json"))
                            check_inputs(c,obs)
                            if v=="v2":assert obs["db"]["ddl"]==record["ddl"]==schema
                        scores[label]=judge(c,obs,v,label)
                    rows[c["id"]]=flags(scores)
            h=digest(trial)
            assert h==record["hashes"][k]==frozen["quality"][k] and digest(record["rows"])==h
            print("verified cold replay",k+1,h,flush=True)
    print(git("rev-parse","HEAD"),hashfile(OUT/"dataset_manifest.json"),flush=True)

if __name__=="__main__":check()

