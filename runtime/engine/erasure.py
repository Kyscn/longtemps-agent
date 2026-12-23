import os
import json
from .schema_v3 import guard
import sqlite3
from contextlib import closing

def documents(db,keys=None):
    where="type IN ('raw','decision','cue') AND status='active' AND deleted=0 AND forbid_use=0 AND forbid_mention=0"
    sql="SELECT CASE type WHEN 'cue' THEN 'CUE_BODY' ELSE 'RAW' END,id,body FROM nodes WHERE "+where
    anchors="SELECT 'CUE_ANCHOR',id,anchor_text FROM cue_trigger_anchors JOIN nodes ON id=cue_id WHERE "+where
    if keys is None:
        return list(map(tuple,db.execute(sql)))+list(map(tuple,db.execute(anchors)))
    return [tuple(r) for k in keys for stmt in (sql,anchors) for r in db.execute(stmt+' AND id=?',(k,))]

def add(ix,rows):
    for row in rows:
        rid=ix.execute('INSERT INTO docs VALUES(?,?,?)',row).lastrowid
        ix.execute('INSERT INTO doc_map VALUES(?,?)',(rid,row[1]))

def version(db):
    return tuple(db.execute('SELECT generation,index_revision,format FROM meta').fetchone())

def populate(db,ix):
    ix.execute('PRAGMA temp_store=MEMORY')
    ix.execute("CREATE VIRTUAL TABLE docs USING fts5(channel UNINDEXED,node UNINDEXED,body,tokenize='trigram case_sensitive 1')")
    ix.execute('CREATE TABLE doc_map(id INTEGER PRIMARY KEY,node TEXT)')
    ix.execute('CREATE INDEX by_node ON doc_map(node)')
    ix.execute('CREATE TABLE stamp(generation INTEGER,indexed_revision INTEGER,format INTEGER)')
    ix.execute('INSERT INTO stamp VALUES(?,?,?)',version(db))
    add(ix,documents(db))
    ix.commit()
    validate(db,ix)

def validate(db,ix):
    if ix.execute('SELECT * FROM stamp').fetchall()!=[version(db)] or ix.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
        raise ValueError('index version')
    ix.execute("INSERT INTO docs(docs) VALUES('integrity-check')")
    if sorted(ix.execute('SELECT * FROM docs'))!=sorted(documents(db)) or sorted(ix.execute('SELECT * FROM doc_map'))!=sorted(ix.execute('SELECT rowid,node FROM docs')):
        raise ValueError('index mismatch')

def rebuild(db,path):
    with closing(sqlite3.connect(path)) as ix:
        populate(db,ix)

def lookup(ix,q):
    if len(q)<3:
        return ix.execute('SELECT * FROM docs WHERE instr(body,?)',(q,)).fetchall()
    return ix.execute('SELECT * FROM docs WHERE docs MATCH ?',('"'+q.replace('"','""')+'"',)).fetchall()

def closure(db,root):
    found={root}
    queue=[root]
    while queue:
        parent=queue.pop()
        for sql in ('SELECT child_id FROM artifact_dependencies WHERE parent_id=?',
                    'SELECT child_id FROM artifact_exposures WHERE exposed_node_id=?',
                    'SELECT reply FROM speech_map WHERE ref=?'):
            for child, in db.execute(sql,(parent,)):
                if child not in found:
                    found.add(child)
                    queue.append(child)
    return found

def scrub(db):
    target,mode,_=db.execute('SELECT * FROM plan').fetchone()
    selected=closure(db,target)
    for key in sorted(selected):
        typ=db.execute('SELECT type FROM nodes WHERE id=?',(key,)).fetchone()[0]
        if typ=='reply':
            db.execute('DELETE FROM speech_map WHERE reply=?',(key,))
            db.execute('DELETE FROM artifact_dependencies WHERE child_id=?',(key,))
            db.execute('DELETE FROM artifact_exposures WHERE child_id=?',(key,))
            if mode=='erase':
                db.execute("UPDATE nodes SET status='DELETED_GAP',body=NULL,reason=NULL WHERE id=?",(key,))
            else:
                db.execute("UPDATE nodes SET status='BROKEN' WHERE id=?",(key,))
        else:
            db.execute('DELETE FROM nodes WHERE id=?',(key,))
    affected=[(key,) for key,ids in db.execute('SELECT key_hash,ids FROM receipts WHERE ids IS NOT NULL')
              if not selected.isdisjoint(json.loads(ids))]
    db.executemany('UPDATE receipts SET signature=NULL,ids=NULL WHERE key_hash=?',affected)
    affected.extend((op,) for op,sub in db.execute('SELECT op,subject FROM operations WHERE subject IS NOT NULL') if sub in selected)
    for op,sub,payload in db.execute('SELECT id,subject,payload FROM events'):
        if sub in selected or payload and json.loads(payload) in selected:
            affected.append((op,))
            db.execute("UPDATE events SET subject=NULL,payload=NULL WHERE id=?",(op,))
    db.executemany('DELETE FROM deliveries WHERE node=?',[(k,) for k in selected])
    db.executemany('UPDATE operations SET result=NULL,signature=NULL,subject=NULL WHERE op=?',affected)
    db.execute('DELETE FROM plan')
    return selected

STATES=('ACCESS_REVOKED','PURGE_PENDING','PURGING','SCRUBBED','COMPACTED','INDEX_READY','VERIFYING','ERASURE_VERIFIED')

class Maintenance:
    def mark(self,state):
        self.db.execute("UPDATE meta SET state=?",(state,))
        self.db.commit()
        self._hook(state)

    def index_path(self):
        return self.home/('generation-%d.db'%self.meta()['generation'])

    def signature(self):
        file=self.index_path().stat() if self.home else None
        return version(self.db)+( (file.st_mtime_ns,file.st_size,file.st_ino) if file else () )

    def healthy(self):
        try:
            if self.signature()!=self._stamp:
                with self.open_index() as ix:
                    validate(self.db,ix)
                self._stamp=self.signature()
            return True
        except (OSError,ValueError,sqlite3.Error):
            return False

    def open_index(self):
        from contextlib import nullcontext
        return closing(sqlite3.connect(self.index_path())) if self.home else nullcontext(self.ix)

    def increment(self,keys):
        rows=documents(self.db,keys)
        self._hook('DELTA_BEGIN')
        with self.open_index() as ix:
            with ix:
                for k in keys:
                    for rid, in list(ix.execute('SELECT id FROM doc_map WHERE node=?',(k,))):
                        ix.execute('DELETE FROM docs WHERE rowid=?',(rid,))
                        self.stats['removed']+=1
                    ix.execute('DELETE FROM doc_map WHERE node=?',(k,))
                self._hook('DELTA_REMOVE')
                add(ix,rows)
                self._hook('DELTA_INSERT')
                ix.execute('UPDATE stamp SET indexed_revision=?',(self.meta()['index_revision'],))
                self._hook('DELTA_STAMP')
            self._hook('DELTA_COMMIT')
            actual=[r for k in keys for r in ix.execute('SELECT channel,docs.node,body FROM doc_map JOIN docs ON docs.rowid=doc_map.id WHERE doc_map.node=?',(k,))]
            if sorted(rows)!=sorted(actual) or ix.execute('SELECT * FROM stamp').fetchall()!=[version(self.db)]:
                raise ValueError('delta mismatch')
        self.stats['added']+=len(rows)
        self.stats['increments']+=1
        self._hook('DELTA_CHECK')
        self.activate()
        self._hook('DELTA_ACTIVE')

    def activate(self):
        self._stamp=self.signature()
        self.db.execute("UPDATE meta SET index_state='INDEX_ACTIVE'")

    def publish(self):
        self.stats['rebuilds']+=1
        if not self.home:
            if self.ix:
                self.ix.close()
            self.ix=sqlite3.connect(':memory:',check_same_thread=False)
            populate(self.db,self.ix)
            return
        stage=self.home/'build.tmp'
        for p in self.home.glob('build.tmp*'):
            p.unlink()
        rebuild(self.db,stage)
        self._hook('BUILD')
        os.replace(stage,self.index_path())
        self._hook('SWITCH')
        for p in self.home.glob('generation-*'):
            if p!=self.index_path():
                p.unlink()

    def recover(self):
        db=self.db
        db.set_authorizer(guard('purge'))
        try:
            self._recover_guarded(db)
        finally:
            db.rollback()
            db.set_authorizer(None)

    def _recover_guarded(self,db):
        while True:
            state=self.meta()['state']
            if state=='ACTIVE':
                if self.meta()['index_state']!='INDEX_ACTIVE' or not self.healthy():
                    self.publish()
                    self.activate()
                return
            i=STATES.index(state)
            if state=='PURGING':
                db.execute('BEGIN EXCLUSIVE')
                selected=scrub(db)
                db.execute("UPDATE meta SET index_revision=index_revision+1,index_state='INDEX_DIRTY',generation=generation+1")
                self._hook('MID_DELETE')
            elif state=='SCRUBBED':
                if self.home:
                    db.set_authorizer(None)
                    try:
                        db.execute('VACUUM')
                    finally:
                        db.set_authorizer(guard('purge'))
            elif state=='COMPACTED':
                self.publish()
                self.activate()
            elif state=='INDEX_READY' and self.home:
                for p in self.home.glob('recovery.tmp*'):
                    p.unlink()
            elif state=='VERIFYING':
                if (db.execute('PRAGMA foreign_key_check').fetchall() or
                    db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or
                    sorted(self._index_rows(None))!=sorted(documents(db))):
                    raise RuntimeError('purge incomplete')
            if state=='PURGING':
                db.execute("UPDATE meta SET state='SCRUBBED'")
                db.commit()
                self.forget(selected)
                self._hook('SCRUBBED')
            else:
                self.mark(STATES[i+1] if i+1<len(STATES) else 'ACTIVE')

    def _index_rows(self,q):
        def rows(ix):
            return list(ix.execute('SELECT * FROM docs')) if q is None else lookup(ix,q)
        if not self.home:
            return rows(self.ix)
        with closing(sqlite3.connect(self.index_path().as_uri()+'?mode=ro',uri=True)) as ix:
            return rows(ix)

    def purge(self,key,category='root',mode='erase',op_id=None):
        with self._tx('host',plan=True):
            op,sig,prior=self.operation(op_id,'purge',[key,category,mode])
            if prior:
                return prior
            r=self._own(key)
            ok=(category=='root' and r['type']=='raw' or
                category=='derived' and r['type'] in ('cue','candidate','reflection') or
                category=='expired' and r['status']=='expired' and r['type'] in ('cue','candidate','reflection'))
            if not ok or mode not in ('erase','authority_only'):
                raise ValueError('plan')
            self.db.execute("UPDATE nodes SET deleted=1 WHERE id=?",(key,))
            self.db.execute('INSERT INTO plan VALUES(?,?,?)',(key,mode,category))
            self.db.execute("UPDATE meta SET state='ACCESS_REVOKED',auth_epoch=auth_epoch+1")

            self.receipt(op,'purge',sig,'PURGED')
            return 'PURGED'

    def erase(self,key):
        self.purge(key)
