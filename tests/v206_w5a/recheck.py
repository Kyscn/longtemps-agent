"""Fresh isolated measurements following the prewarm discovery race repair."""
from base import *
import traceback
assert sys.argv[1]=='--fast'
boundary()
for phase in sys.argv[2:]:
    name='recheck_'+phase+'.json'
    assert not (OUT/name).exists()
    out=dict(base=BASE,production=snapshot(),host_sha256=host_hash(),finished=False,checkpoint=name,section=phase,cpu=EVIDENCE)
    try:
        with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as d:
            root=Path(d)
            e=checkout(root)
            if phase=='offline':
                from history import regression
                regression(root,e,out,False)
            elif phase=='race':
                from resource_limit import isolated
                out['result']=run([sys.executable,'-B','-m','unittest','discover','-s','tests/v205_w2','-v'],root,isolated(root))
            elif phase in ('host','foreground','scale','recall'):
                out['server']={}
                with server(out['server']):
                    if phase=='host':
                        from package import host
                        host(root,e,out,name)
                    elif phase=='recall':
                        from recall import replay,cases,totals
                        out.update(A={},floor=.55,totals={})
                        with subprocess.Popen(['node','tests/v206_bench/host.mjs'],cwd=root,env=e,stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE,encoding='utf8',bufsize=1) as node:
                            try:
                                for c in cases():
                                    out['A'][c['id']]=replay(node,root,c,'A0',{})
                                    if len(out['A'])%10==0:save(name,out)
                            finally:
                                node.stdin.close()
                                node.wait(20)
                        out['totals']['A']=totals(out['A'])
                    else:
                        from stress import foreground,stress
                        (foreground if phase=='foreground' else stress)(root,e,out,name)
            else:raise ValueError(phase)
        out['finished']=True
    except Exception:
        out['exception']=traceback.format_exc()
        print(out['exception'],flush=True)
    finally:
        save(name,out)
        boundary()
    print(phase,out['finished'],flush=True)
