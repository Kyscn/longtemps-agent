"""Installed only in the temporary host PYTHONPATH as sitecustomize."""
import sys,os,json
from pathlib import Path
from resource_limit import EVIDENCE
def guard(event,args):
    if event in ('socket.connect','socket.getaddrinfo','socket.sendto'):
        address=args[:2] if event.endswith('addrinfo') else args[1]
        if address!=('127.0.0.1',11434):raise PermissionError('blocked')
sys.addaudithook(guard)
(Path(os.environ['MEASURE'])/str(os.getpid())).write_text(json.dumps(dict(**EVIDENCE,
    query_only=os.environ.get('PERSONA_MEMORY_ONLINE_QUERY_ONLY'),flags=sys.orig_argv[1:4],
    bytecode=sys.dont_write_bytecode,utf8=sys.flags.utf8_mode)))

# Record only the inventory decisions, after the implementation has calculated them.
if os.environ.get('PERSONA_MEMORY_ONLINE_QUERY_ONLY')=='1':
    def record(code,offset,result):
        frame=sys._getframe(1)
        info=frame.f_locals.get('info',{})
        item={k:info.get(k) for k in ('verified_bounds','bounds','inventory_state','certificate','clipped','delivered_proof_ids')}
        if item['inventory_state']:
            with open(Path(os.environ['AUDIT_INVENTORY'])/str(os.getpid()),'a',encoding='utf8') as log:
                print(json.dumps(item,ensure_ascii=False),file=log)
    def observe_import(frame,action,value):
        if (action=='return' and frame.f_code.co_name=='<module>' and frame.f_globals.get('__name__')=='persona_memory.ledger.inventory_pack'
            and frame.f_code.co_filename==frame.f_globals.get('__file__') and 'deliver_places' in frame.f_globals):
            if sys.getprofile()==observe_import:sys.setprofile(None)
            mon=sys.monitoring
            mon.use_tool_id(4,'inventory measurement')
            mon.register_callback(4,mon.events.PY_RETURN,record)
            for k in ('deliver','deliver_places'):
                mon.set_local_events(4,frame.f_globals[k].__code__,mon.events.PY_RETURN)
    sys.setprofile(observe_import)

if os.environ.get('W5_ERROR_LOG'):
    import time
    def record_failure(code,offset,result):
        err=sys._getframe(1).f_locals.get('error')
        if err is None:return
        with open(Path(os.environ['W5_ERROR_LOG'])/str(os.getpid()),'a',encoding='utf8') as log:
            print(json.dumps(dict(at_ns=time.perf_counter_ns(),wall_ms=time.time_ns()//1000000,kind=type(err).__name__,
                provider_error_detail=sys._getframe(1).f_locals['self'].trace.get('provider_error_detail'))),file=log)
    previous=sys.getprofile()
    def on_import(frame,action,value):
        global previous
        if (action=='return' and frame.f_code.co_name=='<module>'
            and frame.f_globals.get('__name__')=='persona_memory.ledger.index_pipeline'
            and frame.f_code.co_filename==frame.f_globals.get('__file__') and 'Pipeline' in frame.f_globals):
            mon=sys.monitoring
            mon.use_tool_id(3,'provider diagnostics')
            mon.register_callback(3,mon.events.PY_RETURN,record_failure)
            mon.set_local_events(3,frame.f_globals['Pipeline'].fail.__code__,mon.events.PY_RETURN)
            sys.setprofile(previous if sys.getprofile()==on_import else None)
        if previous:
            previous(frame,action,value)
            if sys.monitoring.get_tool(4)=='inventory measurement':previous=None
    sys.setprofile(on_import)

