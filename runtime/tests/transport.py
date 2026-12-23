from .scenarios import *
from http.client import HTTPConnection


def isolated_replay(call,s,x,c):
    data = dict(session_id=x,text='隔离轮',memory_enabled=False)
    stable = ok(call('chat_turn',data,'stable'))
    assert stable['write']['state']=='DISABLED' and call('chat_turn',data,'stable')==stable

    # Pause the HTTP thread after the SDK result, before LocalServer caches it.
    ready,resume = threading.Event(),threading.Event()
    original = s.chat_turn
    generated = []
    def pause(**args):
        generated.append(ok(original(**args)))
        ready.set()
        assert resume.wait(5)
        return generated[0]
    with patch.object(s,'chat_turn',pause), ThreadPoolExecutor(1) as pool:
        first = pool.submit(call,'chat_turn',data,'drift')
        try:
            assert ready.wait(5)
            c.advance_to(c.a.world_clock()+1)
        finally:
            resume.set()
        result = first.result(10)
        assert result==generated[0] and result['view_epoch']<c.view
        assert result['write']['state']=='DISABLED' and result not in c.cache.values()
        assert error(call('chat_turn',data,'drift',code=409))=='REPLAY_EXPIRED'
        assert len(generated)==1


def http():
    with fixture() as (s,_,c), LocalServer(s) as server, redirect_stderr(io.StringIO()) as logs:
        assert server.server_address[0]=='127.0.0.1'
        origin = 'http://127.0.0.1:'+str(server.server_port)
        thread = threading.Thread(target=server.serve_forever,args=(.02,))
        thread.start()

        def call(name,data=None,key=None,auth=True,extra=None,code=200):
            con = HTTPConnection(*server.server_address,timeout=10)
            headers = {'Content-Type':'application/json','Origin':origin}
            if auth:
                headers['Authorization'] = 'Bearer '+server.token
            if key:
                headers['Idempotency-Key'] = key
            headers.update(extra or {})
            try:
                con.request('GET' if data is None else 'POST','/v1/'+name,
                            None if data is None else txt(data).encode(),headers)
                response = con.getresponse()
                obj = json.loads(response.read())
                probe(35,response.getheader('Cache-Control')=='no-store')
                if code in (401,403):
                    probe(34,response.status==code)
                if code==409:
                    probe(35,response.status==409)
                assert response.status==code,(response.status,code,obj)
                if code!=200:
                    assert set(obj)=={'ok','error'} and set(obj['error'])=={'code','retryable','message'}
                assert server.token not in txt(obj) and str(c.home) not in txt(obj)
                assert not re.search(r'\b[rusdcf][0-9a-f]{24}\b|WriteTicket|authority\.db|SELECT \*',txt(obj))
                return obj
            finally:
                con.close()
        try:
            assert call('health')==s.health()
            call('health',auth=False,code=401)
            call('health',extra={'Authorization':'Bearer wrong'},code=401)
            call('health',extra={'Host':'invalid.local'},code=403)
            call('health',extra={'Origin':'https://attacker.invalid'},code=403)
            req = dict(role_id='neutral_ref',store_id='fixture',write_mode='sync')
            call('load_role',req,code=400)
            call('load_role',dict(req,store_id='../unsafe'),'path',code=400)
            load = call('load_role',req,'load')
            assert call('load_role',dict(reversed(list(req.items()))),'load')==load
            x = load['session_id']
            assert call('sessions')==s.sessions()
            assert error(call('trace_source',dict(session_id=x,target_ref=''),code=400))=='BAD_REQUEST'
            with patch.object(s,'chat_turn',return_value=Fault('CANCELLED',409).body()):
                assert error(call('chat_turn',dict(session_id=x,text='取消'),'cancel',code=409))=='CANCELLED'
            isolated_replay(call,s,x,c)
            args = dict(session_id=x,text=SECRET)
            r = call('chat_turn',args,'chat')
            assert r==call('chat_turn',args,'chat') and len(c.a.ledger(1))==1
            bad = call('chat_turn',dict(args,text='other'),'chat',code=409)
            probe(35,error(bad)=='IDEMPOTENCY_CONFLICT')
            assert call('sessions/'+x+'/turns/'+r['turn_id'])==s.turn_status(x,r['turn_id'])
            v = dict(session_id=x,sections=['active_cues',*B1])
            assert call('inspect_view',v)==s.inspect_view(**v)
            t = dict(session_id=x,target_ref=r['reply']['ref'])
            assert call('trace_source',t)==s.trace_source(**t)
            change_req = dict(session_id=x,target_ref=r['user_ref'],action='revoke',expected_view_epoch=c.view)
            changed = call('correct_or_revoke',change_req,'revoke')
            assert changed['refresh_required'] and call('trace_source',t)['status']=='UNAVAILABLE'
            assert error(call('chat_turn',args,'chat',code=409))=='REPLAY_EXPIRED'
            assert SECRET not in txt(c.cache)
            sw = call('swap_model',dict(session_id=x,model_profile='cloud_b'),'swap')
            assert sw['verification']=='LOADED_UNVERIFIED'
            call('inspect_view',v,code=401)
            probe(36,not logs.getvalue() and all(b not in (c.home/'runtime.db').read_bytes()
                   for b in (SECRET.encode(),server.token.encode())))
        finally:
            server.shutdown()
            thread.join()


def audit():
    with fixture() as (s,x,c):
        r = ok(s.chat_turn(x,SECRET))
        assert r['write']['state']=='COMMITTED'
        report = {}
        for p in sorted(c.home.glob('*.db')):
            with roles.readonly(p) as db:
                integrity = [q[0] for q in db.execute('PRAGMA integrity_check')]
                fk = list(db.execute('PRAGMA foreign_key_check'))
                assert integrity==['ok'] and not fk and db.execute('PRAGMA query_only').fetchone()[0]==1
                if p.name=='runtime.db':
                    assert {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}=={'turns','handles','binding'}
                    assert [q[1] for q in db.execute('PRAGMA table_info(turns)')]==['turn_id','raw','reply','delivery','state','epoch','error_code']
                    assert SECRET.encode() not in p.read_bytes() and '我在听'.encode() not in p.read_bytes()
                    assert db.execute('SELECT count(*) FROM turns').fetchone()[0]==1
                else:
                    assert SECRET.encode() in p.read_bytes()
                report[p.name]=dict(integrity_check='ok',foreign_key_check=fk,query_only=True,mode='ro')
        assert len(report)==3
        return dict(databases=report,runtime_body_hits=0,frozen=frozen.verify())
