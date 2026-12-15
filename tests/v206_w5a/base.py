import os, sys, subprocess, json, hashlib, socket, tempfile, time, shutil, contextlib, math, struct
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
REPORTS=HERE/'reports'
MODE=os.environ['W5_MODE']
PHASE=os.environ['W5_PHASE']
ACCEPTANCE_ID=os.environ['W5_ID']
RUN=os.environ['W5_RUN']
assert MODE in ('fast','full') and PHASE in ('real','offline','seal')
assert RUN.split('/')[0]==MODE and (RUN==MODE or PHASE=='offline')
assert len(ACCEPTANCE_ID)==32 and int(ACCEPTANCE_ID,16)>0
SLOT=REPORTS/MODE
assert RUN in ('fast','full','full/run1','full/run2','full/run3')
OUT=REPORTS/RUN
sys.path[:0]=[str(ROOT/'tests/v206_w1'),str(ROOT),str(HERE)]
from resource_limit import CPU_LIMIT,EVIDENCE,THREADS
assert sys.flags.dont_write_bytecode and not sys.flags.optimize and EVIDENCE['cores']<=12 and EVIDENCE['priority']==16384
assert all(os.environ[k]=='1' for k in ('PYTHONDONTWRITEBYTECODE','PYTHONUTF8'))
BASE='083e4da262b44b57df46fc53acd519feddb3b5ca'
BRANCH='feat/v2.0.6-stoploss-rebuild'
PRODUCTION=('dsh/src/host/plugin.ts','dsh/src/index.ts','persona_memory/store/ledger_index.py',
            'persona_memory/retrieval/local_embedding.py','persona_memory/ledger/index_pipeline.py')
ARCHIVE=REPORTS/'r1_hold_archive'
R2=REPORTS/'r2_hold_archive'
def snapshot():
    return {p:sha((ROOT/p).read_bytes()) for p in PRODUCTION}
ADDR=('127.0.0.1',11434)
def probe():
    with socket.socket() as s:
        s.setblocking(True)
        return s.connect_ex(ADDR)
def network(event,args):
    if event in ('socket.connect','socket.sendto','socket.getaddrinfo'):
        address=args[:2] if event.endswith('addrinfo') else args[1]
        if address!=ADDR: raise PermissionError('loopback only')
sys.addaudithook(network)
def sha(x):return hashlib.sha256(x).hexdigest()
def unique(pairs):
    obj=dict(pairs)
    if len(obj)!=len(pairs):raise ValueError('duplicate JSON key')
    return obj

def read(p):
    return json.loads(p.read_text('utf8'),object_pairs_hook=unique)

def canonical(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()

def digest(x):return sha(canonical(x))

def exclusive(path,value):
    data=canonical(value)+b'\n'
    with path.open('xb') as f:f.write(data)

def filehash(p):return sha(p.read_bytes())

def regular(folder):
    import stat
    assert folder.is_dir() and not folder.is_symlink() and not folder.is_junction()
    for f in folder.iterdir():
        info=f.lstat()
        assert not (info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        assert f.resolve(strict=True).is_relative_to(folder.resolve(strict=True))
        if stat.S_ISDIR(info.st_mode):yield from regular(f)
        else:
            assert stat.S_ISREG(info.st_mode)
            yield f

def relative(key):
    value=Path(key)
    if (not value.parts or value.anchor or '..' in value.parts or ':' in key or
        value.as_posix()!=key or any(part.endswith((' ','.')) for part in value.parts)):
        raise ValueError(key)
    return value

def save(name,x):
    p=OUT/name
    tmp=p.with_suffix('.tmp')
    tmp.write_bytes((json.dumps(x,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode())
    tmp.replace(p)
def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT).decode().strip()
def tree(path):
    return sha(b''.join(f.relative_to(path).as_posix().encode()+b'\0'+hashlib.sha256(f.read_bytes()).digest()
                        for f in sorted(path.rglob('*')) if f.is_file()))
def host_hash():return sha((ROOT/'dsh/src/host/plugin.ts').read_bytes().replace(b'\r\n',b'\n'))
R3=REPORTS/'r3_hold_archive'
FROZEN='d1a64740fc90b0313063391e993cf68078cd7f626445056cf07bac4aec567f56'
CANDIDATE='1e4e88ee5a01b5d5947e1ec4491c33fb2e5cc445a46def42aa8181dfc0f24971'
MAPPING='1f496a8f465c7d62c4deb6b1982d24cd35a0aa946e49cab8f66bab06506c1c5b'
MODEL_HASH='8b752ab34efb5f17a84567801ec213e5d2c2da504b5501775cec3588258cc13d'
PINS=(
 (ARCHIVE,24,23,'75b7462815b489f1d5e668a2b5d86f8f3893689cfac2f8ae001e082fd38b509d','a2ef6e16c5ddf7416c7b7e433617acf15a83ae88ba3a6bfb3188d2da25bfec9e'),
 (R2,49,72,'d62acb2e69ec9c39fcc2b71582691b2d62e1544d216bfff0a530647ca43a582f','21328adeebfa0e01b6921b9c464ddf222781137e128ed1c6b5659ab17f8c859f'),
 (R3,23,95,'3f118c08697b6e56c575fd1e268865d6a226165935d3a9a7b569f35c7178fcc0','e863a2f36bc308c8e8a74aab6ca94b1da6764af9c1a04406e4e6800f5a6fdbde'))
def archives():
    previous=set()
    results={}
    assert REPORTS.resolve()==REPORTS and not REPORTS.is_junction() and not REPORTS.is_symlink()
    for folder,count,checks,pin,tree_pin in PINS:
        files=set(regular(folder))
        path=folder/'sha256_manifest.json'
        assert len(files)==count and filehash(path)==pin and tree(folder)==tree_pin
        verified=set()
        mapping=read(path)
        for key,value in mapping.items():
            original=ROOT/relative(key)
            if not original.is_relative_to(REPORTS):continue
            target=original if original in previous else folder/original.relative_to(REPORTS)
            assert target in files|previous and target not in verified and filehash(target)==value
            verified.add(target)
        assert len(verified)==checks and verified==(files-{path})|previous
        results[folder.name]=dict(files=count,verified=checks,manifest=pin,tree=tree_pin,nested=len(previous))
        previous.update(files)
    first=R3/'fast/first_output'
    inner=first/'sha256_manifest.json'
    assert filehash(inner)=='09c37396a7dc85813aee5f8290e4cccfc23756cb29874f6c2dea523eacdbcb5c'
    copies={(HERE/f.stem if f.suffix=='.txt' else REPORTS/f.name).relative_to(ROOT).as_posix():filehash(f)
            for f in regular(first) if f!=inner}
    # Unchanged source entries refer to the pinned R3 snapshot, never to R4 scripts.
    original=read(inner)
    assert len(copies)==6 and len(original)==740 and copies.keys()<=original.keys()
    assert all(relative(k) and copies.get(k,mapping.get(k))==v for k,v in original.items())
    results[R3.name].update(inner=filehash(inner),inner_entries=740,copies=6)
    return results

def measure_boundary():
    assert EVIDENCE==dict(cores=12,mask='0xfff',priority=16384)
    assert filehash(HERE/'candidate.json')==CANDIDATE and digest(snapshot())==MAPPING
    assert filehash(R3/'fast/frozen.json')==FROZEN
    assert git('rev-parse','main','origin/main').splitlines()==['15df691c8e5719c8482151399247d529e5b2ba7c','57f028f4e4bdcfbdb24983dd801da5eb945f20df']
    assert CPU_LIMIT==max(1,(os.cpu_count() or 1)//2) and EVIDENCE['cores']<=CPU_LIMIT
    assert git('branch','--show-current')==BRANCH and git('rev-parse','HEAD')==BASE
    assert snapshot()==read(HERE/'candidate.json')
    assert set(git('diff','--name-only',BASE).splitlines())==set(PRODUCTION)
    assert not git('ls-files','--others','--exclude-standard','--','.',':(exclude)tests/v206_w5a/**')
    evidence=archives()
    assert git('rev-parse','HEAD:tests/v206_w4','HEAD:tests/v206_w4/reports').splitlines()==['bd39dec89aa66d211ef160c0b61f512f1043c940','7e23d52c67ec943c1a1812105e99c9eb9535a885']
    names=read(ROOT/'tests/v206_w4/reports/frozen.json')
    hashes={k:tree(ROOT/k) for k in [*names,'tests/v206_w4','tests/v206_w4/reports']}
    assert len(hashes)==16 and all(hashes[k]==v for k,v in names.items())
    assert not git('status','--porcelain','--',*hashes,'persona_memory','dsh',*(':(exclude)'+p for p in PRODUCTION))
    assert EVIDENCE['mask']=='0xfff'
    assert hashes==read(ARCHIVE/'frozen.json')==read(R2/'frozen.json')==read(R3/'fast/frozen.json')
    assert git('show',BASE+':'+PRODUCTION[2]).split('_SCHEMA = """')[1].split('"""')[0]==(ROOT/PRODUCTION[2]).read_text('utf8').split('_SCHEMA = """')[1].split('"""')[0]
    assert not git('diff','--cached','--name-only')
    from persona_memory.store.api import Store
    from persona_memory.store.ledger_index import PRIVACY_POLICY_VERSION
    from persona_memory.ledger.inventory_solver import CompletenessCertificate
    from dataclasses import fields
    old=read(ROOT/'tests/v206_w4/reports/summary.json')['boundary']
    with Store(':memory:') as db,db.ledger_index.connection() as c:
        ddl={k:sha(c.execute('select sql from sqlite_master where name=?',(k,)).fetchone()[0].encode()) for k in old['ddl']}
        ver=[db._db.execute('pragma user_version').fetchone()[0],int(c.execute("select value from idx_meta where key='index_schema_version'").fetchone()[0]),PRIVACY_POLICY_VERSION]
    cert=[f.name for f in fields(CompletenessCertificate)]
    dsh=tree(ROOT/'dsh/tests')
    assert dsh==old['dsh'] and ddl==old['ddl'] and len(ddl)==7 and ver==[13,1,20501] and cert==old['fields'] and len(cert)==11
    return dict(head=BASE,archives=evidence,candidate=snapshot(),trees=hashes,dsh=dsh,ddl=ddl,versions=ver,fields=cert,production=git('rev-parse','HEAD:persona_memory','HEAD:dsh').splitlines(),cpu=EVIDENCE)
def write_initial_boundary():
    assert PHASE=='real' and (SLOT/'real.started.json').is_file()
    audit=measure_boundary()
    data=canonical(audit['trees'])+b'\n'
    assert sha(data)==FROZEN and json.loads(data)==audit['trees']
    with (SLOT/'frozen.json').open('xb') as f:f.write(data)
    return audit

def verify_existing_boundary():
    p=SLOT/'frozen.json'
    assert filehash(p)==FROZEN
    audit=measure_boundary()
    assert read(p)==audit['trees']==read(SLOT/'opening.json')['trees']
    assert audit==read(SLOT/'opening.json')
    return audit

def env(root):
    e={k:os.environ[k] for k in ('SYSTEMROOT','PATH','WINDIR','SYSTEMDRIVE','COMSPEC','PATHEXT') if k in os.environ}
    e.update(THREADS,W5_RUN=RUN,W5_MODE=MODE,W5_PHASE=PHASE,W5_ID=ACCEPTANCE_ID,PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
    e.update(dict.fromkeys(('HOME','APPDATA','LOCALAPPDATA','USERPROFILE','TEMP','TMP','TMPDIR'),str(root)))
    return e
def run(args,root,e,**kw):
    p=subprocess.run(args,cwd=root,env=e,capture_output=True,encoding='utf8',errors='replace',**kw)
    if p.returncode:raise subprocess.CalledProcessError(p.returncode,args)
    return p.stdout
def checkout(root):
    for name in git('ls-files','-z').split('\0'):
        if name and not name.startswith(('tests/v206_w5a/','dsh/dist/')):
            dst=root/name
            dst.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(ROOT/name,dst)
    e=env(root)
    run(['node','src/host/build.mjs'],root/'dsh',e)
    return e
from persona_memory.retrieval.local_embedding import LocalEmbedding,MODEL,DIM,LedgerEncoder,QUERY_INSTRUCTION
from persona_memory.app.service import Service
from persona_memory.ledger import LedgerStore,StageManager
from unittest.mock import patch
import threading
now=time.perf_counter_ns
@contextlib.contextmanager
def wire(index,notify=None):
    events=[]
    send,receive=LocalEmbedding._send,LocalEmbedding._read
    def held():return index.send_gate.owner==threading.get_ident()
    def start(path,body,timeout):
        row=dict(begin=now(),path=path,send_locked=held(),timeout=timeout,n=len(body['input']) if body else 0)
        conn=send(path,body,timeout)
        row['sent']=now()
        conn.observation=row
        events.append(row)
        return conn
    def finish(conn):
        r=conn.observation
        r.update(read_start=now(),read_locked=held())
        if notify and r['send_locked']:notify(r)
        try:
            data=receive(conn)
            r.update({k:data[k] for k in ('load_duration','total_duration','prompt_eval_count')
                      if type(data.get(k)) is int})
            return data
        finally:r['done']=now()
    assert LocalEmbedding.request==LocalEmbedding._wire_request
    with patch.object(LocalEmbedding,'_send',staticmethod(start)),patch.object(LocalEmbedding,'_read',staticmethod(finish)):
        yield events
@contextlib.contextmanager
def server(log):
    assert PHASE=="real" and RUN==MODE
    initial=probe()
    assert initial==10061
    log.update(initial=initial,owner='external' if not initial else 'test',cpu=EVIDENCE)
    with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as d:
        root=Path(d)
        p=None
        try:
            if initial:
                assert initial==10061
                orig=Path(os.environ.get('OLLAMA_MODELS') or Path.home()/'.ollama/models')
                repo=root/'models'
                rel=Path('manifests-v2/ollama.com/library/qwen3-embedding/0.6b')
                if not (orig/rel).exists():rel=Path('manifests/registry.ollama.ai/library/qwen3-embedding/0.6b')
                manifest=read(orig/rel)
                (repo/rel).parent.mkdir(parents=True)
                (repo/'blobs').mkdir()
                shutil.copyfile(orig/rel,repo/rel)
                for obj in [manifest['config'],*manifest['layers']]:
                    f=Path('blobs')/obj['digest'].replace(':','-')
                    shutil.copyfile(orig/f,repo/f)
                    with open(repo/f,'rb') as b:assert hashlib.file_digest(b,'sha256').hexdigest()==obj['digest'][7:]
                e=env(root)
                e.update(OLLAMA_NO_CLOUD='1',OLLAMA_HOST='127.0.0.1:11434',OLLAMA_MODELS=str(repo),OLLAMA_NOPRUNE='1')
                import ctypes as ct
                k=ct.WinDLL('kernel32',use_last_error=True)
                k.CreateJobObjectW.restype=ct.c_void_p
                job=ct.c_void_p(k.CreateJobObjectW(None,None))
                assert job
                stderr=open(root/'local.log','wb')
                p=subprocess.Popen(['ollama','serve'],env=e,cwd=root,stdout=subprocess.DEVNULL,stderr=stderr)
                stderr.close()
                log['pid']=p.pid
                if not k.AssignProcessToJobObject(job,ct.c_void_p(int(p._handle))):
                    p.kill()
                    raise ct.WinError(ct.get_last_error())
                mask,system=ct.c_size_t(),ct.c_size_t()
                handle=ct.c_void_p(int(p._handle))
                assert k.GetProcessAffinityMask(handle,ct.byref(mask),ct.byref(system))
                log['server_cpu']=dict(mask=hex(mask.value),priority=k.GetPriorityClass(handle))
                assert mask.value==0xfff and log['server_cpu']['priority']==16384
                for _ in range(25):
                    assert p.poll() is None,p.returncode
                    if not probe():break
                assert probe()==0
            model=LocalEmbedding()
            tags=model.request('/api/tags',timeout=5)
            digest=next(m['digest'] for m in tags['models'] if m['name']==MODEL)
            log.update(model=MODEL,digest=digest)
            assert digest==MODEL_HASH
            steps=log['prewarm_steps']=[]
            request=model.request
            def observe(path,body=None,timeout=1):
                t=now()
                row=dict(path=path,n=len(body['input']) if body else 0,timeout=timeout)
                steps.append(row)
                try:
                    data=request(path,body,timeout)
                    row.update({k:data[k] for k in ('load_duration','total_duration','prompt_eval_count')
                                if type(data.get(k)) is int})
                    return data
                except Exception as err:
                    from persona_memory.retrieval.local_embedding import diagnostic_fields
                    row['provider_error_detail']=diagnostic_fields(err)
                    raise
                finally:row['ms']=(now()-t)/1e6
            with patch.object(model,'request',observe):
                warm=model.prewarm()
            log.update(model=MODEL,digest=digest,warm=warm)
            if not warm['ready']:
                log['cold_failure']=warm
                log['cold_error']=model.last_error_code
            assert warm['ready'] and model.identity[1]==MODEL+'@'+digest
            fg=LocalEmbedding(online_query_only=True)
            log['sync_space']=fg.sync_space(warm['model_space'])
            t=now()
            v=fg.encode(['向量维度核验'],fg.passage_timeout)[0]
            log['dimension_probe_ms']=(now()-t)/1e6
            t=now()
            fg.encode(['今天的日照时间有多长？'],fg.query_timeout)
            log['first_query_ms']=(now()-t)/1e6
            log.update(dim=len(v),norm=math.hypot(*v),finite=all(map(math.isfinite,v)))
            assert len(v)==1024 and abs(log['norm']-1)<1e-9 and log['finite']
            print('Ollama',log,flush=True)
            yield model
        finally:
            if p and p.poll() is None:
                assert k.TerminateJobObject(job,0)
                p.wait(timeout=20)
                k.CloseHandle(job)
                time.sleep(1)
            log['restored']=probe()
            assert log['restored']==initial
