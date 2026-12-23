import hmac
import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from .handles import Fault,check
from .frozen import sha

MUTATING = ('load_role','chat_turn','correct_or_revoke','swap_model')
POST = (*MUTATING,'inspect_view','trace_source')


def unique(items):
    obj = dict(items)
    check(len(obj)==len(items))
    return obj


def status(obj):
    if obj['ok']:
        return 200
    code = obj['error']['code']
    if code in ('SESSION_EXPIRED','UNAUTHORIZED'):
        return 401
    if code in ('TURN_UNAVAILABLE','SOURCE_UNAVAILABLE','STORE_NOT_FOUND'):
        return 404
    if code in ('STORE_EXISTS','STORE_BUSY','STORE_BINDING_MISMATCH','VIEW_EPOCH_CONFLICT',
                'DELIVERY_ABORTED','MODEL_ID_MISMATCH','INVALIDATED','CANCELLED','CONFIRMATION_REQUIRED'):
        return 409
    return {'BACKPRESSURE':429,'SERVICE_UNAVAILABLE':503}.get(code,400)


class LocalServer(ThreadingHTTPServer):
    def __init__(self,service,port=0,origins=()):
        self.service = service
        self.token = secrets.token_urlsafe(32)
        self.keys = {}
        self.guard = threading.Lock()
        for origin in origins:
            check(re.fullmatch(r'https?://(127\.0\.0\.1|localhost)(:\d{1,5})?',origin))
        super().__init__(('127.0.0.1',port),Handler)
        self.hosts = {f'127.0.0.1:{self.server_port}',f'localhost:{self.server_port}'}
        self.origins = set(origins)|{'http://'+h for h in self.hosts}

    def server_bind(self):
        # Avoid reverse DNS lookup in HTTPServer.server_bind.
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name,self.server_port = self.server_address

    def handle_error(self,*args):
        pass

    def invoke(self,name,args,key):
        fn = getattr(self.service,name)
        if name not in MUTATING:
            return fn(**args)
        check(key and re.fullmatch(r'[a-zA-Z0-9._:-]{1,128}',key),'IDEMPOTENCY_REQUIRED')
        k = sha(key.encode())
        digest = sha(json.dumps([name,args],sort_keys=True,allow_nan=False).encode())
        sid = args.get('session_id')
        with self.guard:
            old = self.keys.get(k)
            if not old:
                self.keys[k] = (digest,threading.Event(),None)
        if old:
            if sid and name!='swap_model':
                self.service._session(sid)
            check(old[0]==digest,'IDEMPOTENCY_CONFLICT',409)
            check(old[1].wait(30),'BACKPRESSURE',429)
            with self.guard:
                dest = self.keys[k][2]
            if isinstance(dest,dict):
                return dest
            c = self.service._session(dest)
            with c.cv:
                c.live(dest)
                check(k in c.cache,'REPLAY_EXPIRED',409)
                return c.cache[k]
        dest = None
        try:
            obj = fn(**args)
            if not obj['ok']:
                dest = obj
            else:
                dest = obj.get('session_id',sid)
                c = self.service._session(dest)
                with c.cv:
                    c.live(dest)
                    # Isolated turns have no persistent reply handle. Deliver once on epoch drift.
                    if name=='chat_turn' and obj.get('memory_enabled') is False and obj['view_epoch']!=c.view:
                        return obj
                    check(obj['view_epoch']==c.view or name=='chat_turn' and
                          c.handles.resolve(obj['reply']['ref']) and c.a._visible(c.handles.resolve(obj['reply']['ref'])),
                          'REPLAY_EXPIRED',409)
                    c.cache[k] = obj
            return obj
        finally:
            with self.guard:
                event = self.keys[k][1]
                self.keys[k] = (digest,event,dest)
                event.set()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,code,obj):
        self.close_connection = True
        raw = json.dumps(obj,ensure_ascii=False,allow_nan=False).encode()
        if self.server.token.encode() in raw:
            code,raw = 400,json.dumps(Fault('UNSAFE_OUTPUT').body()).encode()
        self.send_response(code)
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        if getattr(self,'command',None)!='HEAD':
            self.wfile.write(raw)

    def send_error(self,code,*args):
        self.reply(code,Fault('HTTP_ERROR').body())

    def dispatch(self):
        s = self.server
        def header(name):
            values = self.headers.get_all(name,[])
            check(len(values)<=1)
            return values[0] if values else None
        check(header('Host') in s.hosts,'FORBIDDEN_HOST',403)
        origin = header('Origin')
        check(origin is None or origin in s.origins,'FORBIDDEN_ORIGIN',403)
        auth = header('Authorization') or ''
        check(hmac.compare_digest(auth.encode(),('Bearer '+s.token).encode()),'UNAUTHORIZED',401)
        check(not self.headers.get_all('Transfer-Encoding'))
        if self.command=='POST':
            check(self.path in ['/v1/'+n for n in POST],'NOT_FOUND',404)
            check(self.headers.get_content_type()=='application/json')
            length = int(header('Content-Length'))
            check(0<length<=524288)
            data = self.rfile.read(length)
            check(len(data)==length)
            obj = json.loads(data.decode('utf8'),object_pairs_hook=unique,
                             parse_constant=lambda _:check(False))
            check(type(obj) is dict)
            return s.invoke(self.path[4:],obj,header('Idempotency-Key'))
        if self.path=='/v1/health':
            return s.service.health()
        if self.path=='/v1/sessions':
            return s.service.sessions()
        m = re.fullmatch(r'/v1/sessions/([\w-]+)/turns/([\w-]+)',self.path)
        check(m,'NOT_FOUND',404)
        return s.service.turn_status(*m.groups())

    def do_GET(self):
        try:
            obj = self.dispatch()
            code = status(obj)
        except Fault as exc:
            code,obj = exc.status,exc.body()
        except Exception:
            code,obj = 400,Fault().body()
        self.reply(code,obj)

    do_POST = do_GET
