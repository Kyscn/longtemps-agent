"""Unmodified DSH event replay. Score only after delivery. C replays cached HTTP results offline."""
from base import *
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor
from persona_memory.ledger.index_pipeline import QueryPlan
from persona_memory.ledger import fusion
from dataclasses import replace
BENCH=ROOT/'tests/v206_bench'
sys.path.insert(0,str(BENCH))
import scorer
def cases():
    data=read(BENCH/'reports/dataset.json')
    manifest=read(BENCH/'reports/dataset_manifest.json')
    assert manifest['corpus']==scorer.digest([c['rows'] for c in data])
    assert manifest['gold']==scorer.digest([c['gold'] for c in data])
    assert sha((BENCH/'scorer.py').read_bytes())==manifest['files']['scorer.py']
    return [c for c in data if c['id'][0]=='R']
class Instruction(LedgerEncoder):
    def accept(self,batch,*,space=None,passage=True):
        if not passage:batch=tuple(QUERY_INSTRUCTION+q for q in batch)
        return super().accept(batch,space=space,passage=passage)
def distribution(s,plan,c):
    ids=scorer.source_ids(c,c['gold']['sources'])
    rows=[]
    with s.store.ledger_index.connection(write=False) as conn:
        docs=conn.execute('select turn_id,span_id,norm_vec_blob from indexed_spans join span_vectors using(role,span_id)').fetchall()
    for turn,sid,blob in docs:
        assert len(blob)==8192
        vec=struct.unpack('<1024d',blob)
        assert abs(math.hypot(*vec)-1)<1e-8
        value=max((sum(x*y for x,y in zip(q,vec)) for q in plan.get('queries',{}).values()),default=None)
        valid=any(turn==x or turn.startswith(x+'/') for x in ids)
        eligible=sid in plan.get('eligible',())
        reason='filtered_by_frame' if not eligible else 'no_query' if value is None else 'below_floor' if value<fusion.OPERATING_POINT.cosine_floor else 'above_floor'
        rows.append([turn,sid,valid,value,reason])
    rows.sort(key=lambda r:-(r[3] or 0))
    best=[next((r[3] for r in rows if r[2]==flag),None) for flag in [True,False]]
    return dict(cosines=rows,best=best,margin=best[0]-best[1] if None not in best else None)
def replay(node,root,c,arm,cache):
    rows=c['rows']
    started=now()
    def send(x):
        node.stdin.write(json.dumps(x,ensure_ascii=False)+'\n')
        node.stdin.flush()
    send(dict(rows=rows,mode=True))
    at=rows[0]['at']
    clock=lambda:datetime.fromtimestamp(at,timezone.utc)
    obs={}
    jobs=[]
    history=[]
    with tempfile.TemporaryDirectory(dir=root) as d,contextlib.ExitStack() as stack:
        def service():return stack.enter_context(Service(Path(d)/'main.db',Path(d)/'roles',clock=clock))
        s=service()
        bg=service() if arm=='burst' else s
        pool=stack.enter_context(ThreadPoolExecutor(1))
        if arm=='B':s.store.embedder=Instruction(s.embedding)
        original=QueryPlan.compute
        def compute(plan):
            original(plan)
            obs.update(queries=plan.queries,eligible=list(plan.cached),trace=plan.trace)
        stack.enter_context(patch.object(QueryPlan,'compute',compute))
        sender,reader=LocalEmbedding._send,LocalEmbedding._read
        sent=[]
        def start(path,body,timeout):
            key=(path,tuple(body['input'] if body else []))
            if body and threading.current_thread()==threading.main_thread():sent.append(body['input'])
            if arm=='C' or (arm!='A0' and key in cache):return Cached(key)
            conn=sender(path,body,timeout)
            conn.key=key
            return conn
        class Cached:
            def __init__(self,key):self.key=key
            def close(self):pass
        def finish(conn):
            if isinstance(conn,Cached):return cache[conn.key]
            data=reader(conn)
            cache[conn.key]=data
            return data
        stack.enter_context(patch.object(LocalEmbedding,'_send',staticmethod(start)))
        stack.enter_context(patch.object(LocalEmbedding,'_read',staticmethod(finish)))
        for line in node.stdout:
            msg=json.loads(line)
            if 'start' in msg:
                n=msg['start']
                at=rows[n-1]['at']
                t=dict(calls=[])
                if n==len(rows) and arm!='burst':
                    status=LedgerStore.from_store(s.store).sync_index('role-a',s.store.embedder,s.embedding.space,batch_size=16)
                    assert status['index_freshness']=='FRESH' and status['provider_status']=='HEALTHY',status
                    history=status['vector_coverage']
            elif 'rpc' in msg:
                req=msg['rpc']
                method=req['method']
                if method=='ledger.prepare_cue':
                    assert not req['payload'].get('force_recall') and not set(req['payload'])&{'topic','slot_key','gold','claims'}
                final=method=='ledger.prepare_cue' and n==len(rows)
                req=dict(type='request',contract='1.0',request_id='real',**req)
                if final:
                    sent.clear()
                    obs.clear()
                    q0=now()
                if arm=='burst' and method=='ledger.sync_index':
                    jobs.append(pool.submit(bg.handle,req))
                    res={'ok':True,'result':{'queued':True}}
                else:res=s.handle(req)
                if final:
                    ms=(now()-q0)/1e6
                    query=list(sent)
                    diag=distribution(s,obs,c)
                t['calls'].append(dict(**req,response=res))
                send(res)
            elif 'end' in msg:t.update(msg['end'])
            elif 'done' in msg:break
            else:raise RuntimeError(msg)
        else:raise EOFError(node.poll())
        cue=scorer.result(t,'ledger.prepare_cue')
        trace=obs.get('trace',{})
        detail={k:scorer.recall(c,t,b) for k,b in [('600B',600),('native',None)]}
        ids=scorer.source_ids(c,c['gold']['sources'])
        foreign=[p for p in cue.get('proof_ids',[]) if not any(p==x or p.startswith(x+'/') for x in ids)]
        return dict(**detail,**diag,foreign=foreign,ms=ms,gate=scorer.result(t,'ledger.privacy').get('recall_gate',{}).get('intent'),
            sent=query,history=history,ranking=trace.get('ranking',[]),weak=trace.get('weak_pool'),semantic=trace.get('channels',{}).get('semantic',{}),
            delivered=scorer.materials(t),total_ms=(now()-started)/1e6,queue_errors=sum(not j.result()['ok'] for j in jobs),
            **{k:cue.get(k) for k in ('index_freshness','provider_status','vector_coverage','retrieval_status','evidence_status')})
def totals(rows):
    def one(b):
        ok=[k for k,v in rows.items() if v[b]['ok']]
        semantic=sum('R11'<=k<='R20' for k in ok)
        return dict(passed=len(ok),paraphrase=semantic,other=len(ok)-semantic,miss=[k for k in rows if k not in ok],
                    wrong=[k for k,r in rows.items() if r[b]['wrong']],foreign=[k for k,r in rows.items() if r['foreign']],
                    competing=sum(r[b]['competing'] for r in rows.values()))
    return {b:one(b) for b in ['600B','native']}
def recall(root,e,report,filename,limit=60):
    assert fusion.OPERATING_POINT.cosine_floor==.55
    data=cases()[:limit]
    report.update(columns=['turn','span','gold_turn','cosine_descending','filter'],floor=.55,
                  C_method='A raw HTTP cache only, replay all host turns, change fusion floor only',totals={},C={})
    cache={}
    with subprocess.Popen(['node','tests/v206_bench/host.mjs'],cwd=root,env=e,stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding='utf8',bufsize=1) as node:
        try:
            for arm,floor in [('A',.55),('B',.55),('burst',.55),*[('C',v) for v in (.35,.4,.45,.5,.55,.6,.65)]]:
                rows={}
                key=arm+str(floor) if arm=='C' else arm
                if arm=='C':report['C'][str(floor)]=rows
                else:report[key]=rows
                with patch.object(fusion,'OPERATING_POINT',replace(fusion.OPERATING_POINT,cosine_floor=floor)):
                    for c in data:
                        row=replay(node,root,c,arm,cache)
                        rows[c['id']]=row if arm!='C' else {k:row[k] for k in ('600B','native','foreign')}
                        if len(rows)%10==0:
                            print(key,len(rows),flush=True)
                            save(filename,report)
                report['totals'][key]=totals(rows)
                print(key,report['totals'][key],flush=True)
                save(filename,report)
        finally:
            node.stdin.close()
            node.wait(20)
if __name__=='__main__':
    out={'server':{}}
    name='recall_probe.json'
    try:
        with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as d:
            root=Path(d)
            e=checkout(root)
            with server(out['server']):recall(root,e,out,name,1)
    finally:save(name,out)
