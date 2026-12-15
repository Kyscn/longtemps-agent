"""Physical HTTP intervals use perf_counter_ns across processes. Never suspend a response."""
from base import *
from persona_memory.store.index_coordination import metrics
from persona_memory.ledger import RawSpanInput
import traceback
def helpers(root):
    global P,T
    for module in ('probes','transaction','scale','embedders'):
        sys.modules.pop(module,None)
    sys.path[:0]=[str(root/'tests/v206_w2'),str(root/'tests/v206_w4')]
    import probes as P, transaction as T
    assert Path(P.__file__).is_relative_to(root)
def ask(s):
    return P.rpc(s,'ledger.prepare_cue',text='我去过哪个果园？',recall_mode='hybrid',
                 online_query_only=True,valid_at=30000,recorded_at=30000)
def view(d):
    return {k:v for k,v in d.items() if k in ('provider_status','retrieval_status','index_freshness','vector_coverage','proof_ids',
      'query_embed_calls','passage_embed_calls','published','already_published','discarded_revoked','discarded_changed','discarded_space_changed','provider_error','provider_error_detail')}
def elapsed(fn):
    a=now()
    res=fn()
    b=now()
    return dict(start=a,end=b,ms=(b-a)/1e6),res
def fresh(s,b=16):return P.rpc(s,'ledger.sync_index',batch_size=b)
def bytes_ok(snapshot):
    return all(len(b)==8192 and abs(math.hypot(*struct.unpack('<1024d',b))-1)<1e-8 for b in snapshot.values())
def incremental(root,r):
    with Service(root/'inc.db',root/'inc') as s:
        a=LedgerStore.from_store(s.store)
        P.scale.populate(a,36)
        s.embedding.space()
        with wire(a.ledger_index) as events:
            r['cold']=view(ask(s))
            r['first']=view(fresh(s))
            before=P.snap(a)
            r['valid_8192']=bytes_ok(before)
            P.add(a,37)
            n=len(events)
            r['partial']=view(ask(s))
            r['hot_wire']=events[n:]
            r['fallback']=s.embedding.fallback_count
            r['delta']=view(fresh(s))
            after=P.snap(a)
            r['unchanged']=sum(after.get(k)==v for k,v in before.items())
            n=len(events)
            r['again']=view(fresh(s))
            r['again_calls']=len(events)-n
            n=len(events)
            deny=s.handle(dict(type='request',contract='1.0',request_id='deny',method='ledger.sync_index',
                context=dict(role_id='r',turn_id='deny',session_id='s',origin='worker',audience_context='bystander_present',local_judgment='ok'),payload={}))
            r['blocked']=deny
            r['blocked_calls']=len(events)-n
            r['wire']=events
        assert all(x['send_locked'] and not x['read_locked'] for x in events)
        assert r['cold']['index_freshness']=='COLD' and r['cold']['retrieval_status']=='DEGRADED_LEXICAL'
        for key,n,m in [('first',36,36),('partial',37,36),('delta',37,37),('again',37,37)]:
            v=r[key]
            assert v['vector_coverage']==dict(eligible=n,available=m,pending=n-m) and v['retrieval_status']=='OK' and v['provider_status']=='HEALTHY'
            assert v['index_freshness']==('FRESH' if m==n else 'PARTIAL')
        assert r['valid_8192'] and r['unchanged']==36 and len(after)==37 and r['delta']['published']==1 and r['delta']['passage_embed_calls']==1
        assert len(r['hot_wire'])==1 and r['hot_wire'][0]['n']==1 and r['hot_wire'][0]['timeout']==s.embedding.query_timeout
        assert not (r['fallback'] or r['again_calls'] or r['blocked_calls']) and deny['result']['retrieval_status']=='POLICY_BLOCKED'
def child(root,path,mode):
    helpers(root)
    with Service(path,path.parent/'roles') as s:
        s.embedding.space()
        a=LedgerStore.from_store(s.store)
        def notice(row):
            print('sent',flush=True)
            if mode=='space':s.embedding.sync_space(P.NEW)
        print('ready',flush=True)
        deadline=int(input())
        while now()<deadline:time.sleep(.00025)
        with wire(a.ledger_index,notice) as events:
            result=(a.sync_index('load',s.store.embedder,s.embedding.space,batch_size=64) if mode=='load' else fresh(s,64))
        print(json.dumps(dict(pid=os.getpid(),cpu=EVIDENCE,events=events,result=view(result))),flush=True)
def launch(stack,root,e,path,mode):
    p=stack.enter_context(subprocess.Popen([sys.executable,'-B',HERE/'stress.py',root,path,mode],cwd=root,env=e,
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding='utf8'))
    assert p.stdout.readline().strip()=='ready'
    return p
def begin(children):
    deadline=now()+50_000_000
    for p in children:
        p.stdin.write(str(deadline)+'\n')
        p.stdin.flush()
    for p in children:assert p.stdout.readline().strip()=='sent'
def end(p):
    tail=p.stdout.read().splitlines()
    assert not p.wait(90)
    return json.loads(tail[-1])
def bulk(a,start,stop,role='r'):
    # A single sentence per ticket, long enough for a foreground transaction to overlap.
    for i in range(start,stop):
        text=f'第{i}本册子放在橱柜'+('沿着街灯走向展厅看过那张描绘河谷风景的画'*3)+'。'
        a.ingest_span(role,RawSpanInput(str(i),'s',text,i,'bulk'+str(i)),**P.OPEN)
def race(root,e,d,r,dual,action,large=False):
    with contextlib.ExitStack() as stack:
        owners=[]
        paths=[]
        for j in range(1+dual):
            path=d/f's{j}.db'
            s=stack.enter_context(Service(path,d/'roles'))
            a=LedgerStore.from_store(s.store)
            P.scale.populate(a,256 if large else 12)
            with wire(a.ledger_index) as init:
                warm=fresh(s,16)
            r.setdefault('initial',[]).append(dict(sync=view(warm),batches=[v['n'] for v in init if v['send_locked']]))
            assert warm['published']==(256 if large else 12)
            if large:
                before=P.snap(a)
                assert len(before)==256
                assert bytes_ok(before)
                bulk(a,1,33,'load')
            else:bulk(a,13,45)
            owners.append((s,a))
            paths.append(path)
        s,a=owners[0]
        children=[launch(stack,root,e,p,'load' if large else action) for p in (paths if dual else paths*2)]
        begin(children)
        if large:
            r['revoke'],_=elapsed(lambda:P.decide(a,'256'))
        else:
            r['read'],_=elapsed(lambda:P.rpc(s,'ledger.privacy',text='今天呢'))
            r['write'],_=elapsed(lambda:P.add(a,45))
            r['revoke'],_=elapsed(lambda:P.decide(a,'13'))
            if action=='reauth':r['restore'],_=elapsed(lambda:a.revoke_decision('r',1,20002,op_id='again'))
        with wire(a.ledger_index) as events:
            r['hot'],cue=elapsed(lambda:ask(s))
        r['front']=view(cue)
        r['hot_events']=events
        r['workers']=[end(p) for p in children]
        w=[x['events'][0] for x in r['workers']]
        left=max(x['sent'] for x in w)
        right=min(x['done'] for x in w)
        r['overlap_ms']=(right-left)/1e6
        r['inside']={k:left<=r[k]['start']<r[k]['end']<=right for k in ('read','write','revoke') if k in r}
        after=P.snap(a)
        if large:
            r['unchanged']=sum(after.get(k)==v for k,v in before.items())
            r['resync']=view(fresh(s))
            r['absent']=all(k[0]!='256' for k in after) and P.snap(a)==after
            assert r['absent'] and len(after)==r['unchanged']==255 and not r['resync']['passage_embed_calls']
        else:
            r['stale_rows']=[k for k in after if k[0]=='13' or action=='space' and int(k[0])>12]
            assert not r['stale_rows']
            res=r['workers'][0]['result']
            assert (res['discarded_space_changed'] if action=='space' else res['discarded_revoked']+res['discarded_changed'])>0
        assert all(x['send_locked'] and not x['read_locked'] for x in w)
        assert right>left and all(r['inside'].values())
        assert all(r[k]['ms']<1500 for k in r['inside']) and r['hot']['ms']<4000 and cue['retrieval_status']=='OK'
        assert all(not x['result'].get('provider_error') for x in r['workers'])
def medium(d,r,action):
    with Service(d/'main.db',d/'roles') as s:
        a=LedgerStore.from_store(s.store)
        P.scale.populate(a,99)
        P.add(a,100,P.MARK+'在书柜。')
        r['initial']=view(fresh(s))
        before=P.snap(a)
        def revoke():
            if action=='forget_entity':return a.forget_entity('r','桦木',aliases=[P.MARK],created_at=20100,op_id='entity')
            return P.decide(a,'100',action,scope_rule=dict(v=2,target_topic=P.MARK,forbidden_terms=[P.MARK]) if action=='SILENT_SCOPE' else None)
        with wire(a.ledger_index) as events:
            r['revoke'],_=elapsed(revoke)
            after=P.snap(a)
            r['front']=view(ask(s))
            r['resync']=view(fresh(s))
            r['wire']=events
        r.update(unchanged=sum(after.get(k)==v for k,v in before.items()),valid=bytes_ok(before))
        r['absent']=all(k[0]!='100' for k in after) and P.snap(a)==after
        assert r['absent']
        if action in ('TOMBSTONE_DELETE','forget_entity'):
            P.clean(d/'main.db')
            r['physical_residue']=0
        assert r['valid'] and len(before)==100 and len(after)==r['unchanged']==99 and r['front']['retrieval_status']=='OK'
        assert not r['resync']['passage_embed_calls'] and sum(x['n'] for x in events)<=1
class Synthetic:
    model_space='synthetic-w5a-1024-shake256-v1'
    total=0
    def __call__(self,texts):
        self.total+=len(texts)
        for text in texts:
            raw=struct.unpack('1024b',hashlib.shake_256(text.encode()).digest(1024))
            n=math.hypot(*raw)
            yield [x/n for x in raw]
@contextlib.contextmanager
def storage_probe(a,r):
    import sqlite3
    path=Path(a.ledger_index.path)
    wal=Path(str(path)+'-wal')
    original=sqlite3.connect
    def record(c,phase):
        stats=dict(wal_bytes=wal.stat().st_size if wal.exists() else 0)
        if c:
            for key in ('page_size','page_count','cache_size','wal_autocheckpoint','secure_delete','synchronous','journal_mode'):
                stats[key]=c.execute('PRAGMA '+key).fetchone()[0]
            assert stats['secure_delete']==1 and stats['synchronous']>=2
        r.setdefault('storage',[]).append(dict(phase=phase,**stats))
    class Diagnostic(sqlite3.Connection):
        def commit(self):
            record(self,'pre_commit')
            super().commit()
            record(self,'post_commit')
        def close(self):
            super().close()
            record(None,'closed')
    def connect(file,*args,**kw):
        if file==path:kw['factory']=Diagnostic
        return original(file,*args,**kw)
    with a.ledger_index.connection() as c:record(c,'before')
    with patch.object(sqlite3,'connect',connect):
        yield
    record(None,'after')

def capacity(d,r,annotated):
    path=d/'main.db'
    with LedgerStore(path) as a,LedgerStore(path) as b:
        P.scale.populate(a,10000)
        if annotated:T.seed(a.store,10000)
        enc=Synthetic()
        r['space']=enc.model_space
        r['sync']=view(a.sync_index('r',enc,enc.model_space,batch_size=256))
        before=P.snap(a)
        r['bytes']=sum(map(len,before.values()))
        assert len(before)==enc.total==10000 and bytes_ok(before)
        if annotated:
            with a.ledger_index.send_gate.hold(),patch.object(a.ledger_index,'renew_annotations',wraps=a.ledger_index.renew_annotations) as renew:
                a.store.commit(T.C,dict(op_id='bulk',expected_epoch=1,changes=[],annotation_request=dict(job_id='extract')))
            r['renewals']=renew.call_count
            r['annotated']=a.store._db.execute('select count(distinct turn_id) from v2_bitemporal_events').fetchone()[0]
            assert r['renewals']==1 and r['annotated']==10000 and P.snap(b)==before and enc.total==10000
        diag=P.stats()
        with storage_probe(b,r),metrics(diag):r['revoke'],_=elapsed(lambda:P.decide(b,'10000'))
        r['metrics']=diag
        diag['scan_excluding_certificate_ms']=diag['authorization_scan_ms']-diag['certificate_update_ms']
        after=P.snap(a)
        r['unchanged']=sum(after.get(k)==v for k,v in before.items())
        r['resync']=view(P.sync(a,enc))
        r['reencoded']=enc.total-10000
        r['wal_note']='checkpoint_ms is in-transaction instrumentation; explicit TRUNCATE timed separately after measurement'
        for loc in (path,Path(a.ledger_index.path)):
            import sqlite3
            with contextlib.closing(sqlite3.connect(loc)) as conn:
                r[loc.name+'_checkpoint']=elapsed(lambda:conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone())
        r['absent']=all(k[0]!='10000' for k in after) and P.snap(a)==after
        r['within_350ms']=r['revoke']['ms']<=350
        assert r['absent'] and r['unchanged']==len(after)==9999 and not r['reencoded']
        assert not r['resync']['passage_embed_calls'] and 'side_commit_ms' in diag
def stress(root,e,out,name):
    helpers(root)
    def task(key,fn,*args):
        r=out[key]={}
        try:
            with tempfile.TemporaryDirectory(dir=root) as d:fn(Path(d),r,*args)
            r['ok']=True
        except Exception:
            r.update(ok=False,exception=[f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(sys.exc_info()[2])])
        print(key,r.get('ok'),r.get('overlap_ms'),r.get('revoke'),r.get('exception',''),flush=True)
        save(name,out)
    task('incremental',incremental)
    for action in ('DISABLE','SILENT_SCOPE','TOMBSTONE_DELETE','forget_entity'):task(action,medium,action)
    for dual in (False,True):
        for mode in ['revoke','reauth','space','load']:
            task(('dual_' if dual else 'same_')+mode,lambda d,r:race(root,e,d,r,dual,mode,mode=='load'))

if __name__=='__main__':child(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3])

def synthetic(root,out,name):
    helpers(root)
    for key in ('raw','annotated'):
        r=out[key]={}
        try:
            with tempfile.TemporaryDirectory(dir=root) as d:capacity(Path(d),r,key=='annotated')
            r['correct']=True
            r['ok']=name=='capacity.json' or r['within_350ms']
        except Exception:
            r.update(ok=False,exception=[f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(sys.exc_info()[2])])
        print(name,key,r.get('ok'),r.get('revoke'),flush=True)
        save(name,out)

@contextlib.contextmanager
def online():
    key='PERSONA_MEMORY_ONLINE_QUERY_ONLY'
    original=os.environ.get(key)
    os.environ[key]='1'
    try:yield
    finally:
        if original is None:os.environ.pop(key,None)
        else:os.environ[key]=original

def foreground(root,e,out,name):
    """Additional measurement with the DSH foreground default. Keep every trial."""
    helpers(root)
    out['query_only']=True
    with online():
        for dual in (False,True):
            for mode in ('revoke','reauth','space'):
                k=('dual_' if dual else 'same_')+mode
                r=out[k]={}
                try:
                    with tempfile.TemporaryDirectory(dir=root) as d:
                        race(root,e,Path(d),r,dual,mode)
                    assert any(v['n']==1 and v['timeout']==3.5 for v in r['hot_events'])
                    r['ok']=True
                except Exception:r.update(ok=False,exception=[f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(sys.exc_info()[2])])
                print(k,r['ok'],r.get('hot',{}).get('ms'),flush=True)
                save(name,out)
