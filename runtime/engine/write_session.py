from dataclasses import dataclass,replace
from hashlib import sha256
import secrets
import json
import math
from .ledger_views import need,string,wire,project,fact

@dataclass(frozen=True)
class Snapshot:
    owner:str
    role:str
    branch:str
    actor_model_id:str
    actor_model_version:str
    auth_epoch:int
    data_revision:int
    cancellation_generation:int
    as_of_seq:int
    destination:str
    deadline:int
    boot:str
    connection:str
    epoch:int

@dataclass(frozen=True)
class WriteTicket:
    token:str
    root:Snapshot
    exposure:tuple
    expires_at:int

@dataclass
class Session:
    root:Snapshot
    seen:dict
    writing:bool
    rounds:int=0
    used:int=0

def digest(x):
    return sha256(wire(x)).hexdigest()

def parse(item):
    need(type(item)==dict and {'op','kind','text','claimed_source_refs'}<=item.keys())
    op=item['op']
    need(op in ('cue','candidate','reflection'))
    need(item.keys()<=({'op','kind','text','claimed_source_refs','ttl'} |
                       ({'trigger_anchors','supersedes'} if op=='cue' else set())))
    need(item['kind'] in {'cue':('PROSPECTIVE','ABSTRACT','PRIVATE_REFERENCE','PRIVATE_EXPRESSION','CORRECTION_CUE'),
        'candidate':('preference','correction','one_off_exception'),'reflection':('reflection',)}[op])
    string(item['text'],256)
    refs=item['claimed_source_refs']
    need(type(refs)==list and refs and all(type(k)==str for k in refs) and len(set(refs))==len(refs))
    ttl=item.get('ttl')
    if op=='candidate' or 'ttl' in item:
        need(type(ttl) in (int,float) and 0<ttl<=31536000)
    anchors=item.get('trigger_anchors',[])
    need(type(anchors)==list and len(anchors)<=4)
    clean=[string(a,12).strip() for a in anchors]
    need(len(set(clean))==len(clean) and sum(map(len,clean))<=32)
    return clean

class Sessions:
    def _cache_put(self,cache,key,value):
        now=self.monotonic_clock()
        for token,item in list(cache.items()):
            if item.root.deadline<=now:
                del cache[token]
        while len(cache)>=256:
            del cache[next(iter(cache))]
        cache[key]=value

    def _snapshot(self,deadline):
        m=self.meta()
        return Snapshot(*self.scope,*self.actor,m['auth_epoch'],m['data_revision'],m['cancellation_generation'],
                        m['seq'],self.destination,deadline,self.authority_boot_id,self.connection_id,self.actor_instance_epoch)

    def _check(self,root,seen):
        need(self.monotonic_clock()<root.deadline,'DEADLINE_EXCEEDED')
        for k in seen:
            row=self._own(k)
            if row['until_world_ts'] is not None:
                need(row['until_world_ts']>self.world_clock(),'EXPOSURE_EXPIRED')
        need(self._snapshot(root.deadline)==root,'STALE_REVISION')
        for k,fingerprint in seen.items():
            need(self._visible(k) and self._fingerprint(k)==fingerprint,'exposure')

    def _fingerprint(self,k):
        return digest([dict(self._own(k)),list(map(tuple,self.db.execute(
            'SELECT * FROM cue_trigger_anchors WHERE cue_id=? ORDER BY ordinal',(k,))))])

    def _begin(self,ids,lifetime,writing,items=24,limit=65536):
        need(type(ids)==list and type(items)==int and len(ids)<=items<=24 and type(limit)==int and limit<=65536)
        need(all(type(k)==str for k in ids) and len(set(ids))==len(ids))
        need(type(lifetime) in (int,float) and math.isfinite(lifetime) and lifetime>0)
        with self._tx('read'):
            now=self.monotonic_clock()
            root=self._snapshot(now+max(1,math.ceil(lifetime*10**9)))
            seen={}
            for k in ids:
                need(self._visible(k))
                seen[k]=self._fingerprint(k)
            rows=[project(self._own(k)) for k in seen]
            need(len(wire(rows))<=limit,'bytes')
            token=secrets.token_hex(20)
            self._cache_put(self._sessions,token,Session(root,seen,writing))
            return token,rows

    def begin_write(self,ids,lifetime=120):
        return self._begin(ids,lifetime,True)

    def begin_read(self,initial_refs,*,max_initial_items=24,max_initial_bytes=65536,lifetime=120):
        return self._begin(initial_refs,lifetime,False,max_initial_items,max_initial_bytes)

    def _get(self,token,writing):
        s=self._sessions.get(token)
        need(s and s.writing==writing,'session')
        self._check(s.root,s.seen)
        return s

    def read_during_write(self,token,query):
        with self._tx('read'):
            s=self._get(token,True)
            need(s.rounds<2)
            string(query,64)
            rows=self._explore(query,4096-s.used)
            need(s.used+len(wire(rows))<=4096,'bytes')
            s.seen.update({r['ref']:self._fingerprint(r['ref']) for r in rows})
            s.used+=len(wire(rows))
            s.rounds+=1
            return rows

    def read(self,token,query):
        with self._tx('read'):
            s=self._get(token,False)
            need(s.rounds<3)
            rows=self._views(query,12,4096,False)['Full']
            s.seen.update({r['ref']:self._fingerprint(r['ref']) for r in rows})
            s.rounds+=1
            return rows

    def seal(self,token):
        def issue():
            self._cache_put(self._tickets,ticket.token,replace(ticket))
            del self._sessions[token]
        with self._tx('read',on_commit=issue):
            s=self._get(token,True)
            ticket=WriteTicket(secrets.token_hex(20),s.root,tuple(sorted(s.seen.items())),s.root.deadline)
            self._hook("SEAL")
            return ticket

    def _edges(self,child,claimed,seen):
        eligible={k for k in seen if fact(self._own(k))}
        need(set(claimed)<=eligible,'parent')
        for k in sorted(eligible):
            self.db.execute('INSERT INTO artifact_dependencies VALUES(?,?,?)',(child,k,int(k in claimed)))
        for k in sorted(seen):
            self.db.execute('INSERT INTO artifact_exposures VALUES(?,?)',(child,k))

    def _admit_one(self,item,seen):
        anchors=parse(item)
        op,kind=item['op'],item['kind']
        claimed=set(item['claimed_source_refs'])
        if 'supersedes' in item:
            prev=item['supersedes']
            need(self.policy!='Q0' and prev in seen and self._visible(prev) and self._own(prev)['kind']==kind)
            self._status(prev,'superseded')
        slot='single' if len(seen)==1 else 'joint'
        count=self.db.execute("""SELECT count(*) FROM nodes WHERE owner=? AND role=? AND branch=? AND type=? AND kind=?
            AND status='active' AND (until_world_ts IS NULL OR until_world_ts>?) AND (?!='Q2' OR slot=?)""",
            (*self.scope,op,kind,self.world_clock(),self.policy,slot)).fetchone()[0]
        cap=(6 if self.policy=='Q2'
             else 24 if (self.policy=='Q1_24' and op=='cue' and kind=='PROSPECTIVE')
             else 12)
        need(count<cap,'BUDGET_EXHAUSTED')
        k=self._insert(op,kind,item['text'],self.world_clock()+max(1,math.ceil(item['ttl']*1000000)) if 'ttl' in item else None,slot=slot)
        if 'ttl' in item:
            self._event('ttl-'+k,self._own(k)['until_world_ts'],'ttl',k,None)
        self._edges(k,claimed,seen)
        if op=='cue':
            self.db.execute("INSERT INTO cue_metadata VALUES(?,'active')",(k,))
            for i,a in enumerate(anchors):
                self.db.execute('INSERT INTO cue_trigger_anchors VALUES(?,?,?)',(k,i,a))
        return k

    def admit(self,ticket,key,batch):
        string(key,128)
        need(type(ticket)==WriteTicket and type(batch)==list and len(batch)<=6)
        batch=json.loads(wire(batch))
        def consume():
            self._cache_put(self._spent,ticket.token,self._tickets.pop(ticket.token))
        with self._tx('admit',on_commit=consume):
            kh=self.key(key)
            sig=digest([ticket.token,batch])
            prior=self.db.execute('SELECT signature,ids FROM receipts WHERE key_hash=?',(kh,)).fetchone()
            if prior:
                need(prior[0]==sig and self._spent.get(ticket.token)==ticket,'replay')
                return json.loads(prior[1])
            need(not self.db.execute('SELECT 1 FROM operations WHERE op=?',(kh,)).fetchone(),'conflict')
            need(self._tickets.get(ticket.token)==ticket,'ticket')
            seen=dict(ticket.exposure)
            self._check(ticket.root,seen)
            need(self.monotonic_clock()<ticket.expires_at)
            result=[self._admit_one(item,seen) for item in batch]
            self.db.execute('INSERT INTO receipts VALUES(?,?,?)',(kh,sig,json.dumps(result)))
            self.receipt(kh,'admit',sig,result)
            need(self.monotonic_clock()<ticket.expires_at,'DEADLINE_EXCEEDED')
            return result

    def deliver(self,token,delivery_id,response,op_id=None):
        with self._tx('deliver',on_commit=lambda:self._sessions.pop(token)):
            delivery=self.key(delivery_id)
            need(not self.db.execute('SELECT 1 FROM deliveries WHERE id=?',(delivery,)).fetchone(),'duplicate')
            s=self._get(token,False)
            need(type(response)==dict and response.keys()=={'disposition','utterance','claims'})
            need(response['disposition'] in ('ANSWER','ABSTAIN','CLARIFY','CONVERSE'))
            text=string(response['utterance'],8192)
            need(type(response['claims'])==list and len(response['claims'])<=32 and len(wire(response['claims']))<=16384,'claims_bytes')
            mappings=set()
            for claim in response['claims']:
                need(type(claim)==dict and claim.keys()=={'span','refs'})
                span=claim['span']
                need(type(span)==list and len(span)==2 and all(type(i)==int for i in span))
                a,b=span
                need(0<=a<b<=len(text))
                refs=claim['refs']
                need(type(refs)==list and 0<len(refs)<=12 and len(wire(refs))<=1024 and all(type(k)==str for k in refs) and len(set(refs))==len(refs),'refs_bytes')
                for k in refs:
                    need(type(k)==str and k in s.seen and fact(self._own(k)) and self._visible(k),'ref')
                    mappings.add((a,b,k))
            k=self._insert('reply',response['disposition'],text)
            self._edges(k,{m[2] for m in mappings},s.seen)
            self.db.executemany('INSERT INTO speech_map VALUES(?,?,?,?)',[(k,*m) for m in sorted(mappings)])
            self._status(k,'PENDING_DELIVERY')
            self.db.execute("INSERT INTO deliveries VALUES(?,?,'PENDING_DELIVERY')",(delivery,k))
            op,sig,_=self.operation(op_id or delivery_id,'deliver',[delivery,response])
            self.receipt(op,'deliver',sig,k,k)
            need(self.monotonic_clock()<s.root.deadline,'DEADLINE_EXCEEDED')
            return text
