from .scenarios import *
from rt.roles import readonly


def crash(phase):
    with tempfile.TemporaryDirectory() as d:
        cmd = [sys.executable,'-B','-X','utf8','-I','-S',str(ROOT/'tests/crash.py'),d,phase]
        assert subprocess.run(cmd,timeout=20).returncode==71
        home = Path(d)/'store-fixture'
        with readonly(home/'authority.db') as db:
            states = [r[0] for r in db.execute('SELECT state FROM deliveries')]
            assert states=={'raw':[],'delivered':['PENDING_DELIVERY'],'confirmed':['DELIVERED']}[phase]
        for _ in range(2):
            with RuntimeService(d) as s:
                x = ok(s.load_role('neutral_ref','fixture',open_mode='open_existing'))['session_id']
                c = s._session(x)
                t, = c.db.execute('SELECT * FROM turns').fetchall()
                assert t['state']=='INVALIDATED' and t['error_code']=='INTERRUPTED'
                assert len(c.a.ledger(1))==1 and len(c.a.history())==int(phase!='raw')
                assert t['delivery']==('ABORTED' if phase=='raw' else 'DELIVERED')
                assert c.a.db.execute("SELECT count(*) FROM operations WHERE method='confirm_delivery'").fetchone()[0]==int(phase!='raw')


def queue():
    ready,go = threading.Event(),threading.Event()
    def block(ph,q):
        if ph=='write':
            ready.set()
            assert go.wait(10)
    with fixture(queue_limit=1) as (s,x,c), ThreadPoolExecutor(1) as pool:
        c.model.observe = block
        a = ok(s.chat_turn(x,'one',write_mode='background_serial'))
        assert a['write']['state']=='QUEUED' and ready.wait(5)
        try:
            assert ok(s.turn_status(x,a['turn_id']))['write']['state']=='RUNNING'
            b = pool.submit(s.chat_turn,x,'two')
            with c.cv:
                assert c.cv.wait_for(lambda:len(c.jobs)==1,5)
            assert error(s.chat_turn(x,'three'))=='BACKPRESSURE'
        finally:
            go.set()
        assert ok(b.result(10))['write']['state']=='COMMITTED'
        assert ok(s.turn_status(x,a['turn_id']))['write']['state']=='COMMITTED'
        assert len(c.a.ledger(1))==2
        c.model.outcome = 'empty'
        z = ok(s.chat_turn(x,'hi',write_mode='background_serial'))
        wait_for(c)
        assert ok(s.turn_status(x,z['turn_id']))['write']['state']=='EMPTY'


def cancel():
    ready,go = threading.Event(),threading.Event()
    def hook(phase):
        if phase=='sealed':
            ready.set()
            assert go.wait(10)
    with fixture(hook=hook) as (s,x,c):
        r = ok(s.chat_turn(x,'sealed',write_mode='background_serial'))
        assert ready.wait(5)
        ticket, = c.a._tickets.values()
        old = c.epoch
        try:
            change(s,x,c,r['user_ref'],'revoke')
        finally:
            go.set()
        wait_for(c)
        probe(28,ok(s.turn_status(x,r['turn_id']))['write']['state']=='INVALIDATED' and
                 c.epoch>old and not c.a._tickets and not c.a.ledger(3))
        try:
            c.a.admit(ticket,'stale',[])
        except ValueError:
            pass
        else:
            raise AssertionError('stale ticket')


def late():
    ready,go = threading.Event(),threading.Event()
    def block(ph,q):
        ready.set()
        assert go.wait(10)
    with fixture(drain_seconds=.02) as (s,x,c), ThreadPoolExecutor(1) as pool:
        c.model.observe = block
        epoch = c.epoch
        f = pool.submit(s.chat_turn,x,'late')
        assert ready.wait(5)
        try:
            out = ok(s.swap_model(x,'cloud_b'))
        finally:
            go.set()
        assert error(f.result(5)) in ('SESSION_EXPIRED','INVALIDATED')
        wait_for(c)
        assert c.epoch==epoch+1 and not c.a.history() and out['continuity']['old_context_cleared']


def swap():
    with fixture() as (s,x,c):
        r = ok(s.chat_turn(x,SECRET))
        change(s,x,c,r['user_ref'],'restrict',restriction='forbid_external_send')
        assert SECRET in txt(s.trace_source(x,r['reply']['ref']))
        old = c.model
        sentinel = old.context['sentinel']
        z = ok(s.swap_model(x,'cloud_a','park'))
        y = z['session_id']
        probe(30,error(s.inspect_view(x,['active_cues']))=='SESSION_EXPIRED')
        probe(31,old.closed and not old.context and sentinel not in txt(c.model.context))
        assert z['continuity']['visibility_change'] and z['continuity']['authority_data_unchanged']
        probe(33,z['verification']=='LOADED_UNVERIFIED')
        calls = []
        c.model.observe = lambda ph,q:calls.append(q)
        c.model.reader = [{'search':['Zebra']}]
        c.model.writer = [{'search':['Zebra']}]
        c.model.response_id = 'wrong'
        probe(33,error(s.chat_turn(y,'核验'))=='MODEL_ID_MISMATCH')
        c.model.response_id = None
        ok(s.chat_turn(y,'重试'))
        probe(32,SECRET not in txt(calls) and SECRET not in txt(s.inspect_view(y,['active_cues'])) and
              s.trace_source(y,r['reply']['ref'])['status']=='UNAVAILABLE')
        assert sentinel not in txt(calls)
        assert ok(s.sessions())['sessions'][0]['verification']=='VERIFIED'


def capacity():
    with fixture() as (s,x,c):
        batch = [ok(s.chat_turn(x,'第'+str(i))) for i in range(13)]
        assert all(q['write']['state']=='COMMITTED' for q in batch[:12])
        assert batch[-1]['write']['state']=='CAPACITY_REJECTED' and len(c.a.ledger(1))==13
        change(s,x,c,batch[0]['write']['cue_refs'][0],'revoke')
        assert ok(s.chat_turn(x,'恢复'))['write']['state']=='COMMITTED'


def erasure():
    with fixture() as (s,x,c):
        a = c.a
        reply_marker = 'reply_canary_357'
        c.model.reader = [dict(disposition='CONVERSE',utterance=reply_marker,claims=[])]
        r = ok(s.chat_turn(x,SECRET))
        assert r['reply']['text']==reply_marker
        h = r['user_ref']
        k = c.handles.resolve(h)
        reply = c.handles.resolve(r['reply']['ref'])
        cue = c.handles.resolve(r['write']['cue_refs'][0])
        # Only the historical reply bridges the root to this new note.
        new = a.record('独立原话')
        ticket = a.seal(a.begin_write([new,reply])[0])
        indirect, = a.admit(ticket,'indirect',[dict(op='cue',kind='PROSPECTIVE',
            text='indirect_canary_357',claimed_source_refs=[new],trigger_anchors=['anchor357'])])
        assert not a.db.execute('SELECT 1 FROM artifact_dependencies WHERE child_id=? AND parent_id=?',(indirect,k)).fetchone()
        assert a.db.execute('SELECT 1 FROM artifact_exposures WHERE child_id=? AND exposed_node_id=?',(indirect,reply)).fetchone()
        ih = c.handles.issue(indirect)
        assert ok(s.trace_source(x,ih))['status']=='AVAILABLE'
        markers = dict(raw=SECRET,reply=reply_marker,indirect_cue='indirect_canary_357',anchor='anchor357')
        before = (c.home/'authority.db').read_bytes()
        assert all(word.encode() in before for word in markers.values())
        p = purge(s,x,c,h)
        assert p['affected']=={'raw':1,'reply':1,'cue':2}
        probe(29,not a.db.execute('SELECT 1 FROM nodes WHERE id=?',(indirect,)).fetchone())
        assert a._own(reply)['status']=='DELETED_GAP' and a._own(reply)['body'] is None
        assert not c.cache and not c.tokens and not a._spent
        assert all(ok(s.trace_source(x,z))['status']=='UNAVAILABLE' for z in [h,ih,r['reply']['ref']])
        assert not ok(s.inspect_view(x,['active_cues']))['sections']['active_cues']
        assert not a.read(a.begin_read([])[0],'Zebra')
        for op in ['indirect']+[r['turn_id']+'/'+i for i in ('raw','deliver','confirm','write')]:
            assert a.operation_status(op)['status']=='INVALIDATED'
        with readonly(c.home/'authority.db') as db:
            assert not db.execute('SELECT 1 FROM receipts WHERE ids IS NOT NULL OR signature IS NOT NULL').fetchone()
            for sql in ('SELECT * FROM artifact_exposures','SELECT * FROM artifact_dependencies','SELECT * FROM speech_map',
                        'SELECT * FROM deliveries','SELECT * FROM cue_trigger_anchors'):
                assert not db.execute(sql).fetchall()
        assert len(list(c.home.glob('generation-*.db')))==1
        hits = dict.fromkeys(markers,0)
        databases = list(c.home.glob('*.db'))
        assert len(databases)==3
        for path in databases:
            data = path.read_bytes()
            for name,word in markers.items():
                hits[name] += data.count(word.encode())
            for word in [k,cue,indirect]:
                assert word.encode() not in data
            if path.name=='runtime.db':
                assert reply.encode() not in data
        assert not any(hits.values()),hits
        return dict(closure=p['affected'],live_receipts=0,index_generations=1,byte_hits=sum(hits.values()),
                    marker_hits=hits,databases_scanned=len(databases),reply_tombstones=1)


CASES = [lambda:crash('raw'),lambda:crash('delivered'),lambda:crash('confirmed'),
         queue,cancel,late,rights,swap,capacity,erasure]


def run():
    results = {}
    for n,fn in enumerate(CASES,1):
        detail = fn()
        results[f'F{n:02}'] = dict(status='PASS',scenario=['raw','pending','confirmed','serial','sealed',
            'late','view_epoch','external','quota','indirect'][n-1],detail=detail)
    return results
