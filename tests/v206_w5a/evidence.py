"""R4 evidence sets are closed. Only the top-level rollup can be replaced."""
from audit5 import *

REAL_NAMES={'real.started','opening','frozen','input_manifest','engineering','capacity_quiet',
            'capacity',*COLD,'recall_ablation','arm_guardrails','real'}
REAL_FILES={k+'.json' for k in REAL_NAMES}

def offline_files(mode):
    files={'offline.started.json','offline.json','real_manifest.json'}
    for folder in ROUNDS[mode]:
        for name in ['regression_contract.json','quality_input.json']:
            files.add((Path(folder).relative_to(mode)/name).as_posix())
    return files

def input_data(audit):
    files={ROOT/n for n in git('ls-files','-z').split('\0') if n}
    files.update(p for p in regular(HERE) if not p.is_relative_to(REPORTS))
    return dict(boundary=audit,files={p.relative_to(ROOT).as_posix():filehash(p) for p in sorted(files)},
                candidate=CANDIDATE,mapping=MAPPING,frozen=FROZEN,model=MODEL_HASH)

def hashes(path,keys=None):
    files={p.relative_to(path).as_posix():p for p in regular(path)}
    if keys is None:keys=set(files)
    assert keys<=files.keys()
    return {k:filehash(files[k]) for k in sorted(keys)}

def validate_manifest(path,name,keys):
    result=read(path/name)
    assert set(result)==keys and result==hashes(path,keys),name
    return filehash(path/name)

def phase_complete(phase):
    keys=REAL_FILES if phase=='real' else offline_files(MODE)
    name=phase+'_manifest.json'
    token=validate_manifest(SLOT,name,keys)
    obj=read(SLOT/(phase+'.json'))
    assert obj['status']==phase.upper()+'_COMPLETE' and obj['exit_code']==0
    assert obj['acceptance_id']==ACCEPTANCE_ID and obj['mode']==MODE and obj['phase']==phase
    assert obj['cpu']==EVIDENCE and obj['production']==snapshot()
    assert obj['gates']['G0']=='RUNNING' and (phase!='real' or obj['gates']['G8']=='NOT_RUN')
    marker=read(SLOT/(phase+'.started.json'))
    assert marker['acceptance_id']==ACCEPTANCE_ID and marker['mode']==MODE and marker['phase']==phase
    assert marker['cpu']==EVIDENCE and obj['closing_verified']
    for key in ('opening','closing'):
        check=obj[key]
        assert check['port']==10061 and check['hygiene']==dict.fromkeys(('*.pyc','__pycache__','.cold-*','*.tgz','ollama','large_binaries'),0)
        assert check['boundary']==filehash(SLOT/'opening.json') and check['inputs']==filehash(SLOT/'input_manifest.json')
    if phase=='offline':
        assert marker['real_manifest']==filehash(SLOT/'real_manifest.json')
    return token

def fast_proof():
    path=REPORTS/'fast'
    keys=REAL_FILES|offline_files('fast')|{'offline_manifest.json','seal.started.json','result.json','summary.json','交付回执.md','seal.json'}
    name='evidence_manifest.json'
    assert set(hashes(path))==keys|{name}
    pin=validate_manifest(path,name,keys)
    validate_manifest(path,'real_manifest.json',REAL_FILES)
    validate_manifest(path,'offline_manifest.json',offline_files('fast'))
    seal=read(path/'seal.json')
    fast=read(path/'result.json')
    assert seal['result']==filehash(path/'result.json') and seal['acceptance_id']==fast['acceptance_id']
    assert seal['status']==fast['status']=='FAST_PASS' and seal['exit_code']==fast['exit_code']==0
    assert fast['production']==snapshot() and green(fast) and set(fast['offline'])=={'fast'}
    assert set(fast['cold'])==set(COLD) and all(cold_ok(v) for v in fast['cold'].values())
    assert regression(read(path/'regression_contract.json'),'fast')==fast['offline']['fast']
    return fast,dict(seal=filehash(path/'seal.json'),evidence_manifest=pin)

def check_fast():
    fast,pin=fast_proof()
    assert pin==read(SLOT/'real.started.json')['fast'] and fast['acceptance_id']!=ACCEPTANCE_ID
    assert read(REPORTS/'fast/input_manifest.json')==read(SLOT/'input_manifest.json')
    return fast

def identity():
    return dict(mode=MODE,phase=PHASE,acceptance_id=ACCEPTANCE_ID,cpu=EVIDENCE)

def verify_trial(x,name,folder):
    assert x['phase']==('offline' if name=='regression_contract' else 'real')
    assert x['mode']==MODE and x['acceptance_id']==ACCEPTANCE_ID
    assert x['section']==name and x['round_id']==folder and x['base']==BASE and x['production']==snapshot()
    assert x['host_sha256']==host_hash() and x['cpu']==EVIDENCE and x['end']>x['start']
    assert x['pid']==x['trial_pid']>0 and x['finished']
    return x
