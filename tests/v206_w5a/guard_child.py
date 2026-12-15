"""Frozen host/scorer in a disposable checkout. Broker only the actual local model I/O via stdio."""
import sys,json,time,math,hashlib
from pathlib import Path
root=Path.cwd()
sys.path[:0]=[str(root/'tests/v206_bench'),str(root/'tests/v206_w1'),str(root)]
import resource_limit,worker,runner,scorer
from paths import plans
ARMS=('A0',)
from persona_memory.ledger.index_pipeline import QueryPlan
from persona_memory.retrieval.local_embedding import LocalEmbedding
from unittest.mock import patch
assert resource_limit.EVIDENCE['mask']=='0xfff'

def request(self,path,body=None,timeout=1):
    if body:worker.vectors.append(body)
    k=json.dumps([path,body],sort_keys=True)
    if k not in cache:
        print(json.dumps(dict(request=[path,body,timeout])),flush=True)
        cache[k]=json.loads(sys.stdin.readline())
    return cache[k]

def sha(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

original=worker.rpc
compute=QueryPlan.compute
def inspect(plan):
    compute(plan)
    current.update(plan=plan)

def measure(s,req,key):
    current.clear()
    t=time.perf_counter()
    with patch.object(QueryPlan,'compute',inspect):
        result=original(s,req)
    ms=(time.perf_counter()-t)*1000
    plan=current.get('plan')
    if plan:
        v=result.get('result',{})
        scores=sorted(([sid,max(sum(x*y for x,y in zip(q,vec)) for q in plan.queries.values())]
                       for sid,vec in plan.cached.items() if plan.queries),key=lambda p:-p[1])
        diag[key].append(dict(ms=ms,cosines=scores,ranking=plan.trace.get('ranking',[]),
                         weak=plan.trace.get('weak_pool'),proof=v.get('proof_ids',[]),status=v.get('retrieval_status'),
                         text_sha=sha(v.get('text'))))
    return result,bool(plan)

def rpc(s,req):
    if req['method']!='ledger.prepare_cue':return original(s,req)
    return measure(s,req,'A0')[0]

worker.rpc=rpc
LocalEmbedding.request=request
case,path=json.loads(sys.stdin.readline())
def trial():
    if case['id'][0]=='P':return runner.trial(case)
    obs=worker.execute(plans(case,'v2')[path])
    row=scorer.judge(case,obs,'v2',path)
    row.pop('trace',None)
    row['quiet']=scorer.result(obs['turns'][-1],'ledger.privacy').get('recall_gate',{}).get('intent')=='QUIET'
    return row
cache,current={}, {}
diag={k:[] for k in ARMS}
common=trial()
rows={k:common for k in ARMS}
print(json.dumps(dict(rows=rows,diagnostic=diag,http=len(cache))),flush=True)
