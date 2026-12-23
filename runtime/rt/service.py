import inspect
import threading
import time
from functools import wraps
from pathlib import Path
from . import frozen,roles
from .handles import Fault,check,opaque
from .models import MockModelAdapter,PROFILES
from .coordinator import StoreCoordinator
from engine.ledger_views import string,wire

UNSET = object()
MODES = ('sync','background_serial')


def endpoint(fn):
    signature = inspect.signature(fn)
    @wraps(fn)
    def api(self,*args,**kwargs):
        try:
            signature.bind(self,*args,**kwargs)
            return dict(ok=True,**fn(self,*args,**kwargs))
        except Fault as exc:
            return exc.body()
        except (ValueError,TypeError,KeyError,OverflowError):
            return Fault().body()
        except Exception:
            return Fault('SERVICE_UNAVAILABLE',503).body()
    return api


class RuntimeService:
    def __init__(self,root,*,factory=MockModelAdapter,queue_limit=8,budget=8192,
                 drain_seconds=1.0,hook=lambda _:None):
        frozen.verify()
        check(type(queue_limit) is int and queue_limit>0 and type(budget) is int and budget>=0)
        self.root = Path(root).resolve()
        self.root.mkdir(exist_ok=True,parents=True)
        self.lock = threading.RLock()
        self.stores = {}
        self.options = factory,queue_limit,budget,hook
        self.drain_seconds = drain_seconds

    def close(self):
        with self.lock:
            for c in self.stores.values():
                c.close()
            self.stores.clear()

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()

    def _session(self,sid):
        with self.lock:
            for c in self.stores.values():
                if isinstance(sid,str) and c.sid==sid:
                    return c
        raise Fault('SESSION_EXPIRED',401)

    @endpoint
    def load_role(self,role_id,store_id,model_profile='local_4b',policy='Q1',memory_enabled=True,
                  write_mode='background_serial',branch_id='main',open_mode='open_or_create',timezone='Asia/Shanghai'):
        frozen.verify()
        role,persona = roles.pack(role_id)
        spec = roles.binding(role_id,branch_id,policy)
        home = roles.location(self.root,store_id)
        minutes = roles.offset(timezone)
        check(model_profile in PROFILES and write_mode in MODES and type(memory_enabled) is bool)
        with self.lock:
            c = self.stores.get(home)
            if c is None:
                c = StoreCoordinator(home,spec,model_profile,open_mode,*self.options)
                self.stores[home] = c
            with c.cv:
                if hasattr(c,'sid'):
                    roles.validate(home,open_mode,spec)
                    c.preempt(model_profile)
                c.role,c.persona,c.minutes = role,persona,minutes
                c.memory,c.mode = memory_enabled,write_mode
                c.sid,c.verification = opaque('s'),'LOADED_UNVERIFIED'
                return dict(session_id=c.sid,role=dict(role),policy=policy,model=dict(profile=model_profile,
                    id=c.model.actor_id,destination=c.model.destination,actor_epoch=c.epoch,verification=c.verification),
                    memory_enabled=c.memory,write_mode=c.mode,view_epoch=c.view,state='READY',versions=dict(frozen.VERSIONS))

    @endpoint
    def chat_turn(self,session_id,text,memory_enabled=UNSET,write_mode=UNSET,world_ts=UNSET):
        c = self._session(session_id)
        string(text,65536)
        check(len(wire(text))<=65000,'INPUT_TOO_LARGE')
        check(memory_enabled is UNSET or type(memory_enabled) is bool)
        check(write_mode is UNSET or write_mode in MODES)
        check(world_ts is UNSET or type(world_ts) is int and 0<=world_ts<2**63)
        return c.submit(session_id,text,None if world_ts is UNSET else world_ts,
                        (c.mode if write_mode is UNSET else write_mode)=='sync',
                        c.memory if memory_enabled is UNSET else memory_enabled)

    @endpoint
    def inspect_view(self,session_id,sections,limit=50,cursor=0):
        c = self._session(session_id)
        with c.cv:
            c.live(session_id)
            return dict(view_epoch=c.view,**c.inspector.project(sections,limit,cursor,c.minutes))

    @endpoint
    def trace_source(self,session_id,target_ref):
        c = self._session(session_id)
        with c.cv:
            c.live(session_id)
            return dict(view_epoch=c.view,**c.inspector.trace(c.handles.resolve(target_ref)))

    @endpoint
    def correct_or_revoke(self,session_id,target_ref,action,expected_view_epoch,**fields):
        c = self._session(session_id)
        with c.cv:
            c.live(session_id)
            check(type(expected_view_epoch) is int)
            check(expected_view_epoch==c.view,'VIEW_EPOCH_CONFLICT',409)
            key = c.handles.resolve(target_ref)
            check(key,'SOURCE_UNAVAILABLE',404)
            row = c.inspector.node(key,management=action=='purge')
            typ = row['type']
            a = c.a
            if action=='purge':
                phase = fields.get('phase')
                if phase=='preview':
                    check(set(fields)=={'phase'})
                    _,counts = c.inspector.preview(key)
                    token = opaque('p')
                    c.tokens[token] = (session_id,target_ref,c.view,time.monotonic()+60)
                    return dict(affected=counts,scope='dependency_and_exposure_closure',
                                confirm_token=token,expires_in=60,view_epoch=c.view)
                check(phase=='commit' and fields.keys()<={'phase','confirm_token'})
                proof = c.tokens.pop(fields.get('confirm_token'),None)
                check(proof and proof[:3]==(session_id,target_ref,c.view) and proof[3]>time.monotonic(),
                      'CONFIRMATION_REQUIRED',409)
                ids,_ = c.inspector.preview(key)
            elif action=='correct':
                check(fields.keys()<={'replacement_text','mode'})
                text = string(fields.get('replacement_text'),65536)
                mode = fields.get('mode','user_statement')
                check(mode=='user_statement' or mode=='confirm_candidate' and typ=='candidate' and row['body']==text)
            elif action=='revoke':
                check(fields.keys()<={'reason_code'})
                roles.identifier(fields.get('reason_code','user'))
            elif action=='restrict':
                check(set(fields)=={'restriction'} and fields['restriction'] in ('deleted','forbid_external_send','forbid_mention'))
            else:
                raise Fault()
            c.preempt()
            out = dict(view_epoch=c.view,actor_epoch=c.epoch,refresh_required=True,erased=False)
            if action=='purge':
                a.purge(key,category='root' if typ=='raw' else 'derived',mode='erase')
                c.reconcile(ids)
                out['erased'] = True
            elif action=='correct':
                if mode=='user_statement':
                    a.revoke(key,'corrected')
                event = a.record(text,op_id=opaque('correction')+'/raw')
                out.update(multi_tx_conservative=True,user_ref=c.handles.issue(event))
                if mode=='confirm_candidate':
                    out['decision_ref'] = c.handles.issue(a.confirm(key,event,text))
            elif action=='restrict':
                a.restrict(key,fields['restriction'])
                out['access'] = c.inspector.access(key)
            else:
                a.revoke(key,fields.get('reason_code','user'))
            return out

    @endpoint
    def swap_model(self,session_id,model_profile,pending_policy='drain'):
        c = self._session(session_id)
        with c.cv:
            c.live(session_id)
            check(model_profile in PROFILES and pending_policy in ('drain','park'))
            check(not c.switching,'BACKPRESSURE',429)
            epoch = c.epoch
            c.switching = True
            try:
                if pending_policy=='drain':
                    c.cv.wait_for(lambda: c.epoch!=epoch or not (c.current or c.jobs),self.drain_seconds)
                c.live(session_id)
                check(epoch==c.epoch,'INVALIDATED',409)
                old = c.model
                before = dict(model_id=old.actor_id,destination=old.destination,actor_epoch=epoch)
                pending = len(c.jobs)+int(c.current is not None)
                rev = c.a.meta()['data_revision']
                c.preempt(model_profile)
                c.sid = opaque('s')
                after = dict(model_id=c.model.actor_id,destination=c.model.destination,actor_epoch=c.epoch)
                return dict(session_id=c.sid,before=before,after=after,verification=c.verification,view_epoch=c.view,
                    continuity=dict(same_store=True,same_scope=True,authority_data_unchanged=c.a.meta()['data_revision']==rev,
                        old_context_cleared=old.closed and not old.context,pending_writes=pending,
                        visibility_change=old.destination!=c.model.destination))
            finally:
                c.switching = False

    @endpoint
    def health(self):
        versions = frozen.verify()
        with self.lock:
            for c in self.stores.values():
                with c.cv, c.inspector.snapshot():
                    pass
        return dict(state='READY',frozen_files=18,frozen='PASS',versions=versions)

    @endpoint
    def sessions(self):
        rows = []
        with self.lock:
            for c in self.stores.values():
                with c.cv:
                    c.live(c.sid)
                    rows.append(dict(session_id=c.sid,role_id=c.role['id'],model_profile=c.model.profile,
                        destination=c.model.destination,verification=c.verification,view_epoch=c.view,
                        memory_enabled=c.memory,write_mode=c.mode))
        return dict(sessions=rows)

    @endpoint
    def turn_status(self,session_id,turn_id):
        c = self._session(session_id)
        with c.cv:
            c.live(session_id)
            return dict(view_epoch=c.view,**c.status(turn_id))
