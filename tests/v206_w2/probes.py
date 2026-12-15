"""Independent assertions for incremental authority. Run inside the verification sandbox."""
from contextlib import contextmanager, ExitStack, closing
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier, Event, local
from time import perf_counter
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/v206_w1"),str(ROOT/"tests/v205_w4")]
import resource_limit
import scale
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager, ClaimInput, Evidence
from persona_memory.ledger.index_status import coverage
from persona_memory.store.ledger_index import auth_epoch
from persona_memory.store.index_coordination import metrics
from persona_memory.app.service import Service
from persona_memory.retrieval.local_embedding import MODEL,DIM,SCHEMA,LocalEmbedding

OPEN=scale.OPEN
SPACE="inspection"
MARK="BirchErasure73519"
NEW=["ollama",MODEL+"@replacement",DIM,SCHEMA]
OLD=["ollama",MODEL+"@initial",DIM,SCHEMA]
FIELDS=("send_gate_wait_ms","side_gate_wait_ms","main_busy_retries","side_busy_retries",
        "quick_check_calls","fts_integrity_calls","authorization_scan_ms","certificate_update_ms","checkpoint_ms")


def stats():
    return dict.fromkeys(FIELDS,0)


@contextmanager
def pair():
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"main.db"
        with LedgerStore(p) as a,LedgerStore(p) as b:
            yield a,b,p


def add(db,key,text=None,events=(),speaker="user",at=100):
    return db.ingest_span("r",RawSpanInput(str(key),"s",text or f"第{key}本册子放在橱柜。",at,
                          "put"+str(key),speaker),events,**OPEN)


def decide(db,key="1",action="DISABLE",op="off",**opts):
    return db.record_decision("r",action,str(key),20001,op_id=op,**opts)


def sync(db,encoder=None,space=None):
    if encoder is None:
        encoder=scale.Encoder()
    return db.sync_index("r",encoder,space or encoder.model_space,batch_size=10000)


def snap(db):
    with db._transaction() as main, db.ledger_index.connection(write=False) as c:
        epoch=auth_epoch(main,"r")
        rows=list(c.execute("""SELECT s.turn_id,s.span_id,v.norm_vec_blob,s.auth_epoch,v.auth_epoch,
                s.text_hash,v.text_hash FROM indexed_spans s JOIN span_vectors v USING(role,span_id)
                WHERE s.role='r'"""))
        assert all(se==ve==epoch and sh==vh for _,_,_,se,ve,sh,vh in rows)
        return {(turn,sid):blob for turn,sid,blob,*_ in rows}


def front(db,encoder,n):
    trace={}
    cue=StageManager(db).prepare_recall("r","还记得册子在哪里吗？",30000,30000,session_id="s",
        force_recall=True,online_query_only=True,trace=trace,embedder=encoder,**OPEN)
    assert cue.retrieval_status=="OK" and cue.index_freshness=="FRESH" and trace["passage_embed_calls"]==0,trace
    assert cue.vector_coverage.available==n
    return cue.retrieval_status


def clean(path,marker=MARK):
    for item in path.parent.rglob("*"):
        if item.is_file():
            raw=item.read_bytes()
            assert all(marker.encode(enc) not in raw for enc in ("utf8","utf-16-le")),item.name
    for file,tables in [(path,("active_fts_data","archive_fts_data")),
                        (Path(str(path)+".ledger_index.sqlite3"),("span_fts_data",))]:
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as conn:
            for table in tables:
                for block, in conn.execute(f"SELECT block FROM {table}"):
                    assert all(marker.encode(enc) not in (block or b"") for enc in ("utf8","utf-16-le"))


def withdrawal(kind):
    with pair() as (a,b,path):
        enc=scale.Encoder()
        scale.populate(a,99)
        add(a,"100",MARK+"在书柜。",at=100)
        assert sync(a,enc)["published"]==100
        before=snap(a)
        assert len(before)==100
        if kind=="entity":
            result=b.forget_entity("r","桦木",aliases=[MARK],created_at=20100,op_id="entity")
            assert result["affected_turns"]==1
        else:
            decide(b,"100",kind,scope_rule=dict(v=2,target_topic=MARK,forbidden_terms=[MARK])
                   if kind=="SILENT_SCOPE" else None)
        after=snap(a)
        assert after=={k:v for k,v in before.items() if k[0]!="100"} and len(after)==99
        if kind in ("TOMBSTONE_DELETE","entity"):
            clean(path)
        status=front(b,enc,99)
        enc.calls.clear()
        trace=sync(a,enc)
        assert not enc.calls and not trace["published"] and trace["vector_coverage"]["available"]==99
        result=dict(before=100,unchanged=99,reencoded=0,front=status)
    if kind in ("SILENT_SCOPE","entity"):
        with pair() as (a,b,p):
            for key,text in enumerate(["桦木在仓库。","新桦木在书柜。",MARK+"在一旁。","小瓶放在走廊。"]):
                add(a,key,text)
            assert sync(a)["published"]==4
            with patch.object(b.ledger_index,"prune",wraps=b.ledger_index.prune) as calls:
                if kind=="entity":
                    assert b.forget_entity("r","桦木",aliases=[MARK],created_at=20100,op_id="forget")["affected_turns"]==3
                    clean(p)
                else:
                    decide(b,"0",kind,scope_rule=dict(v=2,target_topic="桦木",forbidden_terms=[MARK]))
                assert calls.call_count==1
            assert [k[0] for k in snap(a)]==["3"]
            result.update(closure=3,prunes=1)
    return result


def sentences():
    with pair() as (a,b,_):
        add(a,1,"卡片在右边。日记在左边。书在中间。")
        add(a,2)
        assert sync(a)["published"]==4
        with a.ledger_index.connection() as c:
            ids=[r[0] for r in c.execute("SELECT span_id FROM indexed_spans WHERE turn_id='1'")]
            assert len(ids)==3
            for table in ("span_entities","span_slots"):
                c.executemany(f"INSERT INTO {table} VALUES('r','tag',?)",[(sid,) for sid in ids])
        decide(b)
        with a.ledger_index.connection() as c:
            for table in ("indexed_spans","span_vectors","span_sessions","span_fts","span_entities","span_slots"):
                assert not c.execute(f"SELECT 1 FROM {table} WHERE span_id IN (SELECT value FROM json_each(?))",
                                     (json.dumps(ids),)).fetchone()
        assert len(snap(a))==1
        return dict(sentences=len(ids),tables=6)


def performance():
    with pair() as (a,b,_):
        scale.populate(a,10000)
        enc=scale.Encoder()
        assert sync(a,enc)["published"]==10000
        before=snap(a)
        diag=stats()
        with metrics(diag),patch.object(b.ledger_index,"open_spans",side_effect=AssertionError("not targeted")):
            start=perf_counter()
            decide(b,"10000")
            ms=(perf_counter()-start)*1000
        after=snap(a)
        assert len(after)==9999 and after=={k:v for k,v in before.items() if k[0]!="10000"}
        enc.calls.clear()
        assert sync(a,enc)["published"]==0 and not enc.calls
        diag["scan_excluding_certificate_ms"]=diag["authorization_scan_ms"]-diag["certificate_update_ms"]
        assert ms<=350 and diag["quick_check_calls"]==diag["fts_integrity_calls"]==0,diag
        return dict(ms=ms,unchanged=len(after),reencoded=0,metrics=diag)


def corrupt():
    with pair() as (a,b,_):
        scale.populate(a,8)
        e=scale.Encoder()
        sync(a,e)
        with a.ledger_index.connection(write=True) as c:
            for k,command in enumerate(["auth_epoch='untrusted'","auth_epoch='untrusted'",
                                       "text_hash='wrong'","dims=dims+1","dims=0"],1):
                c.execute(f"UPDATE span_vectors SET {command} WHERE span_id IN (SELECT span_id FROM indexed_spans WHERE turn_id=?)",(str(k),))
            c.execute("UPDATE indexed_spans SET auth_epoch='untrusted' WHERE turn_id IN ('2','6')")
            c.execute("""INSERT INTO span_vectors SELECT role,'orphan',model_space,dims,norm_vec_blob,
                      auth_epoch,text_hash FROM span_vectors LIMIT 1""")
            assert coverage(c,"r",e.model_space).available==2
        decide(b,7)
        assert [k[0] for k in snap(a)]==["8"]
        with a.ledger_index.connection() as c:
            assert c.execute("SELECT count(*) FROM span_vectors").fetchone()[0]==1
            c.execute("UPDATE span_vectors SET auth_epoch='untrusted'")
            c.execute("UPDATE indexed_spans SET auth_epoch='untrusted'")
        assert sync(a,e)["published"]==7
        return dict(rejected=7,retained=1)


def retained():
    with pair() as (a,b,_):
        scale.populate(a,6)
        sync(a)
        old=snap(a)
        with a.ledger_index.connection() as c:
            for table in ("span_vectors","indexed_spans"):
                c.execute(f"UPDATE {table} SET auth_epoch='untrusted' WHERE span_id IN (SELECT span_id FROM indexed_spans WHERE turn_id='2')")
        add(b,"7")
        add(b,"8")
        decide(b)
        assert snap(a)=={k:v for k,v in old.items() if k[0] not in ("1","2")}
        assert sync(a)["published"]==3
        return dict(kept=4,added=2,reencoded_invalid=1)


def dead(point,damage=None):
    with pair() as (a,b,_):
        scale.populate(a,99)
        sync(a)
        add(a,100)
        path=a.ledger_index.path
        def hook(h,**kw):
            if h==point:
                decide(b,100)
                if damage=="absent":
                    path.unlink()
                if damage=="broken":
                    path.write_bytes(b"invalid")
        a.ledger_index._observe=hook
        result=sync(a)
        assert result["published"]==0
        assert result["skipped_before_send" if point=="H2" else "discarded_revoked"]==1
        if damage=="absent":
            assert not path.exists() and result["vector_coverage"]["pending"]==99
        elif damage=="broken":
            assert path.read_bytes()==b"invalid" and result["index_freshness"]=="INVALID"
        else:
            assert result["vector_coverage"]==dict(eligible=99,available=99,pending=0)
            assert result["index_freshness"]=="FRESH" and result["retrieval_status"]=="OK"
        return {k:result[k] for k in ("published","index_freshness","retrieval_status","vector_coverage")}


def proposal(a):
    def claim(text,kind,refs=()):
        return ClaimInput(quote=text,value_text="柳园",value_key="柳园",entity_key="柳园",value_type="place",
            predicate_class="residence",modality="state",claim_kind=kind,polarity="affirm",
            epistemic="asserted",stance="literal",evidence=refs)
    q="你是搬到柳园了吗？"
    parent=add(a,"parent",q,[claim(q,"assistant_utterance")],"assistant")[0]
    reply="对，搬了。"
    add(a,"child",reply,[claim(reply,"accepted_proposal",(Evidence(parent,"proposal"),))],at=102)


def undo():
    for point in ("H2","H5"):
        for kind in ("direct","evidence","entity"):
            with pair() as (a,b,_):
                if kind=="evidence":
                    proposal(a)
                else:
                    add(a,"parent","浅灰卡纸放在桌面。")
                def hook(h,**kw):
                    if h!=point:
                        return
                    if kind=="entity":
                        b.forget_entity("r","卡纸",mode="disable",created_at=200,op_id="ban")
                    else:
                        decide(b,"parent")
                    for i,d in enumerate(b.governance_log("r")):
                        b.revoke_decision("r",d["decision_id"],21000+i,op_id=f"undo{i}")
                a.ledger_index._observe=hook
                t=sync(a)
                n=2 if kind=="evidence" else 1
                assert t["skipped_before_send" if point=="H2" else "discarded_revoked"]==n,t
                assert t["published"]==0 and not snap(a)
                a.ledger_index._observe=None
                assert sync(b)["published"]==n
    return dict(expired_leases=8,revived=0)


def competing():
    with pair() as (a,b,_),ThreadPoolExecutor(2) as pool:
        scale.populate(a,12)
        rendezvous=Barrier(2,timeout=10)
        def stop(point,**kw):
            if point=="H5":
                rendezvous.wait()
        a.ledger_index._observe=b.ledger_index._observe=stop
        traces=list(pool.map(sync,[a,b]))
        assert sorted(t["published"] for t in traces)==[0,12]
        assert sorted(t["already_published"] for t in traces)==[0,12]
        assert len(snap(a))==12
        return dict(published=12,already_published=12,discarded=0)


class Wire:
    """HTTP test double that keeps send and response waits physically distinct."""
    state=local()

    def __init__(self,host,port,timeout):
        assert host=="127.0.0.1" and port==11434
        self.timeout=timeout

    def request(self,method,path,body,headers):
        self.size=len(json.loads(body)["input"])
        assert path=="/api/embed"
        self.callback=getattr(self.state,"callback",None)
        if self.callback:
            self.callback("send",self.timeout)

    def getresponse(self):
        if self.callback:
            self.callback("compute",self.timeout)
        return self

    status=200

    def read(self):
        return json.dumps({"embeddings":[[1.]+[0.]*(DIM-1)]*self.size}).encode()

    def close(self):
        pass


def rpc(s,method,**p):
    origin="worker" if method=="ledger.sync_index" else "main"
    reply=s.handle(dict(type="request",contract="1.0",request_id="w2"+method,method=method,
        context=dict(role_id="r",session_id="s",turn_id="test",origin=origin,**OPEN),payload=p))
    assert reply["ok"],reply.get("error")
    return reply["result"]


@contextmanager
def services():
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)
        with Service(path/"main.db",path/"left") as left,Service(path/"main.db",path/"right") as right:
            for s in (left,right):
                s.embedding.sync_space(OLD)
            assert left.store._db is not right.store._db
            yield left,right,LedgerStore.from_store(left.store),LedgerStore.from_store(right.store)


def boundary(point,refresh=None):
    with services() as (s,_,a,b),patch("http.client.HTTPConnection",Wire):
        add(a,1)
        order=[]
        index=a.ledger_index
        def transport(stage,timeout):
            assert not a.store._db.in_transaction and not index.in_transaction()
            assert index.send_gate.lock.locked()==(stage=="send")
            assert timeout==s.embedding.passage_timeout and timeout>s.embedding.query_timeout
            order.append(stage)
            if stage=="compute" and refresh:
                if refresh=="same":
                    s.embedding.sync_space(OLD)
                    s.embedding.refresh_at=0
                    with patch.object(s.embedding,"request",return_value={"models":[dict(name=MODEL,digest="initial")]}):
                        assert list(s.embedding.space())==OLD
                else:
                    s.embedding.sync_space(NEW)
        def hook(h,**kw):
            if h in ("H2","H3"):
                order.append(h)
            if h==point and not refresh:
                decide(b)
        index._observe=hook
        Wire.state.callback=transport
        try:
            result=rpc(s,"ledger.sync_index")
        finally:
            Wire.state.callback=None
        assert order==(["H2"] if point=="H2" else ["H2","send","H3","compute"]),order
        assert result["published"]==len(snap(a))==int(refresh=="same"),result
        if not refresh:
            assert result["skipped_before_send" if point=="H2" else "discarded_revoked"]==1
        if refresh=="same":
            assert result["provider_status"]=="HEALTHY"
        if refresh=="change":
            assert list(s.embedding.identity)==NEW and result["discarded_space_changed"]==1
        return dict(order=order,published=result["published"],provider=result["provider_status"],
                    discarded=result["discarded_revoked"]+result["discarded_space_changed"])


def blocked():
    for side in (False,True):
        with pair() as (a,b,p):
            add(a,1,MARK)
            add(a,2)
            sync(a)
            key="erase:"+sha256(b"off").hexdigest()
            def pending():
                receipt=b.store._db.execute("SELECT receipt FROM operations WHERE op_id=?",(key,)).fetchone()
                return json.loads(receipt[0]).get("in_progress",False)
            with closing(sqlite3.connect(a.ledger_index.path if side else p,isolation_level=None)) as reader:
                reader.execute("BEGIN")
                assert reader.execute("SELECT count(*) FROM "+("indexed_spans" if side else "v2_raw_spans")).fetchone()[0]==2
                decide(b,action="TOMBSTONE_DELETE")
                assert pending() and not b.store._db.execute("SELECT 1 FROM v2_raw_spans WHERE turn_id='1'").fetchone()
                reader.rollback()
            decide(b,action="TOMBSTONE_DELETE")
            assert not pending() and len(snap(a))==1
            clean(p)
    return dict(main_retry=True,side_retry=True,early_receipts=0)


def overlap(count):
    with ExitStack() as stack,patch("http.client.HTTPConnection",Wire):
        systems=[stack.enter_context(services()) for _ in range(count)]
        for s,peer,a,b in systems:
            scale.populate(a,12)
            assert rpc(s,"ledger.sync_index")["published"]==12
            add(a,13)
        start=perf_counter()
        done=Event()
        started=Barrier(count+1,timeout=12)
        lines=[{} for _ in systems]
        diagnostics=[stats() for _ in systems]
        def stamp(i,stage):
            lines[i][stage]=round((perf_counter()-start)*1000,4)
        def work(i):
            s,_,a,_=systems[i]
            def callback(stage,timeout):
                assert a.ledger_index.send_gate.lock.locked()==(stage=="send")
                stamp(i,stage)
                if stage=="compute":
                    started.wait()
                    assert done.wait(12)
                    stamp(i,"response")
            def observe(h,**kwargs):
                if h=="H6":
                    stamp(i,"publish")
            a.ledger_index._observe=observe
            Wire.state.callback=callback
            with metrics(diagnostics[i]):
                return rpc(s,"ledger.sync_index")
        with ThreadPoolExecutor(count) as pool:
            futures=[pool.submit(work,i) for i in range(count)]
            try:
                started.wait()
                for i,(_,peer,a,b) in enumerate(systems):
                    with metrics(diagnostics[i]):
                        stamp(i,"revoke")
                        decide(b,2)
                        stamp(i,"committed")
                        stamp(i,"front")
                        cue=rpc(peer,"ledger.prepare_cue",text="我去过哪个果园？",recall_mode="hybrid",
                                force_recall=True,online_query_only=True,valid_at=30000,recorded_at=30000)
                        stamp(i,"delivered")
                        assert cue["retrieval_status"]=="OK" and "2" not in cue["proof_ids"],cue
                        assert cue["vector_coverage"]["available"]==11
            finally:
                done.set()
            for i,f in enumerate(futures):
                result=f.result()
                assert list(lines[i])==["send","compute","revoke","committed","front","delivered","response","publish"]
                assert result["published"]==1 and result["retrieval_status"]=="OK" and not result.get("provider_error")
                assert len(snap(systems[i][2]))==12
                diagnostics[i].update(provider_error=result.get("provider_error"),published=result["published"],
                    discarded=sum(v for k,v in result.items() if k.startswith("discarded_")),
                    already_published=result["already_published"])
        return dict(timeline_ms=lines,metrics=diagnostics,internal_degradations=0,rpc_errors=0)


def rollback():
    with pair() as (a,b,_):
        scale.populate(a,3)
        sync(a)
        def deny_commit(op,name,*_):
            return sqlite3.SQLITE_DENY if op==sqlite3.SQLITE_TRANSACTION and name=="COMMIT" else sqlite3.SQLITE_OK
        b.store._db.set_authorizer(deny_commit)
        try:
            decide(b,"1")
        except sqlite3.DatabaseError as e:
            assert e.sqlite_errorcode==sqlite3.SQLITE_AUTH
        else:
            raise AssertionError("expected failed main commit")
        finally:
            b.store._db.set_authorizer(None)
        assert not a.governance_log("r")
        with a.ledger_index.connection() as conn:
            future=conn.execute("SELECT value FROM idx_meta WHERE key='certified_epoch:r'").fetchone()[0]
            assert conn.execute("SELECT count(*) FROM span_vectors").fetchone()[0]==2
        assert decide(a,"2",op="different").permission_version==1
        current=auth_epoch(a.store._db,"r")
        assert json.loads(current)[:7]==json.loads(future)[:7] and current!=future
        assert sync(a)["published"]==2
        assert {k[0] for k in snap(a)}=={"1","3"}
        return dict(rollback=True,reused_version=1,accepted_future=0)

def file_checks():
    with pair() as (a,b,path):
        add(a,1)
        sync(a)
        index=a.ledger_index
        diag=stats()
        with metrics(diag):
            with b.ledger_index.connection(write=False):
                pass
            assert diag["quick_check_calls"]==0
            with closing(sqlite3.connect(index.path)) as external:
                external.execute("PRAGMA user_version=8")
            with index.connection(write=False):
                pass
            assert diag["quick_check_calls"]==diag["fts_integrity_calls"]==1,diag
            index.path.write_bytes(b"bad database")
            assert sync(b)["index_rebuilt"] and len(snap(b))==1
        return diag


def run_cases():
    checks={
        1:lambda:withdrawal("DISABLE"),2:lambda:withdrawal("SILENT_SCOPE"),
        3:lambda:withdrawal("TOMBSTONE_DELETE"),4:lambda:withdrawal("entity"),
        5:sentences,6:performance,7:corrupt,8:retained,9:lambda:dead("H2"),10:lambda:dead("H5"),
        11:lambda:{p+k:dead(p,k) for p in ("H2","H5") for k in ("absent","broken")},
        # W2-12 is joined to the 28 actual frozen verdicts by verify.py.
        13:undo,14:competing,15:lambda:[boundary("H2"),boundary("H3")],
        16:lambda:boundary("H3","same"),17:lambda:boundary("H3","change"),18:blocked,
        19:lambda:dict(single=overlap(1),dual=overlap(2),integrity=file_checks()),20:rollback}
    results={}
    for i,fn in checks.items():
        diag=stats()
        with metrics(diag):
            evidence=fn()
        results[f"W2-{i:02}"]=dict(ok=True,evidence=evidence,diagnostics=diag)
    return results


if __name__=="__main__":
    print(json.dumps(run_cases(),sort_keys=True))
