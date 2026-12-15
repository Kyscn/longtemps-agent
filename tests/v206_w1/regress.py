import json, re, subprocess, sys
from resource_limit import CPU_LIMIT


def regress(root,env,full):
    contract=json.loads((root/"tests/v206_w1/regression_contract.json").read_text("utf8"))
    results={}
    safety=set()
    for name,count in {"v206_w1":None,**contract["suites"]}.items():
        if not full and name not in ("v206_w1","DSH","V20","v205_w1","v205_w2","v205_w3","v205_w4","v205_bench"):
            continue
        if name=="DSH":
            wd=root/"dsh"
            tests=[f for d in ("host","isolation") for f in sorted((wd/"tests"/d).glob("*.test.mjs"))]
            cmd=["node","--test","--test-concurrency="+str(max(1,min(4,CPU_LIMIT//3))),
                 "--test-timeout=90000","--test-reporter=tap",*tests]
        else:
            wd=root
            folder=name if name.startswith(("evaluation/","benchmarks")) else "tests/"+name
            cmd=[sys.executable,"-B","-m","unittest","discover","-s",folder,"-p","test_*.py","-v"]
        p=subprocess.run(cmd,cwd=wd,env=env,capture_output=True,encoding="utf8",errors="replace",timeout=1800)
        if name=="DSH":
            passed,total,failures,skip=[int(m[1]) if (m:=re.search("# "+key+r" (\d+)",p.stdout)) else -1
                                      for key in ("pass","tests","fail","skipped")]
            bad=re.findall("^not ok .*",p.stdout,re.M)
            ok=passed==total and total>=count and failures==skip==p.returncode==0
            summary=dict(actual=total,passed=passed,known=[],replaced=[],skipped=[],new=bad,ok=ok)
        else:
            out=p.stderr
            failed=re.findall(r"^(FAIL|ERROR): (\w+) \(([\w.]+)\)",out,re.M)
            skips=re.findall(r"^(\w+) .*? \.\.\. skipped ",out,re.M)
            total=int(m[1]) if (m:=re.search(r"Ran (\d+) tests?",out)) else -1
            bad=[];known=[];replaced=[]
            for category,test,identity in failed:
                replacement=contract["replaced"].get(name+"/"+identity.split(".")[0]+"."+test)
                if category=="FAIL" and replacement and replacement in safety:
                    replaced.append(test)
                elif category=="FAIL" and test in contract["known"].get(name,[]):
                    known.append(test)
                else:
                    bad.append(identity)
            if name=="v206_w1":
                safety=set(re.findall(r"^\w+ \(([\w.]+)\) \.\.\. ok$",out,re.M))
                assert set(contract["replaced"].values())<=safety, out[-1300:]
            ok=(not bad and total>0 and (count is None or count==total)
                and sorted(skips)==sorted(contract["skips"].get(name,[]))
                and sorted(known)==sorted(contract["known"].get(name,[]))
                and p.returncode==int(bool(failed)))
            summary=dict(actual=total,passed=total-len(failed)-len(skips),known=known,skipped=skips,
                         replaced=replaced,new=bad,ok=ok)
        results[name]=summary
        print(name,summary["passed"],"/",total,ok,summary["new"][:5],flush=True)
    return results
