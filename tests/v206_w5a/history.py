"""No verifier entry point is invoked in the original checkout."""
from audit5 import *
def regression(root,e,out):
    from resource_limit import isolated
    def local(*args):return run(['git',*args],root,e)
    local('init','--initial-branch',BRANCH)
    obj=(ROOT/git('rev-parse','--git-path','objects')).resolve()
    assert obj.is_relative_to(ROOT)
    (root/'.git/objects/info/alternates').write_bytes((obj.as_posix()+'\n').encode())
    local('update-ref','HEAD',BASE)
    local('config','core.autocrlf',git('config','--get','core.autocrlf'))
    local('read-tree','HEAD')
    # Reuse the isolated trial only. Its legacy boundary and report writer target a prior HEAD.
    code="""import sys,json
from pathlib import Path
sys.path.insert(0,str(Path('tests/v206_w4').resolve()))
import importlib.util
spec=importlib.util.spec_from_file_location("isolated_wave4",Path("tests/v206_w4/verify.py"))
w=importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)
root=Path.cwd()
result,perf,raw,contract=w.trial(root,w.isolated(root))
entry=json.loads((root/'tests/v206_w1/reports/summary.json').read_text('utf8'))['fast']
workers=[v for item in entry['cases'].values() for v in item.get('workers',[])]
data=dict(quality=w.digest(result),annotated=perf,raw=raw,contract=contract,
          history_cpu=w.EVIDENCE,worker_cpu=workers,quality_input=result)
Path('trial.json').write_text(json.dumps(data,ensure_ascii=False),'utf8')
"""
    start=now()
    out.update(history_exit=None,progress=[])
    with subprocess.Popen([sys.executable,'-B','-u','-c',code],cwd=root,env=isolated(root),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf8',errors='replace') as job:
        out['history_pid']=job.pid
        for line in job.stdout:
            status=line.rstrip()
            print(status[:160],flush=True)
            out['progress'].append(status)
            out['seconds']=(now()-start)/1e9
            save('regression_contract.json',out)
        out.update(history_exit=job.wait(),seconds=(now()-start)/1e9)
        if out['history_exit']:
            for name in ('regression_contract','summary','failures'):
                path=Path('tests/v206_w1/reports')/(name+'.json')
                if (root/path).exists() and (not (ROOT/path).exists() or filehash(root/path)!=filehash(ROOT/path)):
                    with (OUT/('first_history_'+name+'.json')).open('xb') as dst:
                        dst.write((root/path).read_bytes())
                    if name=='regression_contract':
                        contract=read(root/path)
                        out.update(contract=contract,contract_sha256=digest(contract),categories=categories(contract['results']))
            raise RuntimeError('frozen history exited '+str(out['history_exit']))
    data=read(root/'trial.json')
    q=data.pop('quality_input')
    with (OUT/'quality_input.json').open('xb') as stream:stream.write(canonical(q))
    out.update(data,**details(q),quality_input_sha256=filehash(OUT/'quality_input.json'),
               contract_sha256=digest(data['contract']),categories=categories(data['contract']['results']))
    assert out['quality_input_sha256']==out['quality']
    assert out['checkpoints']==48 and out['general']==13 and not out['R_wrong'] and not any(out['unsupported'].values())
    assert all('R11'<=k<='R20' for k in out['R_miss'])
