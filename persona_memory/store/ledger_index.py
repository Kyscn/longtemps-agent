"""Disposable sentence index. The caller owns a transaction on the authority first."""
from array import array
import os
from contextlib import contextmanager, ExitStack
from threading import RLock, get_ident, local
from time import monotonic
from .index_coordination import gate, checkpoint_until_clean, measure, timing, busy
from hashlib import sha256
import json
import math
import re
from pathlib import Path
import sqlite3
from uuid import uuid4
from weakref import WeakKeyDictionary

_SCHEMA = """
CREATE TABLE idx_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE indexed_spans(role,span_id,turn_id,session_id,char_start,char_end,created_at,speaker,
 source_domain,text,text_hash,event_refs_json,entities_json,slots_json,auth_epoch,restricted_audience,
 PRIMARY KEY(role,span_id));
CREATE VIRTUAL TABLE span_fts USING fts5(role UNINDEXED,span_id UNINDEXED,tokens);
CREATE TABLE span_entities(role,entity_key,span_id,PRIMARY KEY(role,entity_key,span_id));
CREATE TABLE span_slots(role,slot_key,span_id,PRIMARY KEY(role,slot_key,span_id));
CREATE TABLE span_sessions(role,session_id,created_at,turn_id,span_id,
 PRIMARY KEY(role,session_id,created_at,turn_id,span_id));
CREATE TABLE span_vectors(role,span_id,model_space,dims,norm_vec_blob,auth_epoch,text_hash,
 PRIMARY KEY(role,span_id,model_space));
INSERT INTO idx_meta VALUES('index_schema_version','1');
"""
_TABLES = ('span_vectors','span_entities','span_slots','span_sessions','span_fts','indexed_spans')


PRIVACY_POLICY_VERSION = 20501


def require_live(db,role):
    # Standalone ledgers have no catalog. A catalog tombstone always wins.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pm_characters'").fetchone():
        row=db.execute("SELECT state FROM pm_characters WHERE id=?",(role,)).fetchone()
        if row is None or row[0]!="live":
            raise PermissionError("inactive role")


def auth_epoch(db, role):
    require_live(db,role)
    values = [PRIVACY_POLICY_VERSION]
    for table, version in (('v2_sovereignty_log','permission_version'),('v2_raw_spans','rowid'),
                           ('v2_bitemporal_events','rowid')):
        values.extend(db.execute(f'SELECT count(*),max({version}) FROM {table} WHERE role=?',(role,)).fetchone())
    # Sequence numbers can be reused after a main rollback. Bind the certificate
    # to the actual decisions, not just their count or largest sequence.
    digest=sha256()
    if values[1]:
        for record in db.execute("SELECT * FROM v2_sovereignty_log WHERE role=? ORDER BY permission_version",(role,)):
            digest.update(json.dumps(tuple(record),separators=(",",":")).encode())
    values.append(digest.hexdigest())
    return json.dumps(values)


def span_id(span):
    return json.dumps([span.turn_id,span.start,span.start+len(span.text)],ensure_ascii=False,separators=(',',':'))


def normalized(vector):
    values = array('d',vector)
    length = math.hypot(*values)
    if not length or not math.isfinite(length):
        raise ValueError('invalid embedding')
    return array('d',(v/length for v in values))


class LedgerIndex:
    def __init__(self,path):
        self.path = None if str(path)==':memory:' else Path(str(Path(path).absolute())+'.ledger_index.sqlite3')
        self.send_gate = gate(path,"send")
        self.side_gate = gate(path,"index")
        self._models = RLock()
        self._observe = None
        self._local = local()
        self.memory = None
        self.implicit_models = WeakKeyDictionary()
        self.last_model = (None,None)

    def space(self,embedder,explicit):
        if callable(explicit):
            explicit=explicit()
        declared=explicit or getattr(embedder,"model_space",None)
        with self._models:
            return self._model_key(embedder,declared)

    def _model_key(self,embedder,declared):
        # Anonymous callbacks can reuse vectors only while their identity is known.
        try:
            if declared:
                self.implicit_models[embedder]=str(declared)
            elif embedder not in self.implicit_models:
                self.implicit_models[embedder]="anonymous:"+uuid4().hex
            return self.implicit_models[embedder]
        except TypeError:
            if declared or self.last_model[0] is not embedder:
                self.last_model=(embedder,str(declared) if declared else "anonymous:"+uuid4().hex)
            return self.last_model[1]

    def close(self):
        if self.memory is not None:
            self.memory.close()
            self.memory=None
        with self._models:
            self.implicit_models.clear()
            self.last_model=(None,None)

    def in_transaction(self):
        conn=getattr(self._local,"connection",None)
        return conn is not None and conn.in_transaction

    def observe(self,point,**data):
        if self._observe:
            data["side_in_transaction"]=self.in_transaction()
            self._observe(point,**data)

    def _stamp(self):
        def stat(path):
            try:
                s=path.stat()
                return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
            except FileNotFoundError:
                return None
        return stat(self.path),stat(Path(str(self.path)+"-wal"))

    @staticmethod
    def _verify(conn):
        measure("quick_check_calls")
        if conn.execute("PRAGMA quick_check").fetchone()[0]!="ok":
            raise ValueError("damaged derived database")
        measure("fts_integrity_calls")
        conn.execute("INSERT INTO span_fts(span_fts) VALUES('integrity-check')")

    @contextmanager
    def peek_existing(self):
        """Never run the creating or repairing open path for an expired batch."""
        with self.side_gate.hold(.05):
            if not self.path:
                yield self.memory
                return
            if not self.path.is_file():
                yield None
                return
            wal=Path(str(self.path)+"-wal")
            live=wal.exists() and wal.stat().st_size
            if live and not Path(str(self.path)+"-shm").exists():
                raise ValueError("uncoordinated WAL")
            uri=self.path.as_uri()+"?mode=ro"+("" if live else "&immutable=1")
            conn=sqlite3.connect(uri,uri=True,timeout=.05,isolation_level=None)
            try:
                conn.execute("BEGIN")
                if not conn.execute("SELECT 1 FROM idx_meta WHERE key='index_schema_version' AND value='1'").fetchone():
                    raise ValueError("invalid sidecar")
                if self._stamp()!=self.side_gate.validated:
                    measure("quick_check_calls")
                    if conn.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                        raise ValueError("damaged sidecar")
                    for table in _TABLES:
                        conn.execute(f"SELECT count(*) FROM {table}").fetchone()
                yield conn
            finally:
                conn.close()

    def _open(self):
        known=self.path and self.side_gate.validated==self._stamp()
        conn=self.memory if self.memory is not None else sqlite3.connect(
            self.path or ':memory:',isolation_level=None,check_same_thread=False,cached_statements=0,timeout=.05)
        try:
            conn.row_factory=sqlite3.Row
            conn.execute('PRAGMA busy_timeout=50')
            # Fresh derived files only. Larger pages pack several vector blobs
            # per write during secure erasure. Never rewrite an existing database.
            if self.path and not self.path.stat().st_size:
                conn.execute('PRAGMA page_size=65536')
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA secure_delete=ON')
            names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not names:
                conn.executescript("BEGIN IMMEDIATE;"+_SCHEMA+"COMMIT;")
                if sqlite3.sqlite_version_info >= (3,42,0):
                    conn.execute("INSERT INTO span_fts(span_fts,rank) VALUES('secure-delete',1)")
            elif not {"idx_meta",*_TABLES}<=names:
                raise ValueError("incomplete index schema")
            else:
                row=conn.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()
                if row is None or row[0]!='1':
                    raise ValueError("stale index schema")
                if sqlite3.sqlite_version_info >= (3,42,0) and not conn.execute(
                        "SELECT 1 FROM span_fts_config WHERE k='secure-delete' AND v=1").fetchone():
                    conn.execute("INSERT INTO span_fts(span_fts,rank) VALUES('secure-delete',1)")
                if self.path and not known:
                    self._verify(conn)
        except BaseException:
            conn.close()
            raise
        if self.path is None:
            self.memory=conn
        return conn

    @contextmanager
    def connection(self, *, write=None, repair=True):
        """Serialize file use, including reconstruction. Diagnostic handles are autocommit."""
        try:
            with self._connection(write=write,repair=repair) as conn:
                yield conn
        except sqlite3.OperationalError as exc:
            if busy(exc):
                exc.side_busy=True
            raise

    @contextmanager
    def _connection(self, *, write, repair):
        nested = self.side_gate.owner == get_ident()
        with ExitStack() as gate:
            if not nested:
                gate.enter_context(self.side_gate.hold(.05))
            success=False
            try:
                conn=self._open()
            except (sqlite3.DatabaseError,ValueError) as exc:
                if not repair or nested or not self.path or not self._damaged(exc):
                    raise
                # Recheck under the same pathname mutex before removing anything.
                try:
                    conn=self._open()
                except (sqlite3.DatabaseError,ValueError) as again:
                    if not self._damaged(again):
                        raise
                    for suffix in ("","-wal","-shm"):
                        Path(str(self.path)+suffix).unlink(missing_ok=True)
                    conn=self._open()
            try:
                if write is not None:
                    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                elif self.path and os.name=="nt":
                    # A Windows SQLite handle prevents unlink. An idle diagnostic
                    # connection must not block WAL truncation from another worker.
                    gate.close()
                previous = getattr(self._local,"connection",None)
                self._local.connection = conn
                try:
                    yield conn
                finally:
                    self._local.connection = previous
                if conn.in_transaction:
                    from ..app.runtime_authority import check
                    check()
                    with timing("side_commit_ms"):
                        conn.commit()
                success=True
            except BaseException as exc:
                if conn.in_transaction:
                    conn.rollback()
                # A read plan may unwind deliberately before model inference.
                success=write is False and not isinstance(exc,sqlite3.DatabaseError)
                raise
            finally:
                if self.path:
                    with timing("side_close_ms"):
                        conn.close()
                    if not nested and self.side_gate.owner==get_ident():
                        self.side_gate.validated=self._stamp() if success else None

    @staticmethod
    def _damaged(exc):
        return isinstance(exc,ValueError) or (getattr(exc,"sqlite_errorcode",0)&255) in (
            sqlite3.SQLITE_NOTADB,sqlite3.SQLITE_CORRUPT)

    @staticmethod
    def clear(conn,role):
        for table in _TABLES:
            # SQLite can clear a single-role b-tree without a row-by-row index walk.
            # Keep secure_delete and WAL truncation in both paths.
            if table!="span_fts" and not conn.execute(
                    f"SELECT 1 FROM {table} WHERE role IS NOT ? LIMIT 1",(role,)).fetchone():
                conn.execute(f"DELETE FROM {table}")
            else:
                conn.execute(f"DELETE FROM {table} WHERE role=?",(role,))
        conn.execute("DELETE FROM idx_meta WHERE key IN (?,?,?)",
                     ("role_epoch:"+role,"model_space:"+role,"certified_epoch:"+role))

    def invalidate(self,role):
        if self.memory is None and not (self.path and self.path.exists()):
            return
        with self.connection(write=True,repair=False) as conn:
            self.clear(conn,role)
            conn.commit()
            if self.path:
                checkpoint_until_clean(conn,monotonic()+.65)

    @staticmethod
    def _independent_append(db,role,previous,epoch):
        """A new unannotated chronological tail cannot change earlier privacy
        transitions. Raw field updates can supersede old sources, so exclude
        those, every governed/typed role, and any incomplete prior epoch.
        """
        from persona_memory.ledger.raw_context import _state_surface
        from persona_memory.ledger.lexicon import scope
        if not previous or previous.startswith("retained:"):
            return False
        before,after=json.loads(previous),json.loads(epoch)
        if (len(before)!=len(after) or before[:3]!=after[:3] or after[1] or after[5]
                or before[5:]!=after[5:] or before[3]+1!=after[3] or not before[4]
                or before[4]>=after[4]):
            return False
        text,session,stamp=db.execute("""SELECT full_text,session_id,created_at FROM v2_raw_spans
            WHERE role=? AND rowid=?""",(role,after[4])).fetchone()
        if db.execute("SELECT 1 FROM v2_raw_spans WHERE role=? AND created_at>? LIMIT 1",
                      (role,stamp)).fetchone():
            return False
        return not _state_surface(text,scope(text,session))[1]

    @staticmethod
    def trusted(conn,role,expected):
        rows=dict(conn.execute("SELECT key,value FROM idx_meta WHERE key IN (?,?)",
                               ("role_epoch:"+role,"certified_epoch:"+role)))
        mark=rows.get("role_epoch:"+role)
        cert=rows.get("certified_epoch:"+role)
        if not cert or mark not in (expected,"retained:"+expected):
            return None
        try:
            old=json.loads(cert)
            if not isinstance(old,list) or len(old)!=8 or old[0]!=PRIVACY_POLICY_VERSION:
                return None
        except (TypeError,ValueError):
            return None
        return cert if mark!=expected or cert==expected else None

    @staticmethod
    def _reject_invalid(conn,role,previous):
        conn.execute("""DELETE FROM span_vectors AS v WHERE role=? AND NOT (
            v.auth_epoch IS ? AND typeof(v.dims)='integer' AND v.dims>0
            AND typeof(v.norm_vec_blob)='blob' AND length(v.norm_vec_blob)=8*v.dims
            AND EXISTS(SELECT 1 FROM indexed_spans s WHERE s.role=v.role AND s.span_id=v.span_id
                AND s.auth_epoch=? AND s.text_hash=v.text_hash AND s.restricted_audience=0))""",
            (role,previous,previous))

    @staticmethod
    def _remove(conn,role,ids):
        if ids:
            payload=json.dumps(list(ids))
            for table in _TABLES:
                conn.execute(f"DELETE FROM {table} WHERE role=? AND span_id IN (SELECT value FROM json_each(?))",
                             (role,payload))

    @staticmethod
    def _certify(conn,role,previous,epoch):
        with timing("certificate_update_ms"):
            if previous and previous!=epoch:
                conn.execute("UPDATE span_vectors SET auth_epoch=? WHERE role=? AND auth_epoch=?",
                             (epoch,role,previous))
            conn.execute("UPDATE indexed_spans SET auth_epoch=? WHERE role=? AND auth_epoch IS NOT ?",
                         (epoch,role,epoch))
            conn.executemany("INSERT OR REPLACE INTO idx_meta VALUES(?,?)",
                             ((prefix+role,epoch) for prefix in ("role_epoch:","certified_epoch:")))

    @staticmethod
    def _isolated(db,role,turn):
        from ..ledger.raw_context import _state_surface,binding_key,dependent
        from ..ledger.lexicon import scope
        row=db.execute("SELECT full_text,session_id FROM v2_raw_spans WHERE role=? AND turn_id=?",
                       (role,turn)).fetchone()
        if not row or dependent(row[0]) or _state_surface(row[0],scope(*row))[0]:
            return False
        return not (db.execute("""SELECT 1 FROM v2_bitemporal_events e WHERE role=? AND turn_id=?
                    AND (substr(event_id,1,length(turn_id)+5)!=turn_id||'.ann.' OR modality!='occurred' OR slot_key IS NOT NULL
                         OR alias_group_id IS NOT NULL OR update_intent IS NOT 'assert'
                         OR EXISTS(SELECT 1 FROM v2_claim_evidence d WHERE d.role=e.role
                              AND (d.claim_event_id=e.event_id OR d.evidence_event_id=e.event_id))) LIMIT 1""",
                               (role,turn)).fetchone() or
                    db.execute("SELECT 1 FROM confirmations WHERE role=? AND (key=? OR source_turn=?) LIMIT 1",
                               (role,binding_key(turn),turn)).fetchone() or
                    db.execute("""SELECT 1 FROM v2_sovereignty_log WHERE role=? AND action_type='CORRECTION'
                        AND (target_turn_id=? OR (json_valid(scope_rule) AND json_extract(scope_rule,'$.source_turn_id')=?))
                        LIMIT 1""",(role,turn,turn)).fetchone())

    @staticmethod
    def complete(conn,role,epoch):
        return bool(conn.execute("SELECT 1 FROM idx_meta WHERE key=? AND value=?",
                                 ("role_epoch:"+role,epoch)).fetchone())

    def _retain_authorized(self,conn,db,role,previous,epoch):
        if not previous:
            self.clear(conn,role)
            return
        self._reject_invalid(conn,role,previous)
        authorized={span_id(s):sha256(s.text.encode()).hexdigest() for s,_ in self.open_spans(db,role)}
        existing={row[0]:row[1:] for row in conn.execute(
            "SELECT span_id,text_hash,auth_epoch,restricted_audience FROM indexed_spans WHERE role=?",(role,))}
        keep={sid for sid,(digest,cert,restricted) in existing.items()
              if cert==previous and restricted==0 and digest==authorized.get(sid)}
        self._remove(conn,role,existing.keys()-keep)
        self._certify(conn,role,previous,epoch)
        # A grant can expose new spans. Materialize those only on a fresh snapshot.
        if keep!=authorized.keys():
            conn.execute("UPDATE idx_meta SET value=? WHERE key=?",("retained:"+epoch,"role_epoch:"+role))

    def prune(self,db,role,before,*,isolated_turn=None):
        if self.memory is None and not (self.path and self.path.exists()):
            return
        epoch=auth_epoch(db,role)
        with self.connection(write=True) as conn, timing("authorization_scan_ms"):
            # Keep both scans and dirty pages in the same bounded, on-demand
            # cache for this short-lived writer. Commit and close remain synchronous.
            if self.path:
                conn.execute('PRAGMA cache_size=-131072')
            previous=self.trusted(conn,role,before)
            if (isolated_turn and previous==before and self.complete(conn,role,before) and self._isolated(db,role,isolated_turn)
                    and not conn.execute("""SELECT 1 FROM indexed_spans WHERE role=? AND
                        (auth_epoch IS NOT ? OR restricted_audience IS NOT 0) LIMIT 1""",(role,before)).fetchone()):
                self._reject_invalid(conn,role,previous)
                ids=[r[0] for r in conn.execute("SELECT span_id FROM indexed_spans WHERE role=? AND turn_id=?",
                                                (role,isolated_turn))]
                self._remove(conn,role,ids)
                self._certify(conn,role,previous,epoch)
            else:
                self._retain_authorized(conn,db,role,previous,epoch)

    def finish_erasure(self,db,role):
        # The caller has reserved the current authority, including newer commits.
        if self.memory is None and not (self.path and self.path.exists()):
            return
        with self.connection(write=True,repair=False) as conn:
            epoch=auth_epoch(db,role)
            self._retain_authorized(conn,db,role,self.trusted(conn,role,epoch),epoch)
            # Old or interrupted index writers may have left a dangling FTS
            # document. Rebuilding alone would faithfully reproduce it.
            for table in ("span_fts","span_sessions","span_entities","span_slots"):
                conn.execute(f"""DELETE FROM {table} WHERE role=? AND NOT EXISTS
                     (SELECT 1 FROM indexed_spans s WHERE s.role={table}.role AND s.span_id={table}.span_id)""",
                     (role,))
            conn.execute("INSERT INTO span_fts(span_fts) VALUES('rebuild')")
            measure("fts_integrity_calls")
            conn.execute("INSERT INTO span_fts(span_fts) VALUES('integrity-check')")
            conn.commit()
            if self.path:
                checkpoint_until_clean(conn,monotonic()+.65)

    def renew_annotations(self,db,role,before):
        # Independent occurrences do not change raw sentence boundaries. Recheck
        # the exact surviving intervals once, including mixed or restricted turns.
        if self.memory is None and not (self.path and self.path.exists()):
            return
        with self.connection(write=True) as conn:
            self._retain_authorized(conn,db,role,self.trusted(conn,role,before),auth_epoch(db,role))

    def retain_after_ingest(self,db,role,before):
        if self.memory is None and not (self.path and self.path.exists()):
            return
        with self.connection(write=True) as conn:
            previous=self.trusted(conn,role,before)
            if not previous:
                self.clear(conn,role)
                return
            epoch=auth_epoch(db,role)
            if before==epoch:
                return
            if not self._independent_append(db,role,previous,epoch):
                existing=dict(conn.execute("SELECT span_id,text_hash FROM indexed_spans WHERE role=?",(role,)))
                surviving={span_id(s) for s,_ in self.open_spans(db,role)
                           if existing.get(span_id(s))==sha256(s.text.encode()).hexdigest()}
                self._remove(conn,role,existing.keys()-surviving)
            conn.execute("INSERT OR REPLACE INTO idx_meta VALUES(?,?)",("role_epoch:"+role,"retained:"+epoch))

    @staticmethod
    def _governed(decision,span,events):
        from persona_memory.ledger.governance import rule, silent_matches
        from persona_memory.ledger.stage_manager import check_compliance
        cfg=rule(decision["scope_rule"])
        if cfg.get("op") in ("detach_cue","paragraph_boundary","turn_privacy","audience_unseal"):
            return False
        if decision["target_turn_id"]==span.turn_id:
            return True
        if decision["action_type"]!="SILENT_SCOPE":
            return False
        if not check_compliance(span.text,[cfg]):
            return True
        if any(cfg.get(key) and cfg[key] in span.text for key in ("target_topic","entity_key")):
            return True
        # A session-scoped or expiring denial still disqualifies a globally reusable vector.
        return any(silent_matches(decision,e,span.at,cfg.get("session_id"),False,audience)
                   for e in events for audience in ("private","bystander_present"))

    def open_spans(self,db,role):
        from persona_memory.ledger.disclosure import ReadFrame
        # Use the ledger clock, including synthetic clocks and future recorded cuts.
        at=db.execute("""SELECT max(t) FROM (SELECT max(created_at) t FROM v2_raw_spans WHERE role=?
            UNION ALL SELECT max(recorded_from) FROM v2_bitemporal_events WHERE role=?
            UNION ALL SELECT max(created_at) FROM v2_sovereignty_log WHERE role=?)""",(role,)*3).fetchone()[0] or 0
        from persona_memory.ledger.disclosure import _DERIVATION
        require_live(db,role)
        public=ReadFrame(db,role,at,at,audience_context="private",_access=_DERIVATION)
        def candidates(frame):
            from persona_memory.ledger.span_recall import sentence_spans
            raw=frame._raw_candidates()
            events=(*frame.current(),*frame.planned_evidence("plan"),*frame.planned_evidence("commitment"),
                    *frame.negative_evidence(),*frame.soft_uncertain())
            spans={}
            for whole in raw.values():
                if not whole.parent and whole.turn_id not in frame._raw_intervals:
                    for part in frame.literal_segments(whole):
                        spans.update((span_id(s),s) for s in sentence_spans(part))
            for s in frame.supported_spans(events):
                if s.turn_id not in raw or s.turn_id in frame._raw_intervals:
                    spans[span_id(s)]=s
            return spans
        for span in candidates(public).values():
            turn=span.turn_id
            if public.audience_restricts(turn) or public.hidden.get(turn):
                continue
            if any(self._governed(d,span,public.turns.get(turn,())) for d in public.governance):
                continue
            original=db.execute("SELECT substr(full_text,?,?) FROM v2_raw_spans WHERE role=? AND turn_id=?",
                                (span.start+1,len(span.text),role,turn)).fetchone()
            if original and original[0]==span.text:
                yield span,public.turns.get(turn,())

    def ensure(self,conn,db,role,trace=None,*,foreground=False):
        from persona_memory.ledger.hybrid_recall import _terms
        epoch=auth_epoch(db,role)
        previous=self.trusted(conn,role,epoch)
        rebuild=previous is None
        if rebuild:
            self.clear(conn,role)
        else:
            complete=previous==epoch and self.complete(conn,role,epoch)
            # Keep stale single-sided evidence diagnosable on foreground reads.
            # Publication and every certificate transition purge it first.
            if not foreground or not complete:
                self._reject_invalid(conn,role,previous)
            if complete and not conn.execute("""SELECT 1 FROM indexed_spans WHERE role=?
                    AND (auth_epoch IS NOT ? OR restricted_audience IS NOT 0) LIMIT 1""",
                    (role,epoch)).fetchone():
                return False
            if foreground and complete:
                self._reject_invalid(conn,role,previous)
        prior={r["span_id"]:tuple(r) for r in conn.execute("SELECT * FROM indexed_spans WHERE role=?",(role,))}
        delta=dict(added=0,removed=0,changed=0,metadata_changed=0,unchanged=0)

        def remove(sid, keep_vector=False):
            for table in _TABLES:
                if keep_vector and table=="span_vectors":
                    continue
                conn.execute(f"DELETE FROM {table} WHERE role=? AND span_id=?",(role,sid))

        for span,events in self.open_spans(db,role):
            turn=span.turn_id
            sid=span_id(span)
            end=span.start+len(span.text)
            refs=[e for e in events if e["char_start"]<end and e["char_end"]>span.start]
            entities=sorted({e["entity_key"] for e in refs if e["entity_key"]})
            slots=sorted({e["slot_key"] for e in refs if e["slot_key"]})
            digest=sha256(span.text.encode()).hexdigest()
            row=(role,sid,turn,span.session_id,span.start,end,span.at,span.speaker,span.domain,span.text,digest,
                 json.dumps([e["event_id"] for e in refs]),json.dumps(entities),json.dumps(slots),epoch,0)
            old=prior.pop(sid,None)
            if old is None:
                delta["added"]+=1
            elif old[:-2]==row[:-2] and old[-1]==0:
                delta["unchanged"]+=1
                continue
            else:
                same=old[:11]==row[:11] and old[-1]==0
                delta["metadata_changed" if same else "changed"]+=1
                remove(sid,same)
            conn.execute("INSERT INTO indexed_spans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",row)
            words=re.findall(r"[a-z0-9]+",span.text.casefold())
            conn.execute("INSERT INTO span_fts VALUES(?,?,?)",(role,sid," ".join([*_terms(span.text),*words,*entities])))
            for table,keys in [("span_entities",entities),("span_slots",slots)]:
                conn.executemany(f"INSERT INTO {table} VALUES(?,?,?)",((role,k,sid) for k in keys))
            conn.execute("INSERT INTO span_sessions VALUES(?,?,?,?,?)",(role,span.session_id,span.at,turn,sid))
        self._remove(conn,role,prior)
        delta["removed"]=len(prior)
        self._certify(conn,role,previous,epoch)
        if trace is not None:
            trace["index_delta"]=delta
        return rebuild

    def vectors(self,frame,ids,embedder,query,trace):
        return frame.vector_plan.resolve(frame,ids,embedder,query,trace)
