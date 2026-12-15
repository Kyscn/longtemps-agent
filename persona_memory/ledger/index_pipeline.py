"""Short authority snapshots, lock-free inference and conditional publication."""
from array import array
from contextlib import ExitStack
from persona_memory.retrieval.local_embedding import LedgerEncoder, ModelChanged, diagnosed, diagnostic_fields
from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPException
import json
import sqlite3

from persona_memory.store.index_coordination import retry_busy
from persona_memory.store.ledger_index import (PRIVACY_POLICY_VERSION, auth_epoch, normalized,
                                                require_live, span_id)
from . import index_status
from .governance import rule


@dataclass(frozen=True)
class SpanTicket:
    role: str
    span_id: str
    turn_id: str
    char_start: int
    char_end: int
    text_hash: str
    source_hash: str
    session_id: str
    auth_epoch: str
    permission_version: int
    policy_version: int
    model_space: str
    text: str = field(repr=False)
    dependencies: tuple = field(default=(),repr=False)


@dataclass(frozen=True)
class Accepted:
    encoder: object
    batch: tuple = field(repr=False)

    def compute(self):
        return self.encoder(list(self.batch))


def accept(encoder, batch):
    # Acceptance transfers an immutable copy, never runs an ordinary callable.
    if callable(getattr(type(encoder),"accept",None)):
        return encoder.accept(tuple(batch))
    return Accepted(encoder,tuple(batch))


def diagnostics():
    return dict(query_embed_calls=0,passage_embed_calls=0,index_rebuilt=False,skipped_before_send=0,
                discarded_revoked=0,discarded_changed=0,discarded_space_changed=0,
                already_published=0,published=0)


def active(conn,role):
    row=conn.execute("SELECT value FROM idx_meta WHERE key=?",("model_space:"+role,)).fetchone()
    return row[0] if row else None


def source_hash(db,role,turn):
    row=db.execute("SELECT content_hash,op_id,request_hash FROM v2_raw_spans WHERE role=? AND turn_id=?",
                   (role,turn)).fetchone()
    return sha256(json.dumps(tuple(row)).encode()).hexdigest() if row else None


def dependencies(db,role,turn):
    """Freeze evidence edges before a deletion can cascade away the parent."""
    from .raw_context import binding_key
    rows=db.execute("""WITH RECURSIVE parents(id) AS (
        SELECT event_id FROM v2_bitemporal_events WHERE role=? AND turn_id=?
        UNION SELECT e.evidence_event_id FROM v2_claim_evidence e JOIN parents p
            ON p.id=e.claim_event_id WHERE e.role=?)
        SELECT DISTINCT turn_id FROM v2_bitemporal_events WHERE role=? AND event_id IN parents""",
        (role,turn,role,role))
    turns={r[0] for r in rows}
    turns.update(r[0] for r in db.execute("SELECT source_turn FROM confirmations WHERE role=? AND key=?",
                                         (role,binding_key(turn))))
    return tuple(sorted(turns-{turn}))


def authorization_interrupted(db,ticket,index,span,events):
    # Read the raw log, not just currently active decisions. Undo cannot revive a lease.
    from types import SimpleNamespace
    from .entity_control import token
    for d in db.execute("""SELECT * FROM v2_sovereignty_log WHERE role=? AND permission_version>?
                           ORDER BY permission_version""",(ticket.role,ticket.permission_version)):
        cfg=rule(d["scope_rule"])
        if cfg.get("op")=="revoke":
            continue
        if d["target_turn_id"] in (ticket.turn_id,*ticket.dependencies) or index._governed(d,span,events):
            return True
        if cfg.get("op")=="entity_block":
            text=ticket.text.casefold()
            if (any(e["event_id"] in cfg["events"] for e in events) or
                any(token(text[i:i+n]) in cfg["keys"] for n in cfg["lengths"] for i in range(len(text)-n+1))):
                return True
        if d["action_type"]=="SILENT_SCOPE":
            for parent in ticket.dependencies:
                row=db.execute("SELECT full_text,created_at FROM v2_raw_spans WHERE role=? AND turn_id=?",
                               (ticket.role,parent)).fetchone()
                refs=[dict(r) for r in db.execute("SELECT * FROM v2_bitemporal_events WHERE role=? AND turn_id=?",
                                                  (ticket.role,parent))]
                if not row or index._governed(d,SimpleNamespace(turn_id=parent,text=row[0],at=row[1]),refs):
                    return True
    return False


def refresh_existing_coverage(index,db,role,space):
    epoch=auth_epoch(db,role)
    with index.peek_existing() as conn:
        if conn is None:
            total=sum(1 for _ in index.open_spans(db,role))
            return index_status.VectorCoverage(total,0,total)
        cert=index.trusted(conn,role,epoch)
        if not cert:
            raise ValueError("unverified sidecar epoch")
        if conn.execute("""SELECT 1 FROM indexed_spans WHERE role=? AND
                (auth_epoch IS NOT ? OR restricted_audience IS NOT 0) LIMIT 1""",(role,cert)).fetchone():
            raise ValueError("stale span certificate")
        counts=index_status.coverage(conn,role,space,epoch)
        actual=conn.execute("SELECT count(*) FROM span_vectors WHERE role=? AND model_space=?",
                            (role,space)).fetchone()[0]
        if actual!=counts.available:
            raise ValueError("invalid vector certificate")
        if cert!=epoch or not index.complete(conn,role,epoch):
            total=sum(1 for _ in index.open_spans(db,role))
            return index_status.VectorCoverage(total,counts.available,total-counts.available)
        return counts


def still_eligible(ticket,current,db,index):
    pair=current.get(ticket.span_id)
    if not pair:
        return "revoked"
    span,events=pair
    if (ticket.policy_version!=PRIVACY_POLICY_VERSION or span.turn_id!=ticket.turn_id or
        span.session_id!=ticket.session_id or span.start!=ticket.char_start or
        span.start+len(span.text)!=ticket.char_end or span.text!=ticket.text or
        sha256(span.text.encode()).hexdigest()!=ticket.text_hash or
        source_hash(db,ticket.role,ticket.turn_id)!=ticket.source_hash):
        return "changed"
    if authorization_interrupted(db,ticket,index,span,events):
        return "revoked"
    return None


MODEL_ERRORS=(OSError,ValueError,TypeError,RuntimeError,ArithmeticError,KeyError,HTTPException)


def _normalize(index, vector):
    try:
        return normalized(vector)
    except MODEL_ERRORS as error:
        diagnosed(error, "normalize", vector_index=index)
        raise


class Pipeline:
    def __init__(self,ledger,role,encoder,model_space,trace):
        self.ledger,self.index,self.role=ledger,ledger.ledger_index,role
        self.encoder,self.space_arg,self.trace=encoder,model_space,trace
        self.space=None
        self.provider="HEALTHY"
        self.counts=index_status.EMPTY
        self.online=False
        self.invalid=False
        self.epoch=None
        self.queries={}
        self.attempted=False
        self.guard=None

    def current_model(self):
        from persona_memory.retrieval.local_embedding import LocalEmbedding
        owner=getattr(self.space_arg,"__self__",None)
        return not isinstance(owner,LocalEmbedding) or owner.is_current_space(self.space)

    def update(self):
        index_status.status(self.trace,self.counts,self.provider,online=self.online,invalid=self.invalid)

    def fail(self,error):
        self.provider="DEGRADED_LEXICAL"
        self.trace["provider_error"]=type(error).__name__
        detail = diagnostic_fields(error)
        if detail:
            self.trace["provider_error_detail"] = detail
        else:
            self.trace.pop("provider_error_detail", None)
        self.update()

    def discover(self):
        if not self.encoder:
            if self.online:
                self.provider="DEGRADED_LEXICAL"
            return
        try:
            self.space=self.index.space(self.encoder,self.space_arg)
        except (PermissionError,sqlite3.Error):
            raise
        except MODEL_ERRORS as error:
            self.fail(error)

    def observe(self,point,tickets):
        self.index.observe(point,role=self.role,auth_epoch=self.epoch,
            permission_version=self.version,span_ids=tuple(t.span_id for t in tickets),
            text_hashes=tuple(t.text_hash for t in tickets),main_in_transaction=False,
            side_in_transaction=self.index.in_transaction())

    def tickets(self,db,conn,ids=None):
        selected=set(ids) if ids is not None else None
        result=[]
        has_edges=bool(db.execute("SELECT 1 FROM v2_claim_evidence WHERE role=? LIMIT 1",(self.role,)).fetchone()
                       or db.execute("SELECT 1 FROM confirmations WHERE role=? LIMIT 1",(self.role,)).fetchone())
        rows=conn.execute("""SELECT s.* FROM indexed_spans s LEFT JOIN span_vectors v
            ON s.role=v.role AND s.span_id=v.span_id AND s.text_hash=v.text_hash AND s.auth_epoch=v.auth_epoch
            AND v.model_space=? WHERE s.role=? AND s.restricted_audience=0 AND v.span_id IS NULL
            ORDER BY s.rowid""",(self.space,self.role))
        for row in rows:
            if selected is not None and row["span_id"] not in selected:
                continue
            result.append(SpanTicket(self.role,row["span_id"],row["turn_id"],row["char_start"],row["char_end"],
                row["text_hash"],source_hash(db,self.role,row["turn_id"]),row["session_id"],self.epoch,
                self.version,PRIVACY_POLICY_VERSION,self.space,row["text"],
                dependencies(db,self.role,row["turn_id"]) if has_edges else ()))
        if ids is not None:
            positions={sid:i for i,sid in enumerate(ids)}
            result.sort(key=lambda t:positions[t.span_id])
        return tuple(result)

    @retry_busy
    def snapshot(self,background=True):
        with self.index.send_gate.hold(), self.ledger._transaction() as db:
            self.epoch=auth_epoch(db,self.role)
            self.version=json.loads(self.epoch)[2] or 0
            if self.guard and not self.guard(db):
                return None
            with self.index.connection(write=True) as conn:
                self.trace["index_rebuilt"] |= self.index.ensure(conn,db,self.role,self.trace,foreground=not background)
                configured=active(conn,self.role)
                if self.space and not self.current_model():
                    self.invalid=True
                elif self.space and (background or not configured or
                                   configured.startswith("anonymous:") and not self.online and not self.attempted):
                    if self.space!=configured:
                        conn.execute("INSERT OR REPLACE INTO idx_meta VALUES(?,?)",
                                     ("model_space:"+self.role,self.space))
                elif self.space and configured!=self.space:
                    self.invalid=True
                    self.fail(diagnosed(ValueError("model space mismatch"), "model_changed"))
                self.counts=index_status.coverage(conn,self.role,self.space or configured,self.epoch)
                self.update()
                return self.tickets(db,conn) if background and self.space and not self.invalid else ()

    def check(self,db,tickets):
        require_live(db,self.role)
        current={span_id(s):(s,events) for s,events in self.index.open_spans(db,self.role)} if tickets else {}
        return [still_eligible(t,current,db,self.index) for t in tickets]

    def refresh(self,db):
        from persona_memory.store.index_coordination import busy
        try:
            self.counts=refresh_existing_coverage(self.index,db,self.role,self.space)
        except (sqlite3.DatabaseError,ValueError) as error:
            if busy(error):
                raise
            self.invalid=True
            self.trace["coverage_error"]=type(error).__name__
        self.update()

    @retry_busy
    def preflight(self,tickets):
        # Retry only pre-send work. Transfer the gate across the handoff so
        # neither a busy publication nor a transport exception resends a body.
        with ExitStack() as gates:
            gates.enter_context(self.index.send_gate.hold())
            with self.ledger._transaction() as db:
                reasons=self.check(db,tickets)
                if self.guard and not self.guard(db):
                    return None
                if tickets and all(reasons):
                    self.refresh(db)
                if not self.current_model():
                    self.invalid=True
                    self.trace["discarded_space_changed"]+=len(tickets)
                    self.update()
                    return None
                approved=tuple(t for t,reason in zip(tickets,reasons) if not reason)
            return approved,gates.pop_all()

    def run_batch(self,tickets,queries=()):
        self.observe("H2",tickets)
        handoff=self.preflight(tickets)
        if handoff is None:
            return
        approved,gate=handoff
        with gate:
            self.trace["skipped_before_send"]+=len(tickets)-len(approved)
            batch=queries+tuple(t.text for t in approved)
            if not batch:
                return
            try:
                if isinstance(self.encoder,LedgerEncoder):
                    received=self.encoder.accept(batch,space=self.space,passage=bool(approved))
                else:
                    received=accept(self.encoder,batch)
            except ModelChanged:
                self.invalid=True
                self.trace["discarded_space_changed"]+=len(approved)
                self.update()
                return
            except (PermissionError,sqlite3.Error):
                raise
            except MODEL_ERRORS as error:
                self.fail(error)
                return
        self.observe("H3",approved)
        self.trace["query_embed_calls"]+=int(bool(queries))
        self.trace["passage_embed_calls"]+=int(bool(approved))
        try:
            vectors=tuple(_normalize(i, v) for i, v in enumerate(received.compute()))
            if len(vectors)!=len(batch) or len({len(v) for v in vectors})!=1:
                raise diagnosed(ValueError("invalid batch"),
                                "batch_length" if len(vectors)!=len(batch) else "dimension",
                                expected_batch=len(batch), actual_batch=len(vectors))
        except ModelChanged:
            self.invalid=True
            self.trace["discarded_space_changed"]+=len(approved)
            self.update()
            return
        except (PermissionError,sqlite3.Error):
            raise
        except MODEL_ERRORS as error:
            self.fail(error)
            return
        self.observe("H4",approved)
        if approved:
            with self.ledger._transaction() as db:
                preliminary=self.check(db,approved)
            self.observe("H5",approved)
            self.publish(approved,vectors[len(queries):],preliminary)
            self.observe("H6",approved)
        if not self.invalid:
            self.queries.update(zip(queries,vectors))

    @retry_busy
    def publish(self,tickets,vectors,preliminary):
        counts=diagnostics()
        with self.ledger._transaction(False,reserve=True) as db:
            epoch=auth_epoch(db,self.role)
            reasons=self.check(db,tickets)
            valid=[]
            for ticket,vector,before,now in zip(tickets,vectors,preliminary,reasons):
                reason=now or before
                if reason:
                    counts["discarded_"+reason]+=1
                else:
                    valid.append((ticket,vector))
            if valid:
                with self.index.connection(write=True) as conn:
                    configured=active(conn,self.role)
                    if (configured and configured!=self.space) or not self.current_model():
                        counts["discarded_space_changed"]=len(valid)
                        self.invalid=True
                    else:
                        self.trace["index_rebuilt"] |= self.index.ensure(conn,db,self.role,self.trace)
                        if not configured:
                            conn.execute("INSERT OR REPLACE INTO idx_meta VALUES(?,?)",
                                         ("model_space:"+self.role,self.space))
                        dims=conn.execute("SELECT dims FROM span_vectors WHERE role=? AND model_space=? LIMIT 1",
                                          (self.role,self.space)).fetchone()
                        if dims and dims[0]!=len(valid[0][1]):
                            self.invalid=True
                            self.fail(diagnosed(ValueError("dimension mismatch"), "dimension",
                                                expected_dim=dims[0], actual_dim=len(valid[0][1])))
                            counts["discarded_space_changed"]=len(valid)
                        else:
                            for t,v in valid:
                                cursor=conn.execute("""INSERT OR IGNORE INTO span_vectors
                                    SELECT role,span_id,?,?,?,auth_epoch,text_hash FROM indexed_spans
                                    WHERE role=? AND span_id=? AND auth_epoch=? AND text_hash=? AND restricted_audience=0""",
                                    (self.space,len(v),v.tobytes(),self.role,t.span_id,epoch,t.text_hash))
                                if cursor.rowcount==1:
                                    counts["published"]+=1
                                elif conn.execute("""SELECT 1 FROM span_vectors WHERE role=? AND span_id=?
                                    AND model_space=? AND text_hash=? AND auth_epoch=?""",
                                    (self.role,t.span_id,self.space,t.text_hash,epoch)).fetchone():
                                    counts["already_published"]+=1
                                else:
                                    counts["discarded_changed"]+=1
                        self.counts=index_status.coverage(conn,self.role,self.space,epoch)
            else:
                self.refresh(db)
        for name,value in counts.items():
            if value:
                self.trace[name]+=value
        self.update()


def sync(ledger,role,embedder,model_space,batch_size):
    trace=diagnostics()
    with ledger._transaction() as db:
        require_live(db,role)
    pipeline=Pipeline(ledger,role,embedder,model_space,trace)
    pipeline.discover()
    tickets=pipeline.snapshot()
    pipeline.observe("H1",tickets)
    native=isinstance(embedder,LedgerEncoder)
    physical_batch=min(batch_size,8) if native else batch_size
    i=0
    while i<len(tickets):
        end=min(i+physical_batch,len(tickets))
        if native:
            # Keep a single long passage intact: never certify a truncated source.
            size=len(tickets[i].text)
            for j in range(i+1,end):
                size+=len(tickets[j].text)
                if size>4096:
                    end=j
                    break
        pipeline.run_batch(tickets[i:end])
        i=end
        if pipeline.provider!="HEALTHY" or pipeline.invalid:
            break
    pipeline.update()
    return trace


class PlanReady(Exception):
    """Return control to the caller before running a model."""


class QueryPlan(Pipeline):
    def __init__(self,ledger,role,encoder,model_space,trace,online):
        super().__init__(ledger,role,encoder,model_space,trace)
        self.online=online
        self.channels={}
        self.cached={}
        self.pending=()
        self.prefix=()

    def resolve(self,frame,ids,embedder,query,trace):
        ids=tuple(dict.fromkeys(ids))
        if not embedder or not self.space or self.invalid or self.provider!="HEALTHY":
            if ids and (self.online or embedder):
                trace["inventory_vector_incomplete"]=True
            return {},None
        conn=frame.index_db
        if active(conn,self.role)!=self.space or not self.current_model():
            self.invalid=True
            self.update()
            trace["inventory_vector_incomplete"]=True
            return {},None
        permitted=set(ids)
        if self.attempted and not self.pending and permitted <= self.cached.keys():
            cached={sid:v for sid,v in self.cached.items() if sid in permitted}
        else:
            cached={r[0]:array("d",r[1]) for r in conn.execute("""SELECT v.span_id,v.norm_vec_blob
                FROM span_vectors v JOIN indexed_spans s USING(role,span_id,auth_epoch,text_hash)
                WHERE role=? AND model_space=? AND auth_epoch=? AND restricted_audience=0
                AND typeof(v.norm_vec_blob)='blob' AND typeof(v.dims)='integer' AND v.dims>0 AND length(v.norm_vec_blob)=8*v.dims""",
                (self.role,self.space,self.epoch)) if r[0] in permitted}
            # A subsequent authorized witness projection can request a superset.
            # Only merge epoch-checked warm vectors, never schedule a second batch.
            if self.attempted:
                self.cached.update(cached)
        missing=[sid for sid in ids if sid not in cached]
        if missing and (self.online or self.attempted):
            trace["inventory_vector_incomplete"]=True
        if not cached and (not missing or self.online):
            return {},None
        prefix=query if isinstance(query,tuple) else (query,)
        if not self.attempted:
            self.pending=() if self.online else self.tickets(frame.db,conn,missing)
            self.prefix=prefix
            self.cached=cached
            raise PlanReady()
        if not cached or not all(q in self.queries for q in prefix):
            trace["inventory_vector_incomplete"]=True
            return {},None
        vectors=[self.queries[q] for q in prefix]
        if any(len(v)!=len(vectors[0]) for v in cached.values()):
            self.invalid=True
            self.fail(diagnosed(ValueError("query dimension mismatch"), "dimension",
                                actual_dim=len(vectors[0])))
            trace["inventory_vector_incomplete"]=True
            return {},None
        return cached,vectors if isinstance(query,tuple) else vectors[0]

    def compute(self):
        self.attempted=True
        self.observe("H1",self.pending)
        self.run_batch(self.pending,self.prefix)
