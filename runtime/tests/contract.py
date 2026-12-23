import json
import secrets
from rt.handles import Fault,public_text
import re
from .scenarios import fixture,ok,SECRET,error,RuntimeService
import tempfile
from rt.frozen import ROOT,sha

FILE = ROOT/'contracts/runtime/api_v1.json'
PIN = '3a643c4be26ea959061dc69eaf97f9f3fc3d778b7d3d8bd6484d8a3b0bfc26f2'


def matches(v,s):
    if 'oneOf' in s:
        return sum(matches(v,item) for item in s['oneOf'])==1
    if 'enum' in s:
        return any(type(v)==type(w) and v==w for w in s['enum'])
    kind = {int:'integer',dict:'object',str:'string',bool:'boolean',list:'array',type(None):'null'}[type(v)]
    if kind not in s['type']:
        return False
    if kind=='object' and 'properties' in s:
        return (set(s['required'])<=v.keys()<=s['properties'].keys() and
                all(matches(x,s['properties'][k]) for k,x in v.items()))
    if kind=='array':
        return s.get('minItems',0)<=len(v)<=s.get('maxItems',len(v)) and all(matches(x,s['items']) for x in v)
    if kind=='string':
        return bool(s.get('minLength',0)<=len(v)<=s.get('maxLength',len(v)) and re.search(s.get('pattern',''),v))
    if kind=='integer':
        return s.get('minimum',v)<=v<=s.get('maximum',v)
    return True


def contract():
    assert sha(FILE.read_bytes())==PIN
    spec = json.loads(FILE.read_bytes())
    routes = {r['sdk']:r for r in spec['routes']}
    seen = set()
    with fixture() as (s,_,c):
        def call(name,**kw):
            route = routes[name]
            assert not route['request'] or matches(kw,route['request']),name
            response = ok(getattr(s,name)(**kw))
            assert matches(response,route['response']),name
            seen.add(name)
            return response
        x = call('load_role',role_id='neutral_ref',store_id='fixture',write_mode='sync')['session_id']
        empty = dict(session_id=x,target_ref='')
        assert not matches(empty,routes['trace_source']['request'])
        rejected = s.trace_source(**empty)
        assert matches(rejected,spec['error']) and error(rejected)=='BAD_REQUEST'
        assert call('trace_source',session_id=x,target_ref='?')['status']=='UNAVAILABLE'
        call('health')
        call('sessions')
        r = call('chat_turn',session_id=x,text=SECRET)
        call('turn_status',session_id=x,turn_id=r['turn_id'])
        call('trace_source',session_id=x,target_ref=r['reply']['ref'])
        call('inspect_view',session_id=x,sections=['active_cues','directory'])
        h = r['user_ref']
        for action,fields in [('correct',dict(replacement_text='新记录')),('restrict',dict(restriction='forbid_external_send')),
                              ('revoke',{}),('purge',dict(phase='preview'))]:
            out = call('correct_or_revoke',session_id=x,target_ref=h,action=action,expected_view_epoch=c.view,**fields)
            h = out.get('user_ref',h)
        call('correct_or_revoke',session_id=x,target_ref=h,action='purge',phase='commit',
             confirm_token=out['confirm_token'],expected_view_epoch=c.view)
        call('trace_source',session_id=x,target_ref=h)
        call('swap_model',session_id=x,model_profile='cloud_b')
        assert matches(s.chat_turn(x,'旧会话'),spec['error'])
        assert len(seen)==len(routes)==9


def public_boundaries():
    # Exercise the same value as user text, model answer, claim and derived evidence.
    with fixture() as (s,x,c):
        url = 'https://github.com/Kyscn/longtemps-agent'
        han = '汉'*43
        for value in [url,han,'http://example.com/notes']:
            def echo(req):
                return dict(disposition='ANSWER',utterance=value,claims=[
                    dict(span=[0,len(value)],refs=[req['records'][-1]['ref']])])
            c.model.reader = [echo]
            r = ok(s.chat_turn(x,value))
            assert r['reply']['text']==value and r['write']['state']=='COMMITTED'
            cue, = r['write']['cue_refs']
            view = ok(s.inspect_view(x,['active_cues']))
            assert any(row['ref']==cue and value in row['text'] for row in view['sections']['active_cues'])
            direct, = ok(s.trace_source(x,r['reply']['ref']))['claims']
            assert direct['reply_excerpt']==value and direct['sources'][0]['excerpt']==value
            derived, = ok(s.trace_source(x,cue))['claims']
            assert value in derived['reply_excerpt'] and derived['sources'][0]['excerpt']==value
        c.model.reader = []
        later = ok(s.chat_turn(x,'继续'))
        exposed = ok(s.trace_source(x,later['reply']['ref']))['exposed_only']
        assert {url,han}<={row['excerpt'] for row in exposed}
    for value in [r'C:\Users\demo','F:/secret',secrets.token_urlsafe(32)]:
        try:
            public_text(value)
        except Fault as exc:
            assert exc.code=='UNSAFE_OUTPUT'
        else:
            raise AssertionError('private output accepted')
    # A safe 44-character word can contain a forbidden standalone 43-character excerpt.
    with fixture() as (s,x,c):
        c.model.reader = [lambda req:dict(disposition='ANSWER',utterance='x'+'a'*43,
            claims=[dict(span=[1,44],refs=[req['records'][0]['ref']])])]
        r = ok(s.chat_turn(x,'普通依据'))
        trace = s.trace_source(x,r['reply']['ref'])
        assert error(trace)=='UNSAFE_OUTPUT' and 'a'*43 not in json.dumps(trace)


def edge():
    with tempfile.TemporaryDirectory() as d:
        with RuntimeService(d) as s:
            x = ok(s.load_role('library_ref','vault',policy='Q2',open_mode='create_only',write_mode='sync'))['session_id']
            r = ok(s.chat_turn(x,'跨进程绑定'))
        with RuntimeService(d) as s:
            for role,policy,branch in [('neutral_ref','Q2','main'),('library_ref','Q1','main'),('library_ref','Q2','side')]:
                assert error(s.load_role(role,'vault',policy=policy,branch_id=branch))=='STORE_BINDING_MISMATCH'
            y = ok(s.load_role('library_ref','vault',policy='Q2',open_mode='open_existing'))['session_id']
            assert ok(s.trace_source(y,r['reply']['ref']))['status']=='NO_CLAIM'
            assert ok(s.chat_turn(y,'重开',write_mode='sync'))['context_budget']['recent_sent']==1
    with fixture() as (s,x,c):
        for bad in ('',' ',None,False,'a'*65001):
            assert error(s.chat_turn(x,bad))
        assert error(s.chat_turn(x,'a',memory_enabled=None))
        assert error(s.inspect_view(x,['directory'],limit=True))
        r = ok(s.chat_turn(x,'🪐'*15000))
        assert r['write']['state']=='COMMITTED'
        assert ok(s.chat_turn(x,'当前'))['context_budget']['recent_sent']==0
        h = r['user_ref']
        def preview():
            return ok(s.correct_or_revoke(x,h,'purge',c.view,phase='preview'))['confirm_token']
        token = preview()
        assert error(s.correct_or_revoke(x,r['write']['cue_refs'][0],'purge',c.view,
                     phase='commit',confirm_token=token))=='CONFIRMATION_REQUIRED'
        token = preview()
        c.tokens[token] = (x,h,c.view,0)
        assert error(s.correct_or_revoke(x,h,'purge',c.view,phase='commit',confirm_token=token))=='CONFIRMATION_REQUIRED'
        assert error(s.correct_or_revoke(x,h,'purge',c.view,phase='commit',confirm_token=token))=='CONFIRMATION_REQUIRED'
        assert error(s.inspect_view(x,['directory'],cursor=-1))
        c.model.reader = [dict(disposition='CONVERSE',claims=[],utterance='WriteTicket')]
        assert error(s.chat_turn(x,'安全'))=='UNSAFE_OUTPUT'
