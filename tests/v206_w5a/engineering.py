"""Small offline invariants in addition to the end-to-end measurements."""
from base import *
from types import SimpleNamespace
from persona_memory.ledger import index_pipeline
from persona_memory.store.ledger_index import LedgerIndex
import sqlite3

def warm(mode):
    m=LocalEmbedding()
    elapsed=[0.]
    seen=[]
    def request(path,body=None,timeout=1):
        seen.append((0 if not body else len(body['input']),timeout))
        elapsed[0]+=.25
        if not body:
            if mode=='superseded':m.sync_space(['ollama',MODEL+'@new',DIM,1])
            return {'models':[dict(name=MODEL,digest='first')]}
        assert body['keep_alive']=='30m'
        if len(seen)==2:assert body['input']==['预热']
        v=[1.]+[0.]*(DIM-1)
        if len(seen)==4:
            if mode=='revision':m.sync_space(['ollama',MODEL+'@second',DIM,1])
            if mode=='zero':v[0]=0.
            if mode=='nan':v[0]=float('nan')
            if mode=='short':v.pop()
        return dict(embeddings=[v]*len(body['input']))
    with patch.object(m,'request',request),patch('time.monotonic',side_effect=lambda:elapsed[0]), \
         patch.dict(os.environ,PERSONA_MEMORY_EMBED_PREWARM_TIMEOUT='4.0'):
        result=m.prewarm(**({'timeout':.75} if mode=='budget' else {}))
    assert result['ready']==(mode=='success')
    if mode=='superseded':
        assert seen==[(0,2.)] and result['model_space']==list(m.identity) and m.prewarmed and m.provider=='ollama'
        return dict(ready=result['ready'],requests=seen,space=result['model_space'])
    if mode!='revision':assert m.prewarmed==result['ready']
    else:assert m.identity[1]==MODEL+'@second'
    assert seen==([(0,.75),(1,.5),(1,.25)] if mode=='budget' else [(0,2.),(1,3.75),(1,3.5),(8,3.25)])
    return dict(ready=result['ready'],requests=seen)

def batches():
    class Plan:
        provider='HEALTHY'
        invalid=False
        def discover(self):pass
        def update(self):pass
        def observe(self,*args):pass
        def snapshot(self):return items
        def run_batch(self,b):sent.append(b)
    items=[SimpleNamespace(text='a'*n) for n in [1]*10+[3000,2000,4500,12]]
    results={}
    for name,encoder,limit in [('native',LedgerEncoder(LocalEmbedding()),64),('small',LedgerEncoder(LocalEmbedding()),3),('offline',object(),64)]:
        sent=[]
        with LedgerStore(':memory:') as db,patch.object(index_pipeline,'Pipeline',return_value=Plan()):
            index_pipeline.sync(db,'r',encoder,'fixture',limit)
        assert sum(sent,[])==items
        results[name]=[(len(b),sum(len(x.text) for x in b)) for b in sent]
        if name=='offline':assert len(sent)==1
        else:assert all(n<=min(limit,8) and (total<=4096 or n==1) for n,total in results[name])
    return results

def existing():
    with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as tmp:
        idx=LedgerIndex(Path(tmp)/'prior.db')
        with contextlib.closing(sqlite3.connect(idx.path)) as c:
            c.execute('PRAGMA page_size=32768')
            c.execute('VACUUM')
        with idx.connection() as c:
            assert c.execute('PRAGMA page_size').fetchone()[0]==32768
        idx.close()
        return 32768

def diagnostics():
    from persona_memory.retrieval.local_embedding import diagnostic_fields, ModelChanged
    from unittest.mock import Mock
    from types import MappingProxyType
    m=LocalEmbedding()
    sample='PRIVATE_TOKEN'
    rows={}
    def check(stage,fn,cls=ValueError):
        try:fn()
        except cls as err:
            assert type(err) is cls and isinstance(err.diagnostic,MappingProxyType)
            trace={}
            index_pipeline.Pipeline.fail(SimpleNamespace(trace=trace,update=lambda:None),err)
            fields=trace['provider_error_detail']
            assert fields==err.diagnostic and fields['stage']==stage and trace['provider_error']==cls.__name__
            assert sample not in json.dumps(fields)
            rows[stage]=fields
        else:raise AssertionError(stage)
    def response(status):
        conn=Mock()
        conn.getresponse.return_value=SimpleNamespace(status=status,length=len(sample),read=lambda:sample.encode())
        m._read(conn)
    with patch.object(m,'request',return_value={'models':[]}):
        check('tags',m.space)
    with patch('http.client.HTTPConnection.request',side_effect=TimeoutError(sample)):
        check('send',lambda:m._send('/api/embed',None,1),TimeoutError)
    check('http_status',lambda:response(503))
    check('json_decode',lambda:response(200),json.JSONDecodeError)
    for stage,v in [('batch_length',[]),('dimension',[[1]]),('zero_norm',[[0]*DIM]),
                    ('nonfinite',[[float('nan')]*DIM]),('model_changed',[[1]*DIM])]:
        check(stage,lambda:m._decode([sample],{'embeddings':v},-1,0),ModelChanged if stage=='model_changed' else ValueError)
    check('normalize',lambda:index_pipeline._normalize(0,[0]))
    err=ValueError(sample)
    err.diagnostic=dict(stage=sample,reason=sample,error_type=sample,vector_index=True,
                        expected_dim=sample,content_length=[sample],body=sample)
    assert not diagnostic_fields(err)
    trace={}
    index_pipeline.Pipeline.fail(SimpleNamespace(trace=trace,update=lambda:None),err)
    assert trace=={'provider_error':'ValueError'}
    with patch('time.monotonic',return_value=0):
        for seconds in (3,8,15,15):
            m._failure(err)
            assert m.retry_at==seconds and m.last_error_code=='ValueError'
    assert m.query_timeout==5 and LocalEmbedding(online_query_only=True).query_timeout==3.5 and m.passage_timeout==60
    return rows

def engineering(out):
    out.update(existing=existing(),batches=batches(),diagnostics=diagnostics(),
               warm={k:warm(k) for k in ['success','revision','budget','zero','short','nan','superseded']})
