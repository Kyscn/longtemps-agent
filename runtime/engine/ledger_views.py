import json
from .erasure import documents

def need(ok,msg='invalid'):
    if not ok:
        raise ValueError(msg)

def wire(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()

def string(x,n):
    need(type(x)==str and x.strip() and len(x)<=n and chr(0) not in x)
    x.encode()
    return x

def fact(r):
    return r['type'] in ('raw','decision')

def project(r):
    t=r['type']
    ledger={'raw':2 if r['self_report'] else 1,'decision':4,'reply':5}.get(t,3)
    return dict(ref=r['id'],text=r['body'],ledger=ledger,
        label={1:'[原始经历]',2:'[用户自述]',3:'[模型未确认推测]',4:'[用户确认]',5:'[角色已交付]'}[ledger],
        may_support_user_fact=fact(r),may_be_claimed_parent=fact(r))

class Views:
    def _own(self,k):
        r=self.db.execute('SELECT * FROM nodes WHERE id=?',(k,)).fetchone()
        need(r and tuple(r[f] for f in ('owner','role','branch'))==self.scope,'scope')
        return r

    def _visible(self,k):
        # A node reached by both paths must still pass the stricter path.
        todo=[(k,True)]
        seen=set()
        while todo:
            key,live=todo.pop()
            if (key,live) in seen:
                continue
            seen.add((key,live))
            r=self._own(key)
            if (r['deleted'] or r['forbid_use'] or r['forbid_mention'] or
                self.destination=='external' and r['forbid_external_send']):
                return False
            if live and (r['status']!='active' or r['until_world_ts'] is not None and self.world_clock()>=r['until_world_ts']):
                return False
            # Delivered speech is historical. Its sources still transmit restrictions.
            strict=live and r['type']!='reply'
            todo.extend((p,strict) for p, in self.db.execute(
                'SELECT parent_id FROM artifact_dependencies WHERE child_id=?',(key,)))
            todo.extend((p,False) for p, in self.db.execute(
                'SELECT exposed_node_id FROM artifact_exposures WHERE child_id=?',(key,)))
        return True

    def _rows(self):
        return self.db.execute('SELECT * FROM nodes WHERE owner=? AND role=? AND branch=? ORDER BY seq',self.scope)

    def ledger(self,number):
        need(type(number)==int and number in (1,2,3,4,5),"ledger")
        with self._tx('read'):
            return [project(r) for r in self._rows() if self._visible(r['id']) and
                    (number==1 and r['type']=='raw' or project(r)['ledger']==number)]

    def history(self):
        return self.ledger(5)

    def _views(self,q,slots,limit,scan):
        string(q,64)
        need(type(slots)==int and slots>=0 and type(limit)==int and limit>=2)
        hits=([r for r in documents(self.db) if q in r[2]] if scan else self._index_rows(q))
        tracks={}
        mine={}
        cached={}
        def visible(k):
            if k not in cached:
                row=self.db.execute('SELECT * FROM nodes WHERE id=? AND owner=? AND role=? AND branch=?',(k,*self.scope)).fetchone()
                cached[k]=bool(row and self._visible(k))
                mine[k]=row
            return cached[k]
        for channel,k,_ in hits:
            if not visible(k):
                continue
            if channel=='RAW':
                track='D' if mine[k]['type']=='decision' else 'L'
                refs=[k]
            else:
                track='A' if channel=='CUE_ANCHOR' else 'C'
                refs=[p for p, in self.db.execute('SELECT parent_id FROM artifact_dependencies WHERE child_id=? AND claimed=1',(k,))]
            for ref in refs:
                if visible(ref):
                    tracks.setdefault(ref,set()).add(track)
        def rank(k):
            return (min('LDCA'.index(c) for c in tracks[k]),mine[k]['seq'])
        def pack(allowed):
            rows=[]
            for k in sorted(tracks,key=rank):
                if tracks[k].intersection(allowed) and len(rows)<slots:
                    row=project(mine[k])
                    if len(wire(rows+[row]))<=limit:
                        rows.append(row)
            return rows
        result={name:pack(chars) for name,chars in [('literal-only','L'),('Shadow-0','LD'),('Shadow-1','LDC'),('Full','LDCA')]}
        result['tracks']={k:sorted(v) for k,v in tracks.items()}
        return result

    def views(self,q,slots=12,limit=4096,scan=False):
        with self._tx('read'):
            return self._views(q,slots,limit,scan)

    def _explore(self,q,left):
        rows=[]
        for r in self.db.execute("""SELECT * FROM nodes WHERE owner=? AND role=? AND branch=? AND
                (instr(body,?) OR EXISTS (SELECT 1 FROM cue_trigger_anchors WHERE cue_id=nodes.id AND instr(anchor_text,?)))
                ORDER BY seq""",(*self.scope,q,q)):
            if len(rows)==3:
                break
            if self._visible(r['id']):
                candidate=rows+[project(r)]
                if len(wire(candidate))<=left:
                    rows=candidate
        return rows

    def recent_refs(self):
        with self._tx('read'):
            out=[]
            for k, in self.db.execute("""SELECT id FROM nodes WHERE owner=? AND role=? AND branch=?
                AND type='reply' AND status='active' ORDER BY seq DESC""",self.scope):
                if self._visible(k):
                    out.append(k)
                    if len(out)==4:
                        break
            return out[::-1]
