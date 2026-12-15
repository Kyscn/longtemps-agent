"""Control for observer interference. Rebuild identical packages, hold the case constant."""
from base import *
from package import host
assert sys.argv[1:]==['--fast']
boundary()
name='host_cause_corrected.json'
assert not (OUT/name).exists()
out=dict(server={},production=snapshot(),finished=False)
try:
    with server(out['server']):
        for mode in ('plain','observed','plain_again'):
            with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as d:
                root=Path(d)
                e=checkout(root)
                e['W5_FILTER']='cap600_auto_exact'
                log=root/'diagnostic'
                log.mkdir()
                if mode=='observed':e.update(W5_ERROR_LOG=str(log),W5_CAUSE=str(log))
                row=out[mode]={}
                host(root,e,row,'host_cause_corrected_'+mode+'.json')
                row['causes']=[json.loads(x) for p in log.iterdir() for x in p.read_text('utf8').splitlines()]
                assert row['files']==read(OUT/'dsh_host_matrix.json')['files']
                print(mode,row['cap600_auto_exact']['ok'],row['causes'],flush=True)
                save(name,out)
    out['finished']=True
finally:
    save(name,out)
    boundary()
