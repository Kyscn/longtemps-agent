"""Trusted host API. Never hand the authority or a session object to an actor."""
import sqlite3
import threading
import time
import secrets
from contextlib import contextmanager
from pathlib import Path
from .schema_v3 import DDL,registered,guard
from .erasure import Maintenance
from .world_state import World
from .operations import Operations
from collections import Counter
import weakref
_stores=weakref.WeakSet()
from .ledger_views import Views,need,string
from .write_session import Sessions,WriteTicket

__version__='3.2.0'
_lock=threading.RLock()
_local=threading.local()

class Authority(Sessions,Views,Operations,World,Maintenance):
    def __init__(self,home,scope,actor,*,destination='local',policy='Q1',monotonic_clock=time.monotonic_ns,real_utc_clock=time.time_ns,actor_instance_epoch=0):
        need(len(scope)==3 and len(actor)==2 and all(string(x,128) for x in (*scope,*actor)))
        need(destination in ('local','external') and policy in ('Q0','Q1','Q2','Q1_24'))
        self.scope,self.actor,self.destination=tuple(scope),tuple(actor),destination
        self.monotonic_clock,self.real_utc_clock,self.policy=monotonic_clock,real_utc_clock,policy
        self.authority_boot_id,self.connection_id=secrets.token_hex(16),secrets.token_hex(16)
        self.actor_instance_epoch=actor_instance_epoch
        self.stats=Counter()
        self._stamp=None
        self._advancing=False
        self._dirty=set()
        self._sessions,self._tickets,self._spent={},{},{}
        self._hook=lambda state:None
        self.home=Path(home).absolute() if home else None
        self.ix=None
        if self.home:
            self.home.mkdir(exist_ok=True,parents=True)
        self.db=None
        try:
            with self._exclusive():
                self.db=db=sqlite3.connect(self.home/'authority.db' if home else ':memory:',
                    isolation_level=None,check_same_thread=False,cached_statements=0,timeout=5)
                db.row_factory=sqlite3.Row
                for pragma in ('foreign_keys=ON','journal_mode=DELETE','synchronous=FULL','secure_delete=ON','temp_store=MEMORY','recursive_triggers=ON'):
                    db.execute('PRAGMA '+pragma)
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    db.executescript('BEGIN EXCLUSIVE;'+DDL)
                    db.execute("INSERT INTO meta(data_revision,auth_epoch,cancellation_generation,seq,state,generation,policy) VALUES(0,0,0,0,'ACTIVE',0,?)",(policy,))
                    db.commit()
                registered(db)
                need(self.meta()['policy']==policy,'policy')
                need(self.meta()['format']==32,'FORMAT')
                _stores.add(self)
                self.recover()
                self.resume()
        except BaseException:
            self.close()
            raise

    def world_clock(self):
        return self.meta()['world_time']

    def forget(self,keys):
        for store in list(_stores):
            if store is self or self.home and self.home==store.home:
                for cache in (store._sessions,store._tickets,store._spent):
                    for token,item in list(cache.items()):
                        if not keys.isdisjoint(item.seen if cache is store._sessions else dict(item.exposure)):
                            del cache[token]

    def close(self):
        _stores.discard(self)
        try:
            if self.db is not None:
                self.db.close()
        finally:
            if self.ix is not None:
                self.ix.close()
        self._sessions.clear()
        self._tickets.clear()
        self._spent.clear()

    @contextmanager
    def _exclusive(self):
        with _lock:
            if not self.home:
                yield
                return
            depths=vars(_local).setdefault('depths',{})
            home=self.home.resolve()
            if home in depths:
                depths[home]+=1
                try:
                    yield
                finally:
                    depths[home]-=1
                return
            import msvcrt
            with (self.home/'authority.lock').open('a+b') as lock:
                lock.seek(0)
                end=self.monotonic_clock()+5000000000
                while True:
                    try:
                        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                        break
                    except OSError:
                        need(self.monotonic_clock()<end,'DEADLINE_EXCEEDED')
                        time.sleep(.01)
                depths[home]=1
                try:
                    yield
                finally:
                    del depths[home]
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)

    def meta(self):
        return self.db.execute('SELECT * FROM meta').fetchone()

    @contextmanager
    def _tx(self,mode,plan=False,on_commit=None,business=True):
        with self._exclusive():
            db=self.db
            self.recover()
            self.resume()
            self._dirty=set()
            registered(db)
            before=db.total_changes
            db.set_authorizer(guard(mode))
            try:
                db.execute('BEGIN' if mode=='read' else 'BEGIN EXCLUSIVE')
                yield
                changed=db.total_changes!=before
                if changed:
                    if business:
                        db.execute('UPDATE meta SET data_revision=data_revision+1')
                    if self._dirty:
                        db.execute("UPDATE meta SET index_state='INDEX_DIRTY',index_revision=index_revision+1")
                    self._hook('PRE_COMMIT')
                db.commit()
                if on_commit and (changed or mode=='read'):
                    on_commit()
            finally:
                db.set_authorizer(None)
                db.rollback()
            if changed:
                self._hook('ACCESS_REVOKED' if plan else 'POST_COMMIT')
                if self._dirty and not plan:
                    self.increment(self._dirty)
                if plan:
                    self.recover()

    def _touch(self,k):
        if self.db.execute("SELECT type FROM nodes WHERE id=?",(k,)).fetchone()[0] in ('raw','decision','cue'):
            self._dirty.add(k)

    def _insert(self,typ,kind,body,until=None,slot=None,self_report=False):
        k={'raw':'r','decision':'u','cue':'d','reply':'s','candidate':'c','reflection':'f'}[typ]+secrets.token_hex(12)
        self.db.execute('UPDATE meta SET seq=seq+1')
        self.db.execute("""INSERT INTO nodes(id,seq,owner,role,branch,type,kind,body,until_world_ts,slot,self_report,created_world_ts)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",(k,self.meta()['seq'],*self.scope,typ,kind,body,until,slot,int(self_report),self.world_clock()))
        self._touch(k)
        return k

    def record(self,text,*,self_report=False,op_id=None):
        need(type(self_report)==bool)
        with self._tx('host'):
            key,sig,prior=self.operation(op_id,'record',[text,self_report])
            if prior:
                return prior
            k=self._insert('raw','user',string(text,65536),self_report=self_report)
            self.receipt(key,'record',sig,k,k)
            return k

    def _status(self,k,status):
        self._touch(k)
        self.db.execute('UPDATE nodes SET status=? WHERE id=?',(status,k))
        if k.startswith("d"): self.db.execute('UPDATE cue_metadata SET status=? WHERE cue_id=?',(status,k))

    def confirm(self,k,event,statement,previous=None):
        with self._tx('host'):
            r=self._own(k)
            e=self._own(event)
            need(r['type']=='candidate' and self._visible(k),'candidate')
            need(e['type']=='raw' and self._visible(event) and e['seq']>r['seq'] and statement==r['body'],'confirmation')
            seen={event,k}
            if previous:
                need(self._own(previous)['type']=='decision' and self._visible(previous))
                self._status(previous,'superseded')
                seen.add(previous)
            self._status(k,'confirmed')
            new=self._insert('decision',r['kind'],statement)
            self._edges(new,{event},{event})
            self.db.executemany('INSERT INTO artifact_exposures VALUES(?,?)',[(new,i) for i in sorted(seen-{event})])
            return new

    def expire(self):
        with self._tx('host'):
            return self.expire_at(self.world_clock())

    def restrict(self,k,flag):
        need(flag in ('deleted','forbid_use','forbid_mention','forbid_external_send'))
        with self._tx('host'):
            self._own(k)
            if flag!='forbid_external_send':
                self._touch(k)
            self.db.execute('UPDATE nodes SET '+flag+'=1 WHERE id=?',(k,))
            self.db.execute('UPDATE meta SET auth_epoch=auth_epoch+1')

    def revoke(self,k,reason,*,_status='revoked'):
        with self._tx('host'):
            need(self._own(k)['status']=='active')
            self._status(k,_status)
            self.db.execute('UPDATE nodes SET forbid_use=1,reason=? WHERE id=?',(string(reason,256),k))
            self.db.execute('UPDATE meta SET auth_epoch=auth_epoch+1')

    def refute(self,k,reason):
        self.revoke(k,reason,_status='refuted')

    def cancel(self):
        with self._tx('host',business=False):
            self.db.execute('UPDATE meta SET cancellation_generation=cancellation_generation+1')

    def cue_quota_status(self,op='cue',kind='PROSPECTIVE'):
        need(self.policy in ('Q1','Q1_24'))
        with self._tx('read'):
            m=self.meta()
            cap=24 if self.policy=='Q1_24' and op=='cue' and kind=='PROSPECTIVE' else 12
            count=self.db.execute("""SELECT count(*) FROM nodes WHERE owner=? AND role=? AND branch=?
                AND type=? AND kind=? AND status='active'
                AND (until_world_ts IS NULL OR until_world_ts>?)""",
                (*self.scope,op,kind,self.world_clock())).fetchone()[0]
            return dict(policy=self.policy,op=op,kind=kind,cap=cap,active_count=count,
                        remaining=max(0,cap-count),data_revision=m['data_revision'])
