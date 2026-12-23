import json
from .ledger_views import need
from .write_session import digest

PRIORITY={'revoke':0,'cancel':0,'delete':0,'ttl':1,'cleanup':2,'confirm':3,
          'life':4,'foreground':5,'background':6}

class World:
    def _event(self,name,ts,action,subject,payload):
        self.db.execute("""INSERT INTO events(id,ts,priority,action,owner,role,branch,subject,payload)
            VALUES(?,?,?,?,?,?,?,?,?)""",(self.key(name),ts,PRIORITY[action],action,*self.scope,subject,json.dumps(payload)))

    def schedule(self,op_id,ts,action,subject=None,event=None):
        with self._tx('host',business=False):
            key,sig,prior=self.operation(op_id,'world_event',[ts,action,subject,event])
            if prior:
                return prior
            need(type(ts)==int and self.world_clock()<ts<=2**63-1 and action in PRIORITY and action not in ('ttl','cleanup'))
            if action in ('delete','revoke','confirm'):
                r=self._own(subject)
                if action=='revoke':
                    need(r['status']=='active' and r['type']!='DELETED_GAP','inactive')
                if action=='delete':
                    need(r['type']=='raw')
            else:
                need(subject is None)
            if action=='confirm':
                need(r['type']=='candidate' and self._own(event)['type']=='raw')
            else:
                need(event is None)
            self._event(op_id,ts,action,subject,event)
            if action=='delete':
                self._event('clean-'+key,ts,'cleanup',subject,None)
            self.receipt(key,'world_event',sig,'QUEUED',subject)
            return 'QUEUED'

    def expire_at(self,ts):
        ids=[r[0] for r in self.db.execute("SELECT id FROM nodes WHERE status='active' AND until_world_ts<=?",(ts,))]
        for k in ids:
            self._status(k,'expired')
        return ids

    def resume(self):
        if not self._advancing and self.meta()['world_state']!='SETTLED':
            self.advance_to(self.meta()['target'])

    def advance_to(self,target_world_ts):
        with self._exclusive():
            self.recover()
            db=self.db
            m=self.meta()
            need(type(target_world_ts)==int and (m['world_time']<target_world_ts or m['target']==target_world_ts) and target_world_ts<=2**63-1,'world time')
            if m['world_state']=='SETTLED':
                db.execute("UPDATE meta SET target=?,world_state='ADVANCING'",(target_world_ts,))
                self._hook('ADVANCING')
            else:
                need(m['target']==target_world_ts)
            self._advancing=True
            scope=self.scope
            expired=[]
            try:
                while True:
                    e=db.execute("""SELECT * FROM events WHERE settled IS NULL AND ts<=?
                       ORDER BY ts,priority,event_seq LIMIT 1""",(target_world_ts,)).fetchone()
                    if not e:
                        break
                    self.scope=tuple(e[c] for c in ('owner','role','branch'))
                    db.execute("UPDATE meta SET world_state='SETTLING_EVENT'")
                    self._hook('SETTLING_EVENT')
                    self.settle(e,expired)
                    self._hook('EVENT_DONE')
                self._hook('BEFORE_SETTLED')
                db.execute("""UPDATE meta SET world_time=target,target=NULL,world_revision=world_revision+1,
                    world_state='SETTLED'""")
                self._hook('SETTLED')
                return expired
            finally:
                self.scope=scope
                self._advancing=False

    def settle(self,e,expired):
        db=self.db
        k,action=e['subject'],e['action']
        row=self._own(k) if k else None
        plan=action=='cleanup' and bool(row)
        with self._tx('host',plan=plan,business=False):
            db.execute('UPDATE meta SET world_time=?',(e['ts'],))
            change=False
            if action=='cancel':
                db.execute('UPDATE meta SET cancellation_generation=cancellation_generation+1')
            if row and (action=='delete' or action=='revoke' and row['status']=='active'):
                self._touch(k)
                db.execute('UPDATE nodes SET forbid_use=1 WHERE id=?',(k,))
                if action=='revoke':
                    self._status(k,'revoked')
                db.execute('UPDATE meta SET auth_epoch=auth_epoch+1')
                change=True
            if row and action=='ttl' and row['status']=='active':
                self._status(k,'expired')
                expired.append(k)
                change=True
            if plan:
                db.execute("INSERT INTO plan VALUES(?,'erase','root')",(k,))
                db.execute("UPDATE meta SET state='ACCESS_REVOKED'")
                change=True
            if row and action=='confirm':
                event=json.loads(e['payload'])
                if self._visible(k) and self._visible(event) and self._own(event)['seq']>row['seq']:
                    self._status(k,'confirmed')
                    new=self._insert('decision',row['kind'],row['body'])
                    self._edges(new,{event},{event})
                    db.execute('INSERT INTO artifact_exposures VALUES(?,?)',(new,k))
                    change=True
            if change:
                db.execute('UPDATE meta SET data_revision=data_revision+1')
            db.execute('UPDATE events SET settled=(SELECT coalesce(max(settled),0)+1 FROM events) WHERE id=?',(e['id'],))
            db.execute("UPDATE meta SET world_state='ADVANCING',world_revision=world_revision+1")
            self._hook('EVENT_WRITE')
