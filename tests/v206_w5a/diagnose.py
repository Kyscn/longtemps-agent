"""Bounded diagnostic after incomplete initial index publication. Never replace gate observations."""
from base import *
from persona_memory.ledger.index_pipeline import Pipeline
import http.client,traceback
import stress
assert sys.argv[1:]==['--fast']
boundary()
name='publication_diagnostic.json'
assert not (OUT/name).exists()
out=dict(production=snapshot(),server={},finished=False,diagnostic_only=True,cpu=EVIDENCE)
fail=Pipeline.fail
response=http.client.HTTPConnection.getresponse
decode=LocalEmbedding._decode
def failure(self,error):
    record['provider_errors'].append(dict(kind=type(error).__name__,message=str(error)[:160],
        frames=[(Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(error.__traceback__)]))
    return fail(self,error)
def status(self):
    res=response(self)
    record['status'].append(res.status)
    return res
def inspect(self,texts,result,revision,generation):
    vectors=result.get('embeddings',[])
    obs=dict(expected=len(texts),received=len(vectors),dimensions=sorted({len(v) for v in vectors}),
             invalid=[i for i,v in enumerate(vectors) if not math.isfinite(math.hypot(*v)) or not math.hypot(*v)])
    record['decode'].append(obs)
    return decode(self,texts,result,revision,generation)
try:
    with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as tmp:
        root=Path(tmp)
        e=checkout(root)
        stress.helpers(root)
        with server(out['server']):
            with patch.object(Pipeline,'fail',failure),patch.object(LocalEmbedding,'_decode',inspect), \
                 patch.object(http.client.HTTPConnection,'getresponse',status):
                for i in (1,2):
                    for case in ('DISABLE','dual_load'):
                        record=out[f'{case}_{i}']=dict(status=[],decode=[],provider_errors=[])
                        try:
                            with tempfile.TemporaryDirectory(dir=root) as d:
                                if case=='DISABLE':stress.medium(Path(d),record,case)
                                else:stress.race(root,e,Path(d),record,True,'load',True)
                            record['ok']=True
                        except Exception:
                            record.update(exception=traceback.format_exc(),ok=False)
                        print(i,case,record['ok'],record['provider_errors'],flush=True)
                        save(name,out)
            from package import host
            for i in (1,2):
                with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as fresh:
                    path=Path(fresh)
                    settings=checkout(path)
                    log=path/'provider'
                    log.mkdir()
                    settings.update(W5_ERROR_LOG=str(log),W5_FILTER='cap600_auto_exact')
                    report=dict(production=snapshot(),diagnostic_only=True)
                    host(path,settings,report,f'host_diagnostic_{i}.json')
                    report['errors']=[json.loads(line) for p in log.iterdir() for line in p.read_text('utf8').splitlines()]
                    save(f'host_diagnostic_{i}.json',report)
                    out.setdefault('inventory_checks',[]).append(dict(ok=report['cap600_auto_exact']['ok'],errors=report['errors']))
                    print('host',i,out['inventory_checks'][-1],flush=True)
    out['finished']=True
finally:
    save(name,out)
    boundary()
