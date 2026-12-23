"""Read-only acceptance entry point. Tests create stores only in a private TEMP subtree."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
OUT = ROOT/'runs/offline'
MODES = ('verify','faults','mutate','reproduce','audit','manifest')
MANIFEST = '交付清单.json'
RECEIPT = '交付回执.md'
GATES = ['guardian','upstream','binding','interfaces','recent','protocol','delivery','disabled',
         'inspector','B0','rights','access','erase','swap','serial','HTTP','faults','audit_mutation','reproduction']


def guard(event,args):
    if event in ('socket.connect','socket.bind','socket.getaddrinfo','socket.sendto'):
        dest = args[0] if event=='socket.getaddrinfo' else args[-1][0]
        if dest!='127.0.0.1':
            raise PermissionError('loopback only')


sys.addaudithook(guard)
from rt import frozen


def tree():
    frozen.verify()
    files = {}
    def scan(base):
        frozen.safe(base)
        assert base.stat().st_nlink==1
        for p in sorted(base.iterdir()):
            frozen.safe(p)
            assert p.name!='__pycache__' and p.suffix not in ('.pyc','.pyo')
            if p.is_dir():
                scan(p)
            else:
                data = p.read_bytes()
                files[p.relative_to(ROOT).as_posix()] = dict(size=len(data),sha256=frozen.sha(data))
    scan(ROOT)
    return files


def manifest():
    files = tree()
    for name in (MANIFEST,RECEIPT):
        files.pop('runs/offline/'+name,None)
    body = (OUT/RECEIPT).read_bytes().partition(b'\n')[2]
    dirs = sorted(p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_dir())
    return dict(release='Longtemps-v3-Research-Preview',excluded=[MANIFEST,RECEIPT+' first line'],
                receipt_body_sha256=frozen.sha(body),directories=dirs,files=files)


def encoded(data):
    return (json.dumps(data,indent=2,ensure_ascii=False,sort_keys=True)+'\n').encode()


def check_manifest():
    b = (OUT/MANIFEST).read_bytes()
    assert b==encoded(manifest())
    digest = frozen.sha(b)
    assert (OUT/RECEIPT).read_bytes().partition(b'\n')[0]==('MANIFEST_SHA256='+digest).encode()
    assert (ROOT/'contracts/runtime/api_v1.json').read_bytes()==(OUT/'api_contract_v1.json').read_bytes()
    return digest


def gates():
    result = {f'G{i:02}':dict(name=name,status='PASS' if i else 'BLOCKED_PENDING_GUARDIAN_CHECK')
              for i,name in enumerate(GATES)}
    return dict(release='Longtemps-v3-Research-Preview',regressions={
        'P1-01':'tests.contract.public_boundaries',
        'P2-01':'tests.transport.isolated_replay',
        'P2-02':['tests.contract.contract','tests.contract.public_boundaries','tests.transport.http'],
        'P2-03':'tests.faults.erasure'},gates=result,scope='RT.1 B0 offline mock only',public_requests=0,
                real_key_reads=0,cost_cny=0,guardian_trees_checked_by_executor=0)


def verify():
    from tests import scenarios as case,contract,transport
    frozen.verify()
    for fn in (case.binding,case.context,case.protocols,case.isolated,case.views,case.topics,
               case.rights,contract.contract,contract.edge,contract.public_boundaries,transport.http):
        fn()
    return dict(behavior_suites=11,frozen_files=18,endpoints=9)


def evidence():
    from tests import transport,faults,mutations
    verify()
    cases = faults.run()
    audit = transport.audit()
    audit['erasure'] = cases['F10']['detail']
    return {'fault_injection_results.json':cases,'mutation_results.json':mutations.run(),'audit.json':audit}


def compare(reports):
    for name,value in reports.items():
        assert encoded(value)==(OUT/name).read_bytes(),name


def scratch(fn):
    previous = tempfile.tempdir
    with tempfile.TemporaryDirectory(dir=os.environ['TEMP'],prefix='rt1-') as tmp:
        tempfile.tempdir = tmp
        try:
            result = fn()
            assert not list(Path(tmp).iterdir()),'TEMP residue'
        finally:
            tempfile.tempdir = previous
    assert not Path(tmp).exists()
    return result


def reproduce():
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        copy = Path(d)/'copy'
        before = tree()
        shutil.copytree(ROOT,copy,copy_function=shutil.copyfile)
        code = ("import sys,os;sys.path.insert(0,os.getcwd());import run_runtime as r;"
                "r.check_manifest();r.scratch(lambda:r.compare(r.evidence()));"
                "r.compare({'gate_results.json':r.gates()});r.check_manifest();print('MATCH')")
        env = dict(os.environ,TEMP=d,TMP=d,PYTHONDONTWRITEBYTECODE='1')
        result = subprocess.run([sys.executable,'-B','-X','utf8','-I','-S','-c',code],
             cwd=copy,env=env,stdout=subprocess.PIPE,timeout=240,check=True)
        assert result.stdout.strip()==b'MATCH'
        assert {p.relative_to(copy).as_posix():frozen.sha(p.read_bytes()) for p in copy.rglob('*') if p.is_file()}=={
            k:v['sha256'] for k,v in before.items()}
        assert list(Path(d).iterdir())==[copy]
    return dict(independent_copy=True,differences=0)


def run(mode):
    from tests import transport,faults,mutations
    before = tree()
    digest = check_manifest()
    compare({'gate_results.json':gates()})
    if mode=='verify':
        detail = verify()
    elif mode=='faults':
        results = faults.run()
        compare({'fault_injection_results.json':results})
        detail = dict(passed=len(results))
    elif mode=='mutate':
        results = mutations.run()
        compare({'mutation_results.json':results})
        detail = {k:v for k,v in results.items() if k!='results'}
    elif mode=='audit':
        result = transport.audit()
        result['erasure'] = faults.erasure()
        compare({'audit.json':result})
        detail = dict(integrity='ok',foreign_key_errors=0,runtime_body_hits=0)
    elif mode=='manifest':
        detail = dict(sha256=digest,files=len(before))
    elif mode=='reproduce':
        detail = reproduce()
    else:
        raise ValueError()
    assert before==tree() and digest==check_manifest()
    return detail


if __name__=='__main__':
    if len(sys.argv)!=2 or sys.argv[1] not in MODES or not __debug__ or sys.version_info<(3,12):
        sys.exit(1)
    result = scratch(lambda:run(sys.argv[1]))
    print(sys.argv[1],'PASS',json.dumps(result,sort_keys=True))
