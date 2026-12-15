"""Compare with the published W4 results, including the identities of known failures."""
import re,sys,subprocess
from pathlib import Path
from isolate import HERE,export

def regress(root,env):
    frozen=(root/"tests/v205_w4/reports/v205_w4_report.md").read_text("utf8")
    expectations={n:[int(a),int(b),int(c),int(d)] for n,a,b,c,d in re.findall(
        r"^\| ([\w/]+) \| (\d+) \| (\d+) \| (\d+) \| (\d+) \|$",frozen,re.M)}
    assert len(expectations)==21,expectations
    # The committed W4 report predates W4.1, which added 17 passing cases.
    assert sum(len(re.findall(r"^    def test_",p.read_text("utf8"),re.M))
               for p in (root/"tests/v205_w4").glob("test_*.py"))==44
    expectations["v205_w4"]=[44,44,0,0]
    # Includes the historical HTTP snapshot suite on a process-local loopback server.
    env={**env,"PYTHONPATH":str(HERE/"offline"),"NODE_OPTIONS":"--require="+str(HERE/"offline"/"block.cjs")}
    suites={}
    for name,(passed,n,fail,skip) in expectations.items():
        if name=="DSH":
            wd=root/"dsh"
            tests=[f for d in ("host","isolation") for f in sorted((wd/"tests"/d).glob("*.test.mjs"))]
            cmd=["node","--test","--test-concurrency=4","--test-timeout=90000","--test-reporter=tap",*tests]
        else:
            wd=root
            folder=name if name.startswith(("evaluation/","benchmarks")) else "tests/"+name
            cmd=[sys.executable,"-B","-m","unittest","discover","-s",folder,"-p","test_*.py","-v"]
        p=subprocess.run(cmd,cwd=wd,env=env,capture_output=True,encoding="utf8",errors="replace",timeout=1800)
        if name=="DSH":
            values=[int(m[1]) if (m:=re.search("# "+key+r" (\d+)",p.stdout)) else -1 for key in ("pass","tests","fail","skipped")]
            failures=re.findall("^not ok .*",p.stdout,re.M)
            skips=[]
        else:
            failures=re.findall(r"^(?:FAIL|ERROR): (\w+)",p.stderr,re.M)
            skips=re.findall(r"^(\w+) .*? \.\.\. skipped ",p.stderr,re.M)
            total=int(m[1]) if (m:=re.search(r"Ran (\d+) tests?",p.stderr)) else -1
            values=[total-len(failures)-len(skips),total,len(failures),len(skips)]
        ok=(values==[passed,n,fail,skip] and p.returncode==int(bool(fail))
            and all("FAIL: "+s+" " in frozen for s in failures) and all("| "+s+" |" in frozen for s in skips))
        suites[name]=dict(actual=values,expected=[passed,n,fail,skip],failures=failures,skips=skips,ok=ok)
        print(name,values,ok,flush=True)
        if not ok:
            print(failures,skips,p.stderr[-1400:],re.findall("not ok .*",p.stdout)[:4],flush=True)
    return suites

if __name__=="__main__":
    with export("v2") as pair:
        print(all(r["ok"] for r in regress(*pair).values()))

