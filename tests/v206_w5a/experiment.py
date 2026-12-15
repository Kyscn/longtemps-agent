"""Live negative controls first, then frozen host and scorer. Only exact HTTP repeats share results."""
from base import *
from negatives import DIARY,QUESTIONS
ARMS=('A0',)
from persona_memory.ledger import RawSpanInput
from persona_memory.ledger.index_pipeline import QueryPlan
from persona_memory.ledger import fusion

def negatives(root,out):
    from stress import helpers
    helpers(root)
    from stress import P
    with Service(root/'negative.db',root/'neg_roles') as s:
        ledger=LedgerStore.from_store(s.store)
        for n,text in enumerate(DIARY,1):
            ledger.ingest_span('r',RawSpanInput(str(n),'diary',text,n,'note'+str(n)),**P.OPEN)
        status=P.rpc(s,'ledger.sync_index',batch_size=64)
        docs=P.snap(ledger)
        assert status['published']==len(docs)==512
        out['journal']=dict(rows=DIARY,questions=QUESTIONS,coverage=status['vector_coverage'],
            columns=['turn','cosine_descending'],definition='Any proof or context ID, or any journal sentence delivered, is a false positive. A refusal must explicitly report NO_CONFIRMED_RECORD.')
        vectors=[(turn,struct.unpack('<1024d',v)) for (turn,_),v in docs.items()]
        original=QueryPlan.compute
        def observe(plan):
            original(plan)
            obs.update(q=list(plan.queries.values()),trace=plan.trace)
        for key in ARMS:
            rows=[]
            with patch.object(QueryPlan,'compute',observe):
                for q in QUESTIONS:
                    obs={}
                    start=now()
                    v=P.rpc(s,'ledger.prepare_cue',text=q,recall_mode='hybrid',online_query_only=True,
                            valid_at=30000,recorded_at=30000)
                    t=(now()-start)/1e6
                    trace=obs.get('trace',{})
                    scores=sorted([(turn,max(sum(x*y for x,y in zip(z,vec)) for z in obs['q']))
                                   for turn,vec in vectors],key=lambda p:-p[1]) if obs.get('q') else []
                    proof=v.get('proof_ids',[])
                    ctx=v.get('context_ids',[])
                    fp=bool(proof or ctx or any(txt.rstrip('。') in v.get('text','') for txt in DIARY))
                    rows.append(dict(question=q,ms=t,cosines=scores,ranking=trace.get('ranking',[]),
                        weak=trace.get('weak_pool'),proof=proof,context=ctx,delivered=v.get('text'),status=v.get('retrieval_status'),
                        evidence=v.get('evidence_status'),false_positive=fp,refused=not fp and v.get('evidence_status')=='NO_CONFIRMED_RECORD'))
            fp=sum(r['false_positive'] for r in rows)
            refusals=sum(r['refused'] for r in rows)
            out['arms'][key]['negative']=dict(rows=rows,false_positives=fp,refusals=refusals,
                false_positive_rate=fp/len(rows),refusal_rate=refusals/len(rows),scored=sum(bool(r['cosines']) for r in rows))
            print('negative',key,fp,refusals,flush=True)
            save('recall_ablation.json',out)

def evaluate(root,e,report,filename):
    assert fusion.OPERATING_POINT.cosine_floor==.55
    name='recall_ablation.json'
    out=dict(base=BASE,production=snapshot(),digest=report['server']['digest'],arms={'A0':{}},
             predeclared={n:sha((HERE/n).read_bytes()) for n in ('negatives.py','arms.py')},
             method='Fixed production A0 only. No alternate prefix, rank or threshold.',finished=False)
    negatives(root,out)
    from recall import cases,replay,totals
    data=cases()
    report.update(floor=.55,A={})
    with subprocess.Popen([sys.executable,'-B',HERE/'guards.py'],cwd=root,env=e) as guard, \
         subprocess.Popen(['node','tests/v206_bench/host.mjs'],cwd=root,env=e,stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,encoding='utf8',bufsize=1) as node:
        try:
            for c in data:
                report['A'][c['id']]=replay(node,root,c,'A0',{})
                if len(report['A'])%5==0:
                    print('R',len(report['A']),flush=True)
                    save(filename,report)
        finally:
            node.stdin.close()
            assert node.wait(20)==0
        report['guard_status']=guard.wait()
    report['totals']=totals(report['A'])
    out['finished']=True
    save(name,out)
