from base import *
ARMS=('A0',)
from concurrent.futures import ThreadPoolExecutor,as_completed

def run_guard(root,e,case,path):
    t=now()
    data=json.dumps([case,path])+'\n'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        env_child={**e,'TEMP':tmp,'TMP':tmp,'TMPDIR':tmp}
        if path=='switch':
            # The frozen privacy-switch harness intentionally owns its transport.
            # These cases are independent of ranking and enforce no RPC for protected turns.
            row=json.loads(run(['node','tests/v206_w1/switch_host.mjs',tmp,sys.executable],root,env_child,input=json.dumps(case)))
            if row['protected']:
                for f in Path(tmp).rglob('*'):
                    if f.is_file():
                        b=f.read_bytes()
                        assert all(r['text'].encode(codec) not in b for codec in ('utf8','utf-16-le') for r in case['rows'])
            return dict(rows=dict.fromkeys(ARMS,row),switch=True,ms=(now()-t)/1e6)
        with subprocess.Popen([sys.executable,'-B',HERE/'guard_child.py'],cwd=root,env=env_child,stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,encoding='utf8',bufsize=1) as p:
            model=LocalEmbedding()
            try:
                while True:
                    p.stdin.write(data)
                    p.stdin.flush()
                    msg=json.loads(p.stdout.readline())
                    if 'request' not in msg:break
                    endpoint,body,timeout=msg['request']
                    assert endpoint in ('/api/tags','/api/embed') and (not body or body['model']==MODEL)
                    data=json.dumps(model.request(endpoint,body,timeout))+'\n'
            finally:p.stdin.close()
            assert not p.wait(30)
            return dict(**msg,ms=(now()-t)/1e6)

def guardrails(root,e):
    cases=read(root/'tests/v206_bench/reports/dataset.json')
    jobs={}
    for c in cases:
        if c['id'][0]=='P':jobs[c['id']]=(c,'switch' if c['group']==2 else 'main')
        if c['id'][0]=='S':
            for path in ('on','off'):jobs[c['id']+'/'+path]=(c,path)
    name='arm_guardrails.json'
    assert not (OUT/name).exists()
    report=dict(production=snapshot(),rows={},errors={},finished=False)
    assert report['production']==snapshot()
    def batch(keys,n):
        with ThreadPoolExecutor(n) as pool:
            running={pool.submit(run_guard,root,e,*jobs[k]):k for k in keys if k not in report['rows']}
            for f in as_completed(running):
                key=running[f]
                try:report['rows'][key]=f.result()
                except Exception as exc:
                    report['errors'].setdefault(key,[]).append(type(exc).__name__)
                    print('guard failed',key,type(exc).__name__,flush=True)
                if len(report['rows'])%5==0:print('guard',len(report['rows']),key,flush=True)
                save(name,report)
    batch(['P01','P25','S01/on','P54','P13'],3)
    assert len(report['rows'])==5 and not report['errors']
    batch(sorted(jobs,key=lambda k:-len(jobs[k][0]['rows'])),5)
    report['finished']=len(report['rows'])==len(jobs)==124 and not report['errors']
    save(name,report)
    assert report['finished']

if __name__=='__main__':
    directory=Path.cwd()
    guardrails(directory,env(directory))
