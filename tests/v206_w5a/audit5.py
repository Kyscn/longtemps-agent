"""R4 first attempts only. A missing observation never counts as a pass."""
from base import *

COLD=('dsh_host_matrix','concurrency_scale_real','foreground','recall_real_ollama')
RACES=[p+'_'+m for p in ('same','dual') for m in ('revoke','reauth','space')]
MEDIUM=['DISABLE','SILENT_SCOPE','TOMBSTONE_DELETE','forget_entity','same_load','dual_load']
HOST='resumeConfigured recovery_syncOff recovery_privacy recovery_autoOff recovery_denied syncOff flush manual restart failedRPC resume onlyLedger silent tombstone delete startupBackoff'.split()
CAP=('raw','annotated')
PASS='PASS_WITH_APPROVED_G2_G5_BOUNDARIES'

def manifest():
    files={ROOT/n for n in git('ls-files','-z','--cached','--others','--exclude-standard').split('\0') if n}
    files.update(HERE.rglob('*'))
    return {p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in sorted(files)
            if p.is_file() and p!=REPORTS/'sha256_manifest.json'}

def hygiene():
    clean={p:sum(1 for _ in ROOT.rglob(p)) for p in ('*.pyc','__pycache__','.cold-*','*.tgz')}
    clean['ollama']=int(run(['powershell.exe','-NoProfile','-Command',
        "(Get-Process -Name 'ollama*' -ErrorAction SilentlyContinue | Measure-Object).Count"],ROOT,os.environ.copy()).strip())
    clean['large_binaries']=sum(p.stat().st_size>2000000 and p.suffix not in ('.json','.md') for p in HERE.rglob('*') if p.is_file())
    return clean

QUALITY='8782d98ae002d8951009702586b2c69ad356d00c62d195b9ca6ea256c37c05b3'
TOTALS=dict(actual=1163,passed=1143,known=3,skipped=2,replaced=15,new=0)
GATES=tuple(f'G{i}' for i in range(9))
ROUNDS={'fast':['fast'],'full':[f'full/run{i}' for i in range(1,4)]}
RPC='invalid_input invalid_mode no_local chat private egg_fiction cancel late'.split()
FAULTS={'guard_'+s for s in 'number name lower chars end tool abort cancel overflow revoke'.split()}
INVENTORY={f'{a}_{b}_{c}' for a in ('inventory','cap600') for b in ('raw','auto','off') for c in ('exact','budget')}
DIAGNOSTICS=set('tags send http_status json_decode batch_length dimension zero_norm nonfinite model_changed normalize'.split())

def gate(d,key,state):
    current=d['gates'][key]
    assert (current,state) in {('NOT_RUN','RUNNING'),('RUNNING','PASS'),('RUNNING','HOLD')}
    d['gates'][key]=state

def green(d):
    return set(d['gates'])==set(GATES) and all(d['gates'][k]=='PASS' for k in GATES)

def categories(rows):
    suites=[v for k,v in rows.items() if k not in ('DSH','v206_w1')]
    return {k:sum(r[k] if type(r[k]) is int else len(r[k]) for r in suites) for k in TOTALS}

def details(q):
    return dict(counts={k:len(v) for k,v in q.items()},privacy=q['privacy'],
        concurrency={k:len(v) for k,v in q['concurrency'].items()},
        general=sum(map(len,q['general'].values())),
        R_miss=sorted(k for k,v in q['R'].items() if not v['ok'] or not v['native']),
        R_wrong=sorted(k for k,v in q['R'].items() if v['detail']['wrong']),
        checkpoints=sum(len(v['checks']) for v in q['P'].values()),
        unsupported={b:sum(v['paths'][b]['w0']['unsupported_exact'] for v in q['I'].values()) for b in ('600B','native')})

def regression(reg,folder):
    old=[read(p/'regression_contract.json') for p in (ARCHIVE,R2)]
    rows=reg['contract']['results']
    q=read(REPORTS/folder/'quality_input.json')
    totals=categories(rows)
    assert rows==q['regressions'] and all(reg[k]==v for k,v in details(q).items())
    assert all(categories(v['contract']['results'])==totals and v['contract']['results']==rows
               and v['quality']==QUALITY for v in old)
    assert reg['contract']['contract']==read(ROOT/'tests/v206_w1/regression_contract.json')
    assert reg['contract_sha256']==digest(reg['contract'])
    assert reg['quality']==reg['quality_input_sha256']==filehash(REPORTS/folder/'quality_input.json')==digest(q)==QUALITY
    assert reg['round_id']==folder and reg['trial_pid']==reg['pid']>0 and reg['checkout_id'].startswith('.cold-')
    assert reg['history_exit']==0 and reg['history_cpu']==EVIDENCE and reg['progress'] and reg['seconds']>0
    assert len(reg['worker_cpu'])==24 and all(worker==EVIDENCE for worker in reg['worker_cpu'])
    assert reg['annotated'] and reg['raw'] and reg['finished'] and reg['cpu']==EVIDENCE and reg['production']==snapshot()
    assert reg['general']==13 and reg['checkpoints']==48 and not reg['R_wrong'] and not any(reg['unsupported'].values())
    assert reg['counts']['S']==64 and reg['counts']['I']==144 and reg['privacy']['passed']==reg['privacy']['native']==60
    assert rows['T06']['passed']==26 and rows['T06']['skipped']==['test_linked_path_cannot_address_external_file']
    assert rows['V20']['skipped']==['test_rpc_installed_loopback_embedding']
    assert rows['DSH']['passed']==rows['DSH']['actual']==236 and rows['v206_w1']['passed']==rows['v206_w1']['actual']==23
    assert all(row['ok'] for row in rows.values()) and totals==reg['categories']==TOTALS
    return dict(ok=True,finished=True,attempted=True,quality=reg['quality'],categories=totals,
        dsh=rows['DSH']['passed'],w1=rows['v206_w1']['passed'],trial_pid=reg['pid'],
        checkout_id=reg['checkout_id'],seconds=reg['seconds'],cpu=reg['cpu'])

def cold_ok(v):
    return (v['owner']=='test' and v['cpu']==EVIDENCE and v['pid']>0 and v['digest']==MODEL_HASH
        and v['server_cpu']==dict(mask='0xfff',priority=16384)
        and v['warm']['model_space']==['ollama',MODEL+'@'+MODEL_HASH,1024,1]
        and v.get('dim')==1024 and abs(v['norm']-1)<1e-9 and v['finite'] and v['warm']['ready']
        and v['warm']['elapsed_ms']<=60000 and v['restored']==v['initial']==10061
        and not v.get('cold_failure') and v['model']==MODEL and v['sync_space']['ready']
        and [z['n'] for z in v['prewarm_steps']]==[0,1,1,8]
        and v['dimension_probe_ms']<6000 and v['first_query_ms']<3500)

def concurrency(report,timeout):
    def physical(e):
        return e['send_locked'] and not e['read_locked'] and e['sent']<=e['read_start']<=e['done']
    def overlap(r,keys):
        workers=r['workers']
        if len(workers)!=2 or len({w['pid'] for w in workers})!=2 or not all(w['events'] for w in workers):return False
        left=max(w['events'][0]['sent'] for w in workers)
        right=min(w['events'][0]['done'] for w in workers)
        return (r['overlap_ms']==(right-left)/1e6>0 and set(r['inside'])==keys and
                all(r['inside'][k] and left<=r[k]['start']<r[k]['end']<=right for k in keys))
    keys=list(RACES)
    if timeout==5.:keys+=MEDIUM[-2:]
    assert {k for k in report if k.startswith(('same_','dual_'))}==set(keys)
    return all(r['ok'] and (overlap(r,{'revoke'}) and r['unchanged']==255 and r['absent'] if k.endswith('_load')
        else overlap(r,{'read','write','revoke'}) and not r['stale_rows'])
        and r['front']['retrieval_status']=='OK' and len(r['hot_events'])==1
        and all(physical(e) and e['timeout']==timeout and e['n']==1 for e in r['hot_events'])
        and all(w['cpu']==EVIDENCE and not w['result'].get('provider_error') and w['events'] and
                all(physical(e) and e['n']<=8 and e['timeout']==60 for e in w['events']) for w in r['workers'])
        for k in keys for r in [report[k]])

def quality(d,a):
    study=read(OUT/'recall_ablation.json')
    controls=read(OUT/'arm_guardrails.json')
    rows=a['A']
    neg=study['arms']['A0']['negative']
    from recall import totals,cases,fusion
    from negatives import DIARY,QUESTIONS
    assert a['floor']==fusion.OPERATING_POINT.cosine_floor==.55
    assert set(rows)=={c['id'] for c in cases()} and study['digest']==MODEL_HASH
    scores=totals(rows)
    assert scores==a['totals'] and study['journal']['rows']==DIARY and study['journal']['questions']==QUESTIONS
    assert [r['question'] for r in neg['rows']]==QUESTIONS
    for row in neg['rows']:
        fp=bool(row['proof'] or row['context'] or any(t.rstrip('。') in (row['delivered'] or '') for t in DIARY))
        assert fp==row['false_positive'] and row['refused']==(not fp and row['evidence']=='NO_CONFIRMED_RECORD')
    assert neg['refusals']==sum(row['refused'] for row in neg['rows'])
    assert set(controls['rows'])=={f'P{i:02}' for i in range(1,61)}|{f'S{i:02}/{m}' for i in range(1,33) for m in ('on','off')}
    checks={k:v['rows']['A0'] for k,v in controls['rows'].items()}
    bad=[k for k,v in checks.items() if not v['ok'] or not v['native'] or
         (k.startswith('S') and (not v['quiet'] or v['detail']['challenge_query'] or v['detail']['challenge_exposed']))]
    fp=sum(r['false_positive'] for r in neg['rows'])
    valid=(a['finished'] and not a['guard_status'] and study['finished'] and controls['finished']
         and study['production']==controls['production']==snapshot() and not controls['errors']
         and len(checks)==124 and not bad and len(rows)==60 and set(scores)=={'600B','native'}
         and study['predeclared']=={n:read(R2/'sha256_manifest.json')['tests/v206_w5a/'+n] for n in ('negatives.py','arms.py')}
         and len(study['journal']['rows'])==512 and len(neg['rows'])==32
         and fp==neg['false_positives'] and all(r['status']=='OK' for r in neg['rows'])
         and all(rows[k][b]['refused'] and not rows[k][b]['proof'] for k in ('R45','R50') for b in scores)
         and all(v['other']==50 and not v['wrong'] and not v['foreign'] for v in scores.values()))
    strict=valid and not fp and neg['refusals']==32 and all(v['passed']>=58 and v['paraphrase']>=8 for v in scores.values())
    approved=valid and fp<=9 and all(v['passed']>=52 for v in scores.values())
    d.update(scores=scores,negative_fp=fp,guard_failures=bad,
             raw_strict_gate='PASS' if strict else 'DEFERRED_SINGLE_MODEL_BOUNDARY' if approved else 'HOLD',
             approved_boundary_gate='PASS' if approved else 'HOLD')
    return approved

def host_checks(d,h):
    matrix=[k for k in h if k.startswith('matrix')]
    faults=[k for k in h if k.startswith('guard_')]
    inventory=[k for k in h if k.startswith(('inventory_','cap600_'))]
    layers={}
    for k in inventory:
        t=h[k].get('observation',{})
        pub=t.get('public') or {}
        internal=h.get('internal',{}).get(str(t.get('fgPid')),[])
        if not internal or not pub:continue
        z=internal[-1]
        b=2 if k.endswith('exact') else 10
        exact=pub.get('state')=='ExactCount'
        valid=z['verified_bounds']==[b,b] and z['inventory_state']==pub.get('state') and set(t['proof'])==set(z['delivered_proof_ids'])
        good_box=all(m in t['boxed'] for m in pub['members']) and pub['count']==len(pub['members']) and pub['count']<=b
        supported=(exact and pub['count']==b and pub['delivery_complete'] or not exact and '至少' in t['answer']) and str(pub['count'])+'处' in t['answer'] and all(m in t['answer'] for m in pub['members'])
        layers[k]=dict(internal=valid,boxed=good_box,answer=supported,verified=z['verified_bounds'],state=pub['state'],count=pub['count'],bytes=h[k]['actualBytes'])
    rpc=h['g7_rpc_fail_closed']
    success=lambda keys:sum(bool(h.get(k,{}).get('ok')) for k in keys)
    d.update(inventory=layers,g7_rpc_fail_closed=rpc,matrix=success(matrix),faults=success(faults),
             representative=success(inventory),files=len(h['files']),provider_failures=h['provider_failures'],
             failed_cases=[k for k in HOST+matrix+faults+inventory if not h.get(k,{}).get('ok')])
    procs=list(h['processes'].values())
    g6=(h['finished'] and h['protocol'] and not h['missing'] and len(h['files'])==198
        and set(matrix)=={f'matrix{i}' for i in range(16)} and len(matrix)==success(matrix)==16 and success(HOST)==len(HOST)
        and all(v['cores']==12 and v['mask']=='0xfff' and v['priority']==16384 and v['bytecode'] and '-B' in v['flags'] for v in procs)
        and {'0','1'}<={v['query_only'] for v in procs} and not h['provider_failures'])
    g7=(h['finished'] and not h['node_exit'] and set(faults)==FAULTS and set(inventory)==INVENTORY and len(faults)==success(faults)==10
        and len(inventory)==success(inventory)==len(layers)==12
        and all(x['internal'] and x['boxed'] and x['answer'] for x in layers.values())
        and {r['case'] for r in rpc}==set(RPC) and len(rpc)==len({r['case'] for r in rpc})==8 and all(r['ok'] for r in rpc))
    return g6,g7

def capacity(d,out,name):
    rows=d.setdefault('capacity',{})[name]={}
    for k in CAP:
        r=out[k]
        rows[k]={field:r.get(field) for field in ('revoke','metrics','unchanged','reencoded','correct','within_350ms','ok')}
    return out['finished'] and all(out[k]['ok'] and out[k]['correct'] and out[k]['unchanged']==9999
            and out[k]['revoke']['ms']==(out[k]['revoke']['end']-out[k]['revoke']['start'])/1e6>0
            and out[k]['absent'] and out[k]['sync']['published']==10000 and out[k]['bytes']==81920000
            and out[k]['resync']['passage_embed_calls']==0 and out[k]['reencoded']==0 and out[k]['storage'][0]['page_size']==65536
            and (name=='regular' or out[k]['revoke']['ms']<=350) for k in CAP)
