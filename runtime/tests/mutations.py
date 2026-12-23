"""Inject one behavioral defect at a time. Only the designated observation can kill it."""
import inspect
import textwrap
from .faults import *
from .transport import http
from rt import coordinator,service,http_api,inspector
from rt.coordinator import StoreCoordinator as C
from rt.inspector import AuthorityInspector as I
from rt.http_api import Handler as H, LocalServer as L
from rt.service import RuntimeService as S

MATRIX = [
(binding,frozen,'verify'," and sha(b) == expected['sha256']",""),
(binding,frozen,'check_version',' and fmt == FORMAT',''),
(binding,roles,'validate','if exists:',"if exists and spec[2]!='Q0':"),
(binding,roles,'validate','if exists:',"if exists and spec[0]!='library_ref':"),
(binding,roles,'pack','defaults=defaults,style=style','defaults={},style={}'),
(binding,roles,'location','identifier(store_id)','store_id'),
(context,delivery,'assemble','token,rows = a.begin_read(keys)',"""token,rows = a.begin_read([raw])
    rows = recent+rows"""),
(context,delivery,'assemble','if not link or not link.user_ref or not link.reply_ref:',"""if link and not link.user_ref:
            pairs.append([key])
            continue
        if not link or not link.user_ref or not link.reply_ref:"""),
(context,delivery,'assemble','selected+boundaries+[raw]','selected+boundaries+([raw] if left>=0 else [])'),
(protocols,protocol,'query','len(calls)==1','len(calls)>=1'),
(protocols,protocol,'query','check(not any(c.isspace() for c in word))','pass'),
(protocols,protocol,'answer','check(all(b<=x or a>=y for x,y in spans))','pass'),
(protocols,delivery,'deliver','confirm(a,turn)','pass'),
(protocols,delivery,'confirm',"check(False,'DELIVERY_ABORTED',409)",'return'),
(isolated,C,'isolated',"obj = protocol.answer","rows.extend(self.a.ledger(1))\n                    obj = protocol.answer"),
(isolated,C,'isolated','raw = a.record','self.a.record(j.text)\n                raw = a.record'),
(views,I,'execute',None,None),
(views,I,'trace',"dict(status='UNAVAILABLE',claims=[])","dict(status='UNAVAILABLE',claims=[],old_count=1)"),
(views,I,'project',"AND type='cue'","AND type IN ('cue','reflection','candidate')"),
(views,I,'project','unavailable_sections=unavailable','unavailable_sections=[]'),
(topics,I,'boundaries',"row['created_world_ts']<start or ",''),
(topics,I,'boundaries','del active[topic]','pass'),
(rights,S,'correct_or_revoke',"a.revoke(key,'corrected')",'''a.db.execute("DROP TRIGGER immutable")
                    a.db.execute("UPDATE nodes SET body=? WHERE id=?",(text,key))'''),
(rights,S,'correct_or_revoke',"out['access'] =","out['erased'] = True\n                out['access'] ="),
(rights,S,'correct_or_revoke',"check(proof and","check(not proof or proof and"),
(rights,S,'correct_or_revoke',"mode='erase'","mode='authority_only'"),
(rights,S,'correct_or_revoke','expected_view_epoch==c.view','True'),
(cancel,S,'correct_or_revoke','c.preempt()','pass'),
(erasure,S,'correct_or_revoke','a.purge(key,',"""a.db.execute("DELETE FROM artifact_exposures WHERE exposed_node_id IN (SELECT id FROM nodes WHERE type='reply')")
                a.purge(key,"""),
(swap,S,'swap_model',"c.sid = opaque('s')",'pass'),
(swap,C,'preempt','old.close()','old.closed = True'),
(swap,C,'preempt','self.a.destination = self.model.destination',"self.a.destination = 'local'"),
(swap,C,'infer','identity==model.actor_id','True'),
(http,H,'dispatch','origin is None or origin in s.origins','True'),
(http,L,'invoke','old[0]==digest','True'),
(http,H,'dispatch','return s.invoke(', 'print(data.decode(),file=__import__("sys").stderr)\n            return s.invoke(')
]


def mutant(owner,name,old,new):
    if old is None:
        def execute(self,sql):
            with self.snapshot() as v:
                return v.db.execute(sql).fetchall()
        return patch.object(owner,name,execute,create=True)
    fn = getattr(owner,name)
    src = textwrap.dedent(inspect.getsource(fn))
    assert src.count(old)==1,(name,old)
    if inspect.isclass(owner):
        new = new.replace("\n    ","\n")
    scope = vars(inspect.getmodule(inspect.unwrap(fn))).copy()
    exec(compile(src.replace(old,new),'<test-only>','exec'),scope)
    return patch.object(owner,name,scope[name])


def run():
    assert len(MATRIX)==36
    out = {}
    for i,(fn,owner,name,a,b) in enumerate(MATRIX,1):
        with mutant(owner,name,a,b):
            try:
                fn()
            except Detected as exc:
                assert exc.args==(i,), (i,exc.args)
                out[f'M{i:02}'] = dict(status='DETECTED',observer=fn.__name__,target=owner.__name__+'.'+name)
            else:
                raise AssertionError(('miss',i))
    controls = [http,http,protocols,views,views,binding,binding,queue,swap,http]
    for i,fn in enumerate(controls,1):
        fn()
        out[f'B{i:02}'] = dict(status='ACCEPTED',observer=fn.__name__)
    return dict(detected=36,false_positives=0,accepted=10,results=out)
