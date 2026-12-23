import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager,redirect_stderr
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from rt import frozen,roles,delivery,protocol
from rt.handles import Fault
from rt.service import RuntimeService
from rt.models import MockModelAdapter
from rt.http_api import LocalServer
from rt.inspector import B1
from engine import public_api

ROOT = frozen.ROOT
SECRET = '百合私密Zebra993517'
SAY = '🪐𠮷好呀'


class Detected(Exception):
    pass


def probe(n,condition):
    if not condition:
        raise Detected(n)


def ok(r):
    assert r.get('ok'),r
    return r


def error(r):
    return r.get('error',{}).get('code')


def txt(x):
    return json.dumps(x,ensure_ascii=False)


@contextmanager
def fixture(**opts):
    with tempfile.TemporaryDirectory() as d, RuntimeService(d,**opts) as s:
        sid = ok(s.load_role('neutral_ref','fixture',write_mode='sync'))['session_id']
        yield s,sid,s._session(sid)


def change(s,x,c,h,action,**kw):
    return ok(s.correct_or_revoke(x,h,action,c.view,**kw))


def purge(s,x,c,h):
    p = change(s,x,c,h,'purge',phase='preview')
    assert set(p)=={'ok','view_epoch','affected','scope','confirm_token','expires_in'}
    out = change(s,x,c,h,'purge',phase='commit',confirm_token=p['confirm_token'])
    assert out['erased'] and out['refresh_required']
    assert error(s.correct_or_revoke(x,h,'purge',c.view,phase='commit',confirm_token=p['confirm_token']))
    return p


def wait_for(c):
    with c.cv:
        assert c.cv.wait_for(lambda:not c.current and not c.jobs,10)


def binding():
    # Same-size byte substitution at the reader boundary, no changes to frozen files.
    read = Path.read_bytes
    def corrupt(p):
        b = read(p)
        return b[:-1]+bytes([b[-1]^1]) if p.name=='persona.md' else b
    with patch.object(Path,'read_bytes',corrupt):
        try:
            frozen.verify()
        except RuntimeError as e:
            assert str(e)=='FROZEN_MISMATCH'
        else:
            probe(1,False)
    try:
        frozen.check_version('3.2.0',33)
    except RuntimeError:
        pass
    else:
        probe(2,False)
    with fixture() as (s,x,c):
        assert error(s.load_role('neutral_ref','missing',open_mode='open_existing'))=='STORE_NOT_FOUND'
        assert error(s.load_role('neutral_ref','fixture',open_mode='create_only'))=='STORE_EXISTS'
        probe(3,error(s.load_role('neutral_ref','fixture',policy='Q0'))=='STORE_BINDING_MISMATCH')
        probe(4,error(s.load_role('library_ref','fixture'))=='STORE_BINDING_MISMATCH')
        assert error(s.load_role('neutral_ref','fixture',branch_id='other'))=='STORE_BINDING_MISMATCH'
        probe(5,c.persona.get('defaults')=={'language':'zh'} and c.persona.get('style')=={'voice':'简明','address':'你'})
        # Do not open a store even if the path check is disabled.
        try:
            roles.location(s.root,'../evil')
        except Fault:
            pass
        else:
            probe(6,False)
        assert ok(s.load_role('library_ref','other',policy='Q1_24'))['policy']=='Q1_24'
        assert ok(s.load_role('neutral_ref','fixture',open_mode='open_existing'))['session_id']!=x
        with RuntimeService(s.root) as other:
            assert error(other.load_role('neutral_ref','fixture'))=='STORE_BUSY'
        with patch.object(public_api,'__version__','9'):
            assert error(s.health())=='SERVICE_UNAVAILABLE'
            assert error(s.inspect_view(c.sid,['active_cues']))=='SERVICE_UNAVAILABLE'


def context():
    with fixture() as (s,x,c):
        a = c.a
        r = ok(s.chat_turn(x,SECRET))
        link, = c.links()
        raw = a.record('保留当前')
        token,rows,m = delivery.assemble(a,[link],raw,[],8000)
        probe(7,list(a._sessions[token].seen)==[link.user_ref,link.reply_ref,raw] and len(rows)==3)
        assert m==dict(recent_available=1,recent_sent=1,dropped_bytes=0)
        bad = delivery.TurnLink(link.turn_id,None,link.reply_ref,'DELIVERED')
        token,rows,m = delivery.assemble(a,[bad],raw,[],8000)
        probe(8,len(rows)==1 and m['recent_sent']==0)
        _,rows,m = delivery.assemble(a,[link],raw,[],1)
        probe(9,[q['text'] for q in rows]==['保留当前'] and m['dropped_bytes']==len((SECRET+r['reply']['text']).encode()))
        assert m['recent_available']==1 and m['recent_sent']==0


def claim(req):
    k = req['records'][0]['ref']
    return dict(utterance=SAY,disposition='ANSWER',claims=[dict(span=[0,2],refs=[k]),dict(span=[2,4],refs=[k])])


def protocols():
    for i,step in [(10,{'search':['猫','狗']}),(11,{'search':['猫　狗']})]:
        try:
            protocol.query(step)
        except Fault:
            continue
        probe(i,False)
    with fixture() as (s,x,c):
        def bad(req):
            obj = claim(req)
            obj['claims'][1]['span'] = [1,3]
            return obj
        c.model.reader = [bad]
        probe(12,error(s.chat_turn(x,'冲突'))=='BAD_REQUEST')
        c.model.reader = [lambda req:dict(utterance='字',disposition='ANSWER',claims=[dict(span=[0,2],refs=[req['records'][0]['ref']])])]
        assert error(s.chat_turn(x,'越界'))=='BAD_REQUEST'
        c.model.reader = [{'search':['一']},{'search':['二']},{'search':['三']},claim]
        r = ok(s.chat_turn(x,'一二三'))
        probe(13,c.a.operation_status(r['turn_id']+'/confirm').get('result')=='DELIVERED')
        t = ok(s.trace_source(x,r['reply']['ref']))
        assert [i['reply_excerpt'] for i in t['claims']]==['🪐𠮷','好呀']
        assert all(i['sources'][0]['relation']=='DIRECT_CLAIM' and not i['semantic_verified'] for i in t['claims'])
        c.model.writer = [{'search':['两 个']}]
        assert ok(s.chat_turn(x,'测试'))['write']['state']=='FAILED'
    with fixture() as (s,x,c):
        def restrict(phase):
            if phase=='delivered':
                c.a.restrict(c.a.ledger(1)[-1]['ref'],'forbid_mention')
        c.hook = restrict
        r = s.chat_turn(x,'确认失败')
        probe(14,error(r)=='DELIVERY_ABORTED' and '我在听' not in txt(r))
        assert c.a.db.execute('SELECT state FROM deliveries').fetchone()[0]=='ABORTED'


def isolated():
    calls = []
    def factory(p,e):
        return MockModelAdapter(p,e,observe=lambda phase,req:calls.append((phase,req)))
    with fixture(factory=factory) as (s,x,c):
        ok(s.chat_turn(x,SECRET))
        calls.clear()
        rev = c.a.meta()['data_revision']
        made = []
        original = tempfile.TemporaryDirectory
        def create():
            td = original()
            made.append(Path(td.name))
            return td
        with patch.object(tempfile,'TemporaryDirectory',create):
            r = ok(s.chat_turn(x,'本轮',False,world_ts=100))
        probe(15,SECRET not in txt(calls) and len(calls)==1 and calls[0][0]=='read' and len(calls[0][1]['records'])==1)
        probe(16,rev==c.a.meta()['data_revision'] and c.a.world_clock()==0)
        assert r['write']['state']=='DISABLED' and made and not any(p.exists() for p in made)


def views():
    with fixture() as (s,x,c):
        a = c.a
        probe(17,not hasattr(c.inspector,'execute') or not c.inspector.execute('SELECT 1'))
        assert error(s.inspect_view(x,['active_cues'],sql='SELECT 1'))=='BAD_REQUEST'
        with c.inspector.snapshot() as v:
            assert v.db.execute('PRAGMA query_only').fetchone()[0]==1
        r = ok(s.chat_turn(x,SECRET))
        ref = r['reply']['ref']
        t = ok(s.trace_source(x,ref))
        assert t['status']=='NO_CLAIM' and t['claims']==[] and t['exposed_only'][0]['relation']=='EXPOSED_ONLY'
        cue = r['write']['cue_refs'][0]
        assert ok(s.trace_source(x,cue))['claims'][0]['sources'][0]['relation']=='DERIVED_SOURCE'
        k = c.handles.resolve(r['user_ref'])
        ticket = a.seal(a.begin_write([k])[0])
        batch = [dict(op=op,kind=kind,text='测试',ttl=100,claimed_source_refs=[k])
                 for op,kind in [('candidate','preference'),('reflection','reflection')]]
        cand,_ = a.admit(ticket,'fixtures',batch)
        v = ok(s.inspect_view(x,['active_cues',*B1]))
        probe(19,[u['ref'] for u in v['sections']['active_cues']]==[cue])
        probe(20,v['unavailable_sections']==list(B1) and all(v['sections'][i]==[] for i in B1))
        change(s,x,c,c.handles.issue(cand),'correct',mode='confirm_candidate',replacement_text='测试')
        assert a.ledger(4)[0]['text']=='测试'
        change(s,x,c,r['user_ref'],'revoke')
        t = ok(s.trace_source(x,ref))
        probe(18,t==dict(ok=True,status='UNAVAILABLE',claims=[],view_epoch=c.view))
        assert not ok(s.inspect_view(x,['active_cues']))['sections']['active_cues']
        assert not a.read(a.begin_read([])[0],'Zebra') and not a.history()
        calls = []
        c.model.observe = lambda ph,q:calls.append(q)
        c.model.reader = [{'search':['Zebra']}]
        ok(s.chat_turn(x,'再次测试'))
        assert SECRET not in txt(calls) and not c.cache


def topics():
    with fixture() as (s,x,c):
        def active():
            return ok(s.inspect_view(x,['topic_boundaries']))['sections']['topic_boundaries']
        ok(s.chat_turn(x,'今天别聊苹果',world_ts=1))
        assert active()[0]['until_world_ts']==57600000000
        c.advance_to(57600000000)
        probe(21,not active())
        ok(s.chat_turn(x,'先不要提香蕉'))
        assert active()
        ok(s.chat_turn(x,'我想聊香蕉'))
        probe(22,not active())
        assert error(s.chat_turn(x,'倒退',world_ts=1))=='WORLD_TIME'
        y = ok(s.load_role('neutral_ref','utc',timezone='UTC',write_mode='sync'))['session_id']
        ok(s.chat_turn(y,'今天不聊天气',world_ts=1))
        assert ok(s.inspect_view(y,['topic_boundaries']))['sections']['topic_boundaries'][0]['until_world_ts']==86400000000


def rights():
    with fixture() as (s,x,c):
        h = ok(s.chat_turn(x,'原话'))['user_ref']
        k = c.handles.resolve(h)
        out = change(s,x,c,h,'correct',replacement_text='更正')
        probe(23,out['multi_tx_conservative'] and c.a._own(k)['body']=='原话' and c.a._own(c.handles.resolve(out['user_ref']))['body']=='更正')
        h = out['user_ref']
        out = change(s,x,c,h,'restrict',restriction='deleted')
        probe(24,out['erased'] is False and out['access']=={'local':False,'external':False})
        probe(25,error(s.correct_or_revoke(x,h,'purge',c.view,phase='commit'))=='CONFIRMATION_REQUIRED')
        purge(s,x,c,h)
        r = ok(s.chat_turn(x,SECRET))
        old = c.view
        ok(s.trace_source(x,r['reply']['ref']))
        with ThreadPoolExecutor(1) as pool:
            pool.submit(purge,s,x,c,r['user_ref']).result(10)
        probe(26,all(SECRET.encode() not in p.read_bytes() for p in c.home.glob('*.db')) and
              c.a.db.execute("SELECT count(*) FROM nodes WHERE status='BROKEN'").fetchone()[0]==0)
        assert c.view==old+1 and ok(s.trace_source(x,r['reply']['ref']))['status']=='UNAVAILABLE'
        assert not ok(s.inspect_view(x,['active_cues']))['sections']['active_cues']
        h = ok(s.chat_turn(x,'冲突'))['user_ref']
        probe(27,error(s.correct_or_revoke(x,h,'revoke',c.view-1))=='VIEW_EPOCH_CONFLICT')
