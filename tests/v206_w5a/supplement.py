"""Complete cosine data for timed-out requests. Never replace the observed baseline."""
from base import *
def fill(root,e,out,name):
    import recall as r
    prior=read(OUT/('full_recall_real_ollama.json' if name.startswith('full_') else 'recall_real_ollama.json'))
    assert prior['server']['digest']==out['server']['digest']
    fixes={}
    rows=prior['A']
    missing=[c for c in r.cases() if rows[c['id']]['sent'] and rows[c['id']]['best']==[None,None]]
    if missing:
        with subprocess.Popen(['node','tests/v206_bench/host.mjs'],cwd=root,env=e,stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding='utf8',bufsize=1) as node:
            try:
                for c in missing:
                    cache={}
                    key=c['id']
                    t=fixes[key]={}
                    for attempt in range(2):
                        t['repeat'+str(attempt+1)]=obs=r.replay(node,root,c,'A',cache)
                        if obs['best']!=[None,None]:break
                    assert obs['sent']==rows[key]['sent'] and obs['best']!=[None,None]
                    t['C']={}
                    for floor in prior['C']:
                        with patch.object(r.fusion,'OPERATING_POINT',r.replace(r.fusion.OPERATING_POINT,cosine_floor=float(floor))):
                            row=r.replay(node,root,c,'C',cache)
                            t['C'][floor]={k:row[k] for k in ('600B','native','foreign')}
            finally:
                node.stdin.close()
                node.wait(15)
    out['diagnostic_only']=fixes
    out['completed_C']={k:r.totals({**v,**{p:d['C'][k] for p,d in fixes.items()}}) for k,v in prior['C'].items()}
    save(name,out)
