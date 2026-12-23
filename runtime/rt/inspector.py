from collections import Counter, defaultdict
from contextlib import contextmanager
import re
from . import frozen
from .roles import readonly
from .handles import check, public_text
from .protocol import excerpt
from engine import public_api
from engine.erasure import closure

DAY = 86_400_000_000
BOUNDARY = re.compile(r'(?:今天|今晚)?(?:先|暂时)?(?:别|不要|不想|不)(?:再)?(?:聊|谈|提|说)(?:起|论)?[：: ]*([^，。！？；,.!?\s]{1,40})')
B1 = ('recent_threads','recent_state','directory')


class AuthorityInspector:
    def __init__(self, authority, handles):
        self.authority = authority
        self.handles = handles
        with self.snapshot():
            pass

    @contextmanager
    def snapshot(self, destination=None):
        a = self.authority
        with readonly(a.home/'authority.db') as db:
            db.execute('BEGIN')
            m = db.execute('SELECT * FROM meta').fetchone()
            frozen.check_version(public_api.__version__,m['format'])
            frozen.require(m['state']=='ACTIVE' and m['world_state']=='SETTLED')
            # Borrow only the frozen read semantics, bound to a read-only transaction.
            view = object.__new__(public_api.Authority)
            view.db,view.scope,view.destination = db,a.scope,destination or a.destination
            yield view

    @staticmethod
    def visible(v,k):
        try:
            return bool(k and v._visible(k))
        except ValueError:
            return False

    def node(self,k,management=False):
        with self.snapshot() as v:
            if not management:
                check(self.visible(v,k),'SOURCE_UNAVAILABLE',404)
            try:
                return v._own(k)
            except ValueError:
                check(False,'SOURCE_UNAVAILABLE',404)

    def access(self,k):
        out = {}
        for dst in ('local','external'):
            with self.snapshot(dst) as v:
                out[dst] = self.visible(v,k)
        return out

    def preview(self,k):
        with self.snapshot() as v:
            root = v._own(k)
            check(root['type'] in ('raw','candidate','reflection','cue'),'UNSUPPORTED_PURGE_TARGET')
            ids = closure(v.db,k)
            return ids, dict(Counter(v._own(i)['type'] for i in ids))

    def boundaries(self,minutes):
        with self.snapshot() as v:
            now = v.world_clock()
            offset = minutes*60_000_000
            start = (now+offset)//DAY*DAY-offset
            active = {}
            for row in v.db.execute("""SELECT id,body,created_world_ts FROM nodes
                WHERE owner=? AND role=? AND branch=? AND type='raw' ORDER BY seq""",v.scope):
                if row['created_world_ts']<start or not self.visible(v,row['id']):
                    continue
                text = row['body']
                match = BOUNDARY.search(text)
                for topic in list(active):
                    if topic in text:
                        del active[topic]
                if match:
                    active[match[1]] = (row['id'],start+DAY)
            return [(k,t,end) for t,(k,end) in active.items()]

    def project(self, sections, limit, cursor, minutes):
        check(type(sections) is list and all(s in ('active_cues','topic_boundaries',*B1) for s in sections))
        check(type(limit) is int and 1<=limit<=100 and type(cursor) is int and 0<=cursor<=2**31)
        out = {s:[] for s in sections}
        unavailable = [s for s in B1 if s in sections]
        h = self.handles.issue
        if 'active_cues' in out:
            with self.snapshot() as v:
                for r in v.db.execute("""SELECT * FROM nodes WHERE owner=? AND role=? AND branch=?
                     AND type='cue' AND status='active' AND (until_world_ts IS NULL OR until_world_ts>?)
                     ORDER BY seq DESC""",(*v.scope,v.world_clock())):
                    if self.visible(v,r['id']):
                        out['active_cues'].append(dict(ref=h(r['id']),text=public_text(r['body']),kind=r['kind'],
                            evidence_type='DERIVED',trace_available=True,created_world_ts=r['created_world_ts'],
                            until_world_ts=r['until_world_ts']))
        if 'topic_boundaries' in out:
            out['topic_boundaries'] = [dict(ref=h(k),topic=public_text(t),until_world_ts=end,read_only=True)
                                      for k,t,end in self.boundaries(minutes)]
        end = cursor+limit
        more = any(len(rows)>end for rows in out.values())
        return dict(sections={s:rows[cursor:end] for s,rows in out.items()},
                    unavailable_sections=unavailable,next_cursor=end if more else None)

    def trace(self,k):
        hidden = dict(status='UNAVAILABLE',claims=[])
        with self.snapshot() as v:
            if not self.visible(v,k):
                return hidden
            row = v._own(k)
            groups = defaultdict(list)
            direct = set()
            related = set()
            exposed = []
            def source(p, relation):
                r = v._own(p)
                return dict(ref=self.handles.issue(p),type=r['type'],excerpt=public_text(r['body']),relation=relation)
            for a,b,p in v.db.execute('SELECT start,end,ref FROM speech_map WHERE reply=? ORDER BY start,end,ref',(k,)):
                related.add(p)
                direct.add(p)
                if self.visible(v,p):
                    groups[a,b].append(source(p,'DIRECT_CLAIM'))
            for p,claimed in v.db.execute('SELECT parent_id,claimed FROM artifact_dependencies WHERE child_id=?',(k,)):
                related.add(p)
                if claimed and row['type']!='reply':
                    direct.add(p)
                    if self.visible(v,p):
                        groups[0,len(row['body'])].append(source(p,'DERIVED_SOURCE'))
            for p, in v.db.execute('SELECT exposed_node_id FROM artifact_exposures WHERE child_id=?',(k,)):
                related.add(p)
                if p not in direct and self.visible(v,p):
                    exposed.append(source(p,'EXPOSED_ONLY'))
            if (direct and not groups) or (related and not groups and not exposed):
                return hidden
            claims = []
            last = 0
            for (a,b),sources in sorted(groups.items()):
                check(a>=last)
                last = b
                claims.append(dict(span=[a,b],span_unit='unicode_codepoint',
                    reply_excerpt=public_text(excerpt(row['body'],[a,b])),semantic_verified=False,sources=sources))
            return dict(status='AVAILABLE' if claims else 'NO_CLAIM',claims=claims,
                        exposed_only=exposed,semantic_verified=False)
