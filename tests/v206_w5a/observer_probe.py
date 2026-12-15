"""Exercise the optional profiler on import only, without any requests."""
from base import *
assert sys.argv[1:]==['--fast']
boundary()
with tempfile.TemporaryDirectory(dir=HERE,prefix='.cold-') as tmp:
    path=Path(tmp)
    e=checkout(path)
    e.update(MEASURE=tmp,W5_ERROR_LOG=tmp,PYTHONPATH=os.pathsep.join([str(HERE),str(path/'tests/v206_w1')]))
    info={}
    for mode in ('0','1'):
        e['PERSONA_MEMORY_ONLINE_QUERY_ONLY']=mode
        p=subprocess.run([sys.executable,'-B','-c','import child_limits,sys; import persona_memory.ledger.index_pipeline;print(sys.monitoring.get_tool(3))'],
                         cwd=path,env=e,capture_output=True,encoding='utf8')
        info[mode]=dict(exit=p.returncode,out=p.stdout,error=p.stderr[-1300:])
        print(info[mode])
    save('observer_import_'+('failure' if any(row['exit'] for row in info.values()) else 'success')+'.json',info)
