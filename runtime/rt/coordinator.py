import msvcrt
import sqlite3
import threading
from collections import deque
from dataclasses import dataclass,field
from . import delivery,protocol,roles
from .handles import Handles,Fault,check,opaque
from .inspector import AuthorityInspector
from engine import public_api
from engine.public_api import Authority
from . import frozen

SCHEMA = """
PRAGMA secure_delete=ON;
CREATE TABLE binding(role,owner,scope_role,branch,policy,version,fmt,actor_epoch,view_epoch);
CREATE TABLE handles(node TEXT PRIMARY KEY,handle TEXT UNIQUE);
CREATE TABLE turns(turn_id TEXT PRIMARY KEY,raw TEXT,reply TEXT,delivery TEXT,state TEXT,epoch INTEGER,error_code TEXT);
"""


@dataclass
class Job:
    turn: str
    epoch: int
    text: str
    world: int | None
    sync: bool
    memory: bool
    done: threading.Event = field(default_factory=threading.Event)
    result: object = None
    error: object = None

    def invalidate(self):
        self.text = ''
        self.result = None
        self.error = Fault('INVALIDATED',409)
        self.done.set()


class StoreCoordinator:
    def __init__(self,home,spec,profile,mode,factory,limit,budget,hook):
        self.cv = threading.Condition(threading.RLock())
        self.jobs = deque()
        self.current = None
        self.closed = self.switching = False
        self.limit,self.budget,self.factory,self.hook = limit,budget,factory,hook
        self.cache,self.tokens,self.ephemeral = {},{},{}
        self.home,self.spec = home,spec
        existed = roles.validate(home,mode,spec)
        if not existed:
            home.mkdir()
        self.lease = (home/'runtime.lock').open('a+b')
        try:
            msvcrt.locking(self.lease.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.lease.close()
            raise Fault('STORE_BUSY',409)
        try:
            self.db = sqlite3.connect(home/'runtime.db',check_same_thread=False,isolation_level=None)
            self.db.row_factory = sqlite3.Row
            self.db.execute('PRAGMA secure_delete=ON')
            role,scope,policy,version,fmt = spec
            if not existed:
                self.db.executescript(SCHEMA)
                self.db.execute('INSERT INTO binding VALUES(?,?,?,?,?,?,?,0,0)',(role,*scope,policy,version,fmt))
            self.handles = Handles(self.db)
            self.epoch,self.view = self.db.execute('SELECT actor_epoch,view_epoch FROM binding').fetchone()
            self.bump()
            self.model = self.adapter(profile)
            self.a = Authority(home,scope,(self.model.actor_id,'mock-v1'),destination=self.model.destination,
                               policy=policy,actor_instance_epoch=self.epoch)
            self.inspector = AuthorityInspector(self.a,self.handles)
            self.recover()
            self.worker = threading.Thread(target=self.work,daemon=True)
            self.worker.start()
        except BaseException:
            self.release()
            raise

    def adapter(self,profile):
        from .models import PROFILES
        model = self.factory(profile,self.epoch)
        check(model.profile==profile and model.destination==PROFILES[profile] and
              model.epoch==self.epoch and model.actor_id=='mock-'+profile,'MODEL_ID_MISMATCH',409)
        return model

    def release(self):
        for attr in ('model','a','db','lease'):
            item = getattr(self,attr,None)
            if item:
                item.close()

    def bump(self,actor=True):
        self.view += 1
        self.epoch += int(actor)
        self.tokens.clear()
        self.db.execute('UPDATE binding SET actor_epoch=?,view_epoch=?',(self.epoch,self.view))

    def live(self,sid):
        check(not self.closed and sid==self.sid,'SESSION_EXPIRED',401)
        frozen.check_version(public_api.__version__,self.a.meta()['format'])

    def preempt(self,profile=None):
        self.a.cancel()
        self.bump()
        self.cache.clear()
        self.ephemeral.clear()
        self.invalidate_pending()
        self.a._sessions.clear()
        self.a._tickets.clear()
        self.a._spent.clear()
        old = self.model
        old.close()
        self.model = self.adapter(profile or old.profile)
        self.a.actor = self.model.actor_id,'mock-v1'
        self.a.actor_instance_epoch = self.epoch
        self.a.destination = self.model.destination
        self.verification = 'LOADED_UNVERIFIED'

    def invalidate_pending(self):
        for job in list(self.jobs)+([self.current] if self.current else []):
            job.invalidate()
        self.jobs.clear()
        self.db.execute("""UPDATE turns SET state='INVALIDATED',error_code='CANCELLED',
            delivery=CASE WHEN delivery='DELIVERED' THEN delivery ELSE 'ABORTED' END
            WHERE state IN ('QUEUED','RUNNING')""")
        self.cv.notify_all()

    def close(self):
        with self.cv:
            self.closed = True
            self.invalidate_pending()
            self.cache.clear()
            self.tokens.clear()
            self.model.close()
        self.worker.join()
        self.release()

    def reconcile(self,removed=None):
        if removed is None:
            refs = {r[0] for r in self.db.execute('SELECT node FROM handles UNION SELECT raw FROM turns UNION SELECT reply FROM turns')}
            removed = set()
            for k in refs-{None}:
                try:
                    if self.a._own(k)['status']=='DELETED_GAP':
                        removed.add(k)
                except ValueError:
                    removed.add(k)
        if removed:
            self.db.execute('BEGIN')
            try:
                for k in removed:
                    self.db.execute('DELETE FROM handles WHERE node=?',(k,))
                    self.db.execute('DELETE FROM turns WHERE raw=? OR reply=?',(k,k))
                self.db.commit()
            finally:
                self.db.rollback()
            self.db.execute('VACUUM')

    def recover(self):
        self.reconcile()
        for t, in list(self.db.execute("SELECT turn_id FROM turns WHERE state IN ('QUEUED','RUNNING')")):
            try:
                raw,reply,confirmed,ids = delivery.recover(self.a,t)
            except Fault:
                self.finish(t,'INVALIDATED','DELIVERY_ABORTED')
                continue
            state = ('COMMITTED' if ids else 'EMPTY') if ids is not None else 'INVALIDATED'
            self.db.execute('UPDATE turns SET raw=?,reply=?,delivery=?,state=?,error_code=? WHERE turn_id=?',
                (raw,reply,confirmed or 'ABORTED',state,'INTERRUPTED' if ids is None else None,t))

    def links(self):
        return [delivery.TurnLink(*r) for r in self.db.execute(
            'SELECT turn_id,raw,reply,delivery FROM turns WHERE reply IS NOT NULL ORDER BY rowid DESC')]

    def finish(self,t,state,reason=None):
        self.db.execute("""UPDATE turns SET state=?,error_code=?,
          delivery=CASE WHEN delivery='DELIVERED' THEN delivery ELSE 'ABORTED' END WHERE turn_id=?""",(state,reason,t))

    def status(self,t):
        if t in self.ephemeral:
            return dict(turn_id=t,delivery='DELIVERED',write=dict(state='DISABLED'))
        row = self.db.execute('SELECT * FROM turns WHERE turn_id=?',(t,)).fetchone()
        check(row,'TURN_UNAVAILABLE',404)
        write = dict(state=row['state'])
        if row['error_code']:
            write['reason_code'] = row['error_code']
        if row['state']=='COMMITTED':
            ids = self.a.operation_status(t+'/write').get('result',[])
            write['cue_refs'] = [self.handles.issue(k) for k in ids if self.a._visible(k)]
        return dict(turn_id=t,delivery=row['delivery'],write=write)

    def submit(self,sid,text,world,sync,memory):
        with self.cv:
            self.live(sid)
            check(not self.switching and len(self.jobs)<self.limit,'BACKPRESSURE',429)
            j = Job(opaque('t'),self.epoch,text,world,sync,memory)
            if memory:
                self.db.execute("INSERT INTO turns VALUES(?,NULL,NULL,'PENDING','QUEUED',?,NULL)",(j.turn,j.epoch))
            self.jobs.append(j)
            self.cv.notify_all()
        j.done.wait()
        with self.cv:
            self.live(sid)
            self.guard(j)
            if j.error:
                raise j.error
            return j.result

    def guard(self,j):
        check(not self.closed and self.epoch==j.epoch,'INVALIDATED',409)

    def outside(self,j,fn,*args):
        self.cv.release()
        try:
            result = fn(*args)
        finally:
            self.cv.acquire()
            self.guard(j)
        return result

    def advance_to(self,ts):
        with self.cv:
            now = self.a.world_clock()
            check(type(ts) is int and now<=ts<=2**63-1,'WORLD_TIME')
            if ts>now:
                self.a.advance_to(ts)
                self.bump(False)
                self.cache.clear()

    def work(self):
        with self.cv:
            while True:
                self.cv.wait_for(lambda:self.closed or self.jobs)
                if self.closed:
                    return
                self.current = j = self.jobs.popleft()
                try:
                    self.execute(j)
                except Exception as exc:
                    if self.epoch==j.epoch and not self.closed:
                        self.failure(j,exc)
                finally:
                    j.text = ''
                    if j.memory:
                        self.a._sessions.clear()
                        self.a._tickets.clear()
                    j.done.set()
                    self.current = None
                    self.cv.notify_all()
                    del j

    def failure(self,j,exc):
        if not j.result:
            j.error = exc if isinstance(exc,Fault) else Fault('PROTOCOL_REJECTED')
        if j.memory:
            if j.result and str(exc)=='BUDGET_EXHAUSTED':
                self.finish(j.turn,'CAPACITY_REJECTED','BUDGET_EXHAUSTED')
            else:
                self.finish(j.turn,'FAILED',exc.code if isinstance(exc,Fault) else 'FAILED')
            if j.result and j.sync:
                j.result.update(self.status(j.turn),view_epoch=self.view)

    def infer(self,j,a,phase,token,rows,bounds,adapter=None):
        model = adapter or self.model
        read = phase=='read'
        prompt = roles.PROMPTS
        instruction = prompt['reader'] if read else '\n'.join(prompt[k] for k in ('writer','anchors','lookup'))+roles.EXT['explicit_supersede']
        for step in range(4 if read else 3):
            request = dict(actor_id=model.actor_id,actor_epoch=j.epoch,destination=a.destination,
                           persona=self.persona['persona'],prompt=instruction,records=[dict(r) for r in rows],
                           topic_boundaries=[dict(ref=k,read_only=True,kind='topic_boundary') for k in bounds])
            if j.memory:
                request.update(style=dict(self.persona['style']),defaults=dict(self.persona['defaults']))
            identity,obj = self.outside(j,model.infer,phase,request,step)
            check(identity==model.actor_id,'MODEL_ID_MISMATCH',409)
            query = protocol.query(obj)
            if query is None:
                return obj
            check(step<(3 if read else 2))
            rows.extend(a.read(token,query) if read else a.read_during_write(token,query))

    def execute(self,j):
        if not j.memory:
            self.isolated(j)
            return
        a,t = self.a,j.turn
        if j.world is not None:
            self.advance_to(j.world)
        raw = a.record(j.text,op_id=t+'/raw')
        self.hook('raw')
        self.bump(False)
        self.db.execute('UPDATE turns SET raw=? WHERE turn_id=?',(raw,t))
        bounds = [k for k,_,_ in self.inspector.boundaries(self.minutes)]
        tok,rows,budget = delivery.assemble(a,self.links(),raw,bounds,self.budget)
        obj = protocol.answer(self.infer(j,a,'read',tok,rows,bounds),rows)
        self.verification = 'VERIFIED'
        reply = delivery.deliver(a,t,tok,obj,self.hook)
        self.db.execute("UPDATE turns SET reply=?,delivery='DELIVERED' WHERE turn_id=?",(reply,t))
        j.result = self.response(t,obj,budget,self.handles.issue(raw),self.handles.issue(reply),True)
        if not j.sync:
            j.done.set()
        self.db.execute("UPDATE turns SET state='RUNNING' WHERE turn_id=?",(t,))
        tok,rows = a.begin_write([raw])
        batch = protocol.proposals(self.infer(j,a,'write',tok,rows,[]),raw,rows)
        for item in batch:
            if 'supersedes' in item:
                check(a._own(item['supersedes'])['type']=='cue')
        ticket = a.seal(tok)
        self.outside(j,self.hook,'sealed')
        ids = a.admit(ticket,t+'/write',batch)
        if ids:
            self.bump(False)
        self.finish(t,'COMMITTED' if ids else 'EMPTY')
        if j.sync:
            j.result.update(self.status(t),view_epoch=self.view)

    def response(self,t,obj,budget,user,reply,memory):
        return dict(turn_id=t,user_ref=user,delivery='DELIVERED',memory_enabled=memory,
                    view_epoch=self.view,context_budget=budget,write=dict(state='QUEUED' if memory else 'DISABLED'),
                    reply=dict(ref=reply,text=obj['utterance'],disposition=obj['disposition'],
                               trace_available=memory,claim_count=len(obj['claims'])))

    def isolated(self,j):
        import tempfile
        from contextlib import closing
        with tempfile.TemporaryDirectory() as tmp:
            with closing(Authority(tmp,self.spec[1],self.a.actor,destination=self.model.destination,
                                   actor_instance_epoch=j.epoch)) as a:
                if j.world:
                    a.advance_to(j.world)
                raw = a.record(j.text,op_id=j.turn+'/raw')
                tok,rows,budget = delivery.assemble(a,[],raw,[],self.budget)
                with closing(self.adapter(self.model.profile)) as adapter:
                    obj = protocol.answer(self.infer(j,a,'read',tok,rows,[],adapter),rows)
                delivery.deliver(a,j.turn,tok,obj,lambda _:None)
                self.verification = 'VERIFIED'
        self.ephemeral[j.turn] = True
        j.result = self.response(j.turn,obj,budget,opaque(),opaque(),False)
