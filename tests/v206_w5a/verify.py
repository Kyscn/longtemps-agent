"""Wave 5A-R4. No recovery or second attempt for a started phase."""
import os,sys,json,uuid,traceback
from pathlib import Path

def bind(args):
    if len(args)!=3 or args[0] not in ('--fast','--full') or args[1]!='--phase' or args[2] not in ('real','offline','seal'):
        raise SystemExit('required: --fast|--full --phase real|offline|seal')
    mode,phase=args[0][2:],args[2]
    path=Path(__file__).resolve().parent/'reports'/mode
    key=uuid.uuid4().hex
    if phase!='real':
        if not path.is_dir() or path.is_junction() or path.is_symlink():raise SystemExit('HOLD: missing or invalid real directory')
        key=json.loads((path/'real.started.json').read_text('utf8'))['acceptance_id']
    os.environ.update(W5_MODE=mode,W5_RUN=mode,W5_PHASE=phase,W5_ID=key)

bind(sys.argv[1:])
from evidence import *

def trial(name,folder=MODE):
    assert PHASE!='seal' and (PHASE=='offline')==(name=='regression_contract')
    path=REPORTS/folder
    if folder!=MODE:path.mkdir()
    file=path/(name+'.json')
    assert not file.exists()
    with subprocess.Popen([sys.executable,'-B',HERE/'trial.py',name],cwd=ROOT,env={**os.environ,'W5_RUN':folder}) as job:
        code=job.wait()
    x=read(file)
    assert x['trial_pid']==job.pid and code==0 and x['finished'],(folder,name,code,x.get('error'))
    return verify_trial(x,name,folder)

def activate(d,k):
    d['current']=k
    if d['gates'][k]=='NOT_RUN':gate(d,k,'RUNNING')
    assert d['gates'][k]=='RUNNING'

def require(d,k,value,complete=True):
    activate(d,k)
    if not value:
        gate(d,k,'HOLD')
        raise ValueError(k+' evidence failed')
    if complete:gate(d,k,'PASS')

def real_checks(d):
    def obtain(name):
        if PHASE=='real' and name!='capacity':return trial(name)
        return verify_trial(read(SLOT/(name+'.json')),name,MODE)
    eng=obtain('engineering')
    d['diagnostics']=eng['diagnostics']
    assert set(d['diagnostics'])==DIAGNOSTICS and all(v['stage']==k for k,v in d['diagnostics'].items())
    assert eng['existing']==32768 and eng['warm']['success']['ready']
    base32=read(R2/'baseline32.json')
    assert base32['finished'] and all(base32[k]['storage'][0]['page_size']==32768 for k in CAP)
    activate(d,'G5')
    quiet=obtain('capacity_quiet')
    assert eng['end']<quiet['start']
    require(d,'G5',capacity(d,quiet,'quiet'),False)
    last=quiet['end']
    for section in COLD:
        activate(d,'G1')
        x=obtain(section)
        assert last<x['start']
        last=x['end']
        v=d['cold'][section]=x['server']
        require(d,'G1',cold_ok(v),False)
        if section=='dsh_host_matrix':
            activate(d,'G6')
            g6,g7=host_checks(d,x)
            require(d,'G6',g6)
            require(d,'G7',g7)
        elif section=='concurrency_scale_real':
            activate(d,'G3')
            inc=x['incremental']
            require(d,'G3',inc['ok'] and inc['valid_8192'] and inc['unchanged']==36
                and inc['delta']['published']==inc['delta']['passage_embed_calls']==1
                and not (inc['fallback'] or inc['blocked_calls'] or inc['again_calls'])
                and inc['blocked']['result']['retrieval_status']=='POLICY_BLOCKED'
                and inc['wire'] and all(e['send_locked'] and not e['read_locked'] for e in inc['wire']))
            activate(d,'G4')
            d['concurrency']={'service':{k:x[k]['ok'] for k in RACES}}
            require(d,'G4',concurrency(x,5.),False)
            activate(d,'G5')
            cap=obtain('capacity')
            d['medium']={k:x[k]['ok'] for k in MEDIUM}
            regular=capacity(d,cap,'regular')
            d['overlap']={k:x['work_start']<=cap[k]['revoke']['start']<cap[k]['revoke']['end']<=x['work_end'] for k in CAP}
            require(d,'G5',regular and all(d['medium'].values()) and all(d['overlap'].values())
                and all(x[k]['valid'] and x[k]['unchanged']==99 and x[k]['absent'] and
                        not x[k]['initial'].get('provider_error') for k in MEDIUM[:4]))
        elif section=='foreground':
            activate(d,'G4')
            d['concurrency']['foreground']={k:x[k]['ok'] for k in RACES}
            require(d,'G4',concurrency(x,3.5))
        else:
            activate(d,'G2')
            require(d,'G2',quality(d,x))
    require(d,'G1',set(d['cold'])==set(COLD) and {v['digest'] for v in d['cold'].values()}=={MODEL_HASH})
    d['current']='G0'

def offline_checks(d):
    activate(d,'G8')
    for folder in ROUNDS[MODE]:
        d['round']=folder
        d['offline'][folder]=dict(attempted=True,finished=False,ok=False)
        if PHASE=='offline':trial('regression_contract',folder)
        x=verify_trial(read(REPORTS/folder/'regression_contract.json'),'regression_contract',folder)
        d['offline'][folder]=regression(x,folder)
    assert set(d['offline'])==set(ROUNDS[MODE])
    d['current']='G0'

def cross_check(d):
    activate(d,'G8')
    rounds=dict(d['offline'])
    cold=list(d['cold'].values())
    if MODE=='full':
        fast=check_fast()
        assert set(fast['offline'])=={'fast'} and set(d['offline'])=={'full/run1','full/run2','full/run3'}
        rounds.update(fast['offline'])
        cold.extend(fast['cold'].values())
        assert len(rounds)==4 and len(cold)==8
        d['fast']=read(SLOT/'real.started.json')['fast']
    assert {v['digest'] for v in cold}=={MODEL_HASH}
    assert {r['quality'] for r in rounds.values()}=={QUALITY}
    assert len({r['checkout_id'] for r in rounds.values()})==len(rounds)
    require(d,'G8',all(r['ok'] for r in rounds.values()))

def boundary_check(d,initial=False):
    audit=write_initial_boundary() if initial else verify_existing_boundary()
    inputs=input_data(audit)
    d.update(archives=audit['archives'],trees=len(audit['trees']),versions=audit['versions'],
             fields=len(audit['fields']),ddl=len(audit['ddl']),port=probe(),hygiene=hygiene())
    assert d['port']==10061 and not any(d['hygiene'].values())
    if initial:
        exclusive(SLOT/'opening.json',audit)
        exclusive(SLOT/'input_manifest.json',inputs)
    assert read(SLOT/'input_manifest.json')==inputs
    return dict(port=d['port'],hygiene=d['hygiene'],boundary=filehash(SLOT/'opening.json'),inputs=filehash(SLOT/'input_manifest.json'))

def previous():
    refs={}
    if PHASE!='real':refs['real_manifest']=phase_complete('real')
    if PHASE=='seal':refs['offline_manifest']=phase_complete('offline')
    return refs

def execute(d):
    activate(d,'G0')
    marker=identity()
    if PHASE=='real':
        SLOT.mkdir()
        if MODE=='full':
            assert manifest()==read(REPORTS/'sha256_manifest.json')
            marker['fast']=fast_proof()[1]
        exclusive(SLOT/'real.started.json',marker)
        d['opening']=boundary_check(d,True)
    else:
        keys=REAL_FILES|{'real_manifest.json'}
        if PHASE=='seal':keys|=offline_files(MODE)|{'offline_manifest.json'}
        assert set(hashes(SLOT))==keys
        if PHASE=='seal':exclusive(SLOT/'seal.started.json',marker)
        marker.update(previous())
        d['opening']=boundary_check(d)
        if PHASE=='offline':exclusive(SLOT/'offline.started.json',marker)
    if MODE=='full':check_fast()
    if PHASE in ('real','seal'):real_checks(d)
    else:
        # Keep the phase observations for failure reporting. Seal computes every gate anew.
        real=read(SLOT/'real.json')
        for k in ('cold','capacity','overlap','diagnostics','scores','negative_fp','raw_strict_gate','approved_boundary_gate','g7_rpc_fail_closed'):
            d[k]=real[k]
        for k in GATES[1:8]:require(d,k,real['gates'][k]=='PASS')
    if PHASE in ('offline','seal'):offline_checks(d)
    assert all(marker[k]==v for k,v in previous().items())
    d['closing']=boundary_check(d)
    assert d['closing']==d['opening']
    d['closing_verified']=True
    if PHASE=='seal':
        cross_check(d)
        real_boundary_ok=bool(phase_complete('real'))
        offline_boundary_ok=bool(phase_complete('offline'))
        require(d,'G0',real_boundary_ok and offline_boundary_ok and d['closing_verified']
                and all(r['dsh']==236 for r in d['offline'].values()))
        assert green(d)
        d.update(status='FAST_PASS' if MODE=='fast' else PASS,exit_code=0)
    else:
        keys=REAL_FILES if PHASE=='real' else offline_files(MODE)
        name=PHASE+'.json'
        expected=keys-{name}
        if PHASE=='offline':expected|=REAL_FILES
        assert set(hashes(SLOT))==expected
        d.update(status=PHASE.upper()+'_COMPLETE',exit_code=0)
        exclusive(SLOT/name,d)
        exclusive(SLOT/(PHASE+'_manifest.json'),hashes(SLOT,keys))
        phase_complete(PHASE)

def failure(d,error):
    d.update(status='HOLD',exit_code=1,error=type(error).__name__,reason=str(error)[:500],
        stack=[(Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(error.__traceback__)])
    k=d['current']
    if d['gates'][k]=='NOT_RUN':gate(d,k,'RUNNING')
    if d['gates'][k]=='RUNNING':gate(d,k,'HOLD')
    print(d['error'],d['reason'],d['stack'],flush=True)
    for load,name in [('quiet','capacity_quiet'),('regular','capacity')]:
        if (SLOT/(name+'.json')).is_file() and load not in d.get('capacity',{}):
            with contextlib.suppress(Exception):capacity(d,read(SLOT/(name+'.json')),load)
    for name in COLD:
        p=SLOT/(name+'.json')
        if p.is_file() and name not in d['cold']:
            with contextlib.suppress(Exception):d['cold'][name]=read(p)['server']
    for folder in ROUNDS[MODE]:
        p=REPORTS/folder/'regression_contract.json'
        if p.is_file() and not d['offline'].get(folder,{}).get('ok'):
            with contextlib.suppress(Exception):
                x=read(p)
                row=dict(attempted=True,finished=x['finished'],ok=False,history_exit=x.get('history_exit'),inferred=False)
                if 'contract' in x:
                    rows=x['contract']['results']
                    row.update(categories=categories(rows),dsh=rows['DSH']['passed'],w1=rows['v206_w1']['passed'],
                               T06=rows['T06'],V20=rows['V20'])
                else:
                    row['progress']=[v for v in x.get('progress',[]) if ' / ' in v]
                d['offline'][folder]=row
    try:
        d['closing']=boundary_check(d)
        d['closing_verified']=d['closing']==d['opening']
    except Exception as exc:
        d.update(closing_verified=False,closing_error=repr(exc),port=probe(),hygiene=hygiene())
        if d['gates']['G0']=='RUNNING':gate(d,'G0','HOLD')

def main():
    if (SLOT/'result.json').exists() or (SLOT/(PHASE+'.started.json')).exists() or (PHASE=='real' and SLOT.exists()):
        raise SystemExit('HOLD: attempt already recorded')
    d=dict(**identity(),base=BASE,branch=BRANCH,production=snapshot(),cloud_requests=0,cost_cny=0,
           flags=subprocess.BELOW_NORMAL_PRIORITY_CLASS|subprocess.CREATE_NO_WINDOW,
           gates=dict.fromkeys(GATES,'NOT_RUN'),cold={},offline={},current='G0')
    try:execute(d)
    except Exception as exc:failure(d,exc)
    if d['exit_code'] or PHASE=='seal':
        from receipt_r2 import publish
        publish(d)
    print(d['status'],d['gates'],flush=True)
    return d['exit_code']

if __name__=='__main__':sys.exit(main())
