"""One fresh process per measurement. No resumption and no fallback trial."""
from evidence import *
import traceback

def measure(section):
    assert PHASE in ('real','offline')
    if PHASE=='offline':
        assert section=='regression_contract' and RUN in ROUNDS[MODE]
    else:assert RUN==MODE and section in ('engineering','capacity_quiet','capacity',*COLD)
    assert read(SLOT/(PHASE+'.started.json'))['acceptance_id']==ACCEPTANCE_ID
    if MODE=='full':check_fast()
    assert filehash(SLOT/'frozen.json')==FROZEN
    name=section+'.json'
    exclusive(OUT/name,dict(**identity(),section=section,finished=False,pid=os.getpid()))
    assert read((REPORTS/RUN.split('/')[0])/'opening.json')['candidate']==snapshot()
    out=dict(base=BASE,production=snapshot(),host_sha256=host_hash(),section=section,
             round_id=RUN,trial_pid=os.getpid(),**identity(),finished=False,start=now(),pid=os.getpid())
    print(RUN,section,'start',flush=True)
    try:
        if section=='engineering':
            from engineering import engineering
            engineering(out)
        else:
            with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as tmp:
                root=Path(tmp)
                out['checkout_id']=root.name
                e=checkout(root)
                if section=='regression_contract':
                    from history import regression
                    regression(root,e,out)
                elif section in ('capacity_quiet','capacity'):
                    from stress import synthetic
                    synthetic(root,out,name)
                else:
                    out['server']={}
                    with server(out['server']):
                        if section=='dsh_host_matrix':
                            from package import host
                            host(root,e,out,name)
                        elif section=='recall_real_ollama':
                            from experiment import evaluate
                            evaluate(root,e,out,name)
                        elif section=='concurrency_scale_real':
                            from stress import stress
                            # Concurrent synthetic capacity work is a separate process and DB.
                            with subprocess.Popen([sys.executable,'-B',HERE/'trial.py','capacity'],cwd=ROOT) as load:
                                out['work_start']=now()
                                stress(root,e,out,name)
                                # Building both 10k databases can outlast the HTTP races.
                                # Maintain a separate low-rate ledger read/write workload
                                # until the second revoke has actually completed.
                                from stress import P
                                tail=out['concurrent_transactions']=[]
                                with LedgerStore(root/'regular-load.db') as traffic:
                                    while load.poll() is None:
                                        start=now()
                                        P.add(traffic,len(tail)+1)
                                        P.snap(traffic)
                                        tail.append([start,now()])
                                        time.sleep(.05)
                                out['work_end']=now()
                                assert load.wait()==0
                        else:
                            assert section=='foreground'
                            from stress import foreground
                            foreground(root,e,out,name)
        assert out['production']==snapshot()
        out['finished']=True
    except Exception as error:
        from persona_memory.retrieval.local_embedding import diagnostic_fields
        out.update(error=type(error).__name__,provider_error_detail=diagnostic_fields(error),
                   stack=[(Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(error.__traceback__)])
        print(section,out['error'],out['stack'],flush=True)
    finally:
        out['end']=now()
        save(name,out)
    return int(not out['finished'])

if __name__=='__main__':sys.exit(measure(sys.argv[1]))
