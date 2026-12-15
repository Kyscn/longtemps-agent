"""Merge supplemental observations without changing any first-run verdict."""
from base import *
def enrich():
    def load(k):return read(OUT/(k+'.json'))
    r=load('recall_real_ollama')
    s=load('concurrency_scale_real')
    f=load('foreground')
    q=load('capacity_quiet')
    h=load('dsh_host_matrix')
    o=load('original_dsh_host_matrix')
    ctrl=load('host_control')
    oc=load('original_host_control')
    assert all(x['finished'] and x['server']['initial']==x['server']['restored']==10061 and
               x['server']['digest']==r['server']['digest'] for x in [r,s,f,h,o,ctrl,oc])
    assert h['host_sha256']==ctrl['host_sha256']==host_hash()
    assert len(r['C'])==7 and all(len(rows)==60 for rows in r['C'].values())
    r['warm_completion']=dict(original_preserved=True,diagnostic_only=s['diagnostic_only'],completed_C=s['completed_C'],
        note='Only requests with an observed send but no response were measured again. A, B and initial C stay unchanged.')
    r['interpretation']=dict(best=['max cosine of gold turn family','max cosine outside gold turn families'],
        rank='Cosines sorted descending. Turn families include child records. Frame exclusions are not eligible for voting.',
        foreign='Delivered proof outside expected turn families, counted separately from frozen scorer wrong.',
        no_query=[k for k,v in r['A'].items() if not v['sent']],
        timeout=[k for k,v in r['A'].items() if v['retrieval_status']=='DEGRADED_LEXICAL'],
        baseline='Unmodified host before repair. For each original question, use the real final call. No answer model scoring.',
        burst='Two Service instances and asynchronous sync submission, queued ack to the event driver. See unpacked flush test for native clients.',
        decision='HOLD. B did not improve the original. No retrieval edits.')
    for arm in ['A','B','burst']:
        assert len(r[arm])==60 and not any(v['queue_errors'] for v in r[arm].values())
        for v in r[arm].values():v['digest']=r['server']['digest']
    save('recall_real_ollama.json',r)
    s['quiet']={key:q[key] for key in ('raw','annotated')}
    s['fg_default']={k:v for k,v in f.items() if k.startswith(('same_','dual_'))}
    s['notes']=dict(unit='Windows perf_counter_ns. Overlap is intersection of sent..done intervals, not GPU parallelism.',
       times='Foreground Service default 5 seconds, separate DSH online environment repeat 3.5 seconds.',
       load='Two workers encode load role in same or independent files. Target role has 256 actual vectors in batches of 16.',
       lease='Space change is injected through sync_space during response. No HTTP wait is stretched by a barrier.',
       quiet='After original retrieval and offline jobs stopped. Both results retained. No timing subtractions.',
       byte_comparison='Exact bytes for matching turn and span IDs, with auth epoch and text hash verified by snap.',
       postcheck='After foreground.json was saved, git branch --show-current exited 128. Fresh process boundary verified original HEAD, 16 trees, 10061.')
    save('concurrency_scale_real.json',s)
    h['before_after']={k:dict(original=oc[k]['ok'],candidate=ctrl[k]['ok']) for k in oc.keys() & ctrl.keys()
                       if isinstance(oc[k],dict) and 'ok' in oc[k]}
    h['method']='Packaged native apply() with in-memory SDK events and deterministic text completions. No network text model. Only Python Ollama HTTP. cap600 constrains budget at cue RPC; inventory_* uses unmodified native budget.'
    h['suite_counts']={label:sum(k.startswith(prefix) and h[k].get('ok',False) for k in h) for label,prefix in
                       [('matrix','matrix'),('guard','guard_'),('600B','cap600_'),('native','inventory_')]}
    h['early_body_bytes']=sum(h[k]['early'] for k in h if k.startswith('guard_'))
    h['extra_calls']=sum(h[k]['extra'] for k in h if k.startswith('guard_'))
    assert not h['early_body_bytes'] and not h['extra_calls']
    assert all(t['closed'] for x in [h,ctrl,o,oc] for v in x.values() if isinstance(v,dict) for t in v.get('workers',[]))
    assert all(p['cores']<=12 and p['priority']==16384 and p['bytecode'] and p['utf8'] for x in [h,ctrl,o,oc] for p in x['processes'].values())
    save('dsh_host_matrix.json',h)
    reg=load('regression_contract')
    old=load('original_regression_contract')
    assert reg['finished'] and reg['host_sha256']==host_hash()
    def categories(r):
        suites=[v for k,v in r['contract']['results'].items() if k not in ('DSH','v206_w1')]
        return {key:sum(v[key] if key in ['actual','passed'] else len(v[key]) for v in suites)
                for key in ['actual','passed','known','skipped','replaced','new']}
    reg.update(categories=categories(reg),original_categories=categories(old),original_quality=old['quality'],
               classification_identical=reg['contract']['results']==old['contract']['results'])
    assert reg['classification_identical'] and reg['categories']['actual']==1163 and reg['categories']['new']==0
    save('regression_contract.json',reg)
if __name__=='__main__':enrich()
