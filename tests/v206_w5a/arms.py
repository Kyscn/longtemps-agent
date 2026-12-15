"""Predeclared query-only arms. No corpus, task identifiers, gold or benchmark imports."""
import math
import statistics
from contextlib import contextmanager
from unittest.mock import patch
from persona_memory.retrieval.local_embedding import LedgerEncoder, QUERY_INSTRUCTION
from persona_memory.ledger import fusion

PREFIX={'A0':'','A1':'Instruct: Given a personal question, retrieve passages that contain relevant evidence for answering it.\nQuery: ',
        'A2':QUERY_INSTRUCTION}
ARMS=tuple(PREFIX)+tuple(k+'+B' for k in PREFIX)
RULE=dict(strong=.55,weak=.40,min_margin=.10,robust_sigma=2.,speaker='user')
RANK=fusion.rank
ACCEPT=LedgerEncoder.accept

def weak(frame,groups,query,order,trace):
    plan=frame.vector_plan
    q=plan.queries.get(query)
    if q is None or frame.semantic_votes:return
    # Connected components under shared turn OR duplicate normalized text.
    # The margin compares independent sources, including distractors.
    parent={}
    def root(x):
        while parent.setdefault(x,x)!=x:
            parent[x]=parent[parent[x]]
            x=parent[x]
        return x
    candidates=[]
    for i,g in enumerate(groups):
        for s in g.spans:
            if s.parent:continue
            sid=fusion.span_id(s)
            v=plan.cached.get(sid)
            if v is None:continue
            key=('turn',s.turn_id)
            parent[root(('text',fusion.normalized(s.text)))]=root(key)
            candidates.append((sum(a*b for a,b in zip(v,q)),i,key,s.speaker))
    best={}
    for score,i,key,speaker in candidates:
        group=root(key)
        if group not in best or score>best[group][0]:best[group]=(score,i,speaker)
    ranked=sorted(best.values(),reverse=True)
    if len(ranked)<2:return
    top,i,speaker=ranked[0]
    scores=[s for s,_,_ in ranked]
    median=statistics.median(scores)
    mad=statistics.median(abs(s-median) for s in scores)
    gap=top-scores[1]
    row=trace['weak_pool']=dict(independent=len(scores),top=top,margin=gap,median=median,mad=mad,nominated=[])
    if (RULE['weak']<=top<RULE['strong'] and gap>=RULE['min_margin']
        and top-median>=RULE['robust_sigma']*1.4826*mad and speaker==RULE['speaker']
        and len(groups[i].sources())==1 and all(s.speaker==speaker for s in groups[i].spans)):
        row['nominated']=list(groups[i].sources())
        if i not in order:order.append(i)
        trace['ranking']=[list(groups[j].sources()) for j in order]

@contextmanager
def arm(key):
    prefix=PREFIX[key.split('+')[0]]
    def accept(self,batch,*,space=None,passage=True):
        if not passage and prefix:batch=tuple(prefix+q for q in batch)
        return ACCEPT(self,batch,space=space,passage=passage)
    def rank(frame,query,groups,*args,**kwargs):
        order,failed=RANK(frame,query,groups,*args,**kwargs)
        if not failed and key.endswith('+B'):
            weak(frame,groups,query,order,kwargs['trace'])
        return order,failed
    with patch.object(LedgerEncoder,'accept',accept),patch.object(fusion,'rank',rank):
        yield
