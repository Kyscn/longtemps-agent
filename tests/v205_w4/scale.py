"""Real two-connection read/write trials on disposable, synchronized stores."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]),str(HERE.parent/"v205_bench")]
from embedders import Encoder
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.inventory import InventoryJob
from persona_memory.ledger.writer import request_hash

OPEN = dict(audience_context="private",local_judgment="ok")
QUERY = "我去了几次星渡湾？"


def populate(db,n):
    # Batch synthetic raw rows so setup does not replay all earlier privacy transitions n times.
    def row(i):
        text = "我去了星渡湾。" if i==n else f"我去了第{i}号果园。"
        span = RawSpanInput(str(i),"s",text,i,str(i))
        return ("r",str(i),"s","user","personal",i,text,sha256(text.encode()).hexdigest(),
                "allowed",str(i),request_hash(span,(),(),True,**OPEN))
    with db._transaction(True) as conn:
        conn.executemany("""INSERT INTO v2_raw_spans(role,turn_id,session_id,speaker,source_domain,
            created_at,full_text,content_hash,auth_status,op_id,request_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (row(i) for i in range(1,n+1)))


def ask(db,enc):
    trace = {}
    cue = StageManager(db).prepare_recall("r",QUERY,2000000000,2000000000,session_id="s",**OPEN,
                                         trace=trace,embedder=enc,online_query_only=True)
    assert trace["passage_embed_calls"]==0 and trace.get("query_texts",0)<=1
    return cue,trace


def timed(db,enc,n):
    transactions = []
    def measure(sql):
        if sql.startswith("BEGIN"):
            transactions.append([perf_counter()])
        if sql.startswith(("COMMIT","ROLLBACK")):
            transactions[-1].append(perf_counter())
    db.store._db.set_trace_callback(measure)
    start = perf_counter()
    cue,t = ask(db,enc)
    elapsed = (perf_counter()-start)*1000
    db.store._db.set_trace_callback(None)
    inv = t["inventory"]
    assert inv["pool"]==n and not inv["scan_truncated"] and inv["inventory_state"]=="ExactCount"
    assert cue.proof_ids==(str(n),) and t["index_freshness"]=="FRESH"
    phases = t["inventory_ms"]
    lengths = [(b-a)*1000 for a,b in transactions]
    return dict(total=elapsed,snapshot=elapsed-sum(phases.values()),transaction=max(lengths),
                transaction_sum=sum(lengths),**phases)


def race(db,peer,enc,n,withdraw,slow):
    entered,release = Event(),Event()
    original = InventoryJob.scan
    def pause(job,gate):
        if not entered.is_set():
            assert not db.store._db.in_transaction and not db.ledger_index.in_transaction()
            for lock in (db.store._lock,db.ledger_index.side_gate.lock,db.ledger_index.send_gate.lock):
                assert lock.acquire(False)
                lock.release()
            entered.set()
            if slow:
                assert release.wait(10)
        return original(job,gate)
    with peer.ledger_index.connection(write=False):
        pass  # Already-open foreground connection, including sidecar integrity verification.
    with patch.object(InventoryJob,"scan",pause),ThreadPoolExecutor(1) as pool:
        task = pool.submit(ask,db,enc)
        assert entered.wait(15)
        before = perf_counter()
        try:
            if withdraw:
                peer.record_decision("r","DISABLE",str(n),n+10,op_id="disable")
            else:
                peer.ingest_span("r",RawSpanInput(f"new{slow}","s","我的笔记放在桌上。",n+1+slow,f"new{slow}"),**OPEN)
            ms = (perf_counter()-before)*1000
        finally:
            release.set()
        cue,trace = task.result()
        if withdraw and slow:
            assert not cue.proof_ids and str(n) not in trace["inventory"]["authorized_scan"]
        return dict(ms=ms,withdraw=withdraw,slow=slow,delivered=list(cue.proof_ids),limit=350 if slow else 250)


def run(n,repeats=7,concurrency=True):
    with TemporaryDirectory(dir=Path.cwd()) as tmp:
        path = Path(tmp)/"scale.sqlite"
        with LedgerStore(path) as db, LedgerStore(path) as peer:
            enc = Encoder()
            populate(db,n)
            db.sync_index("r",enc,batch_size=n)
            samples = [timed(db,enc,n) for _ in range(repeats)]
            summary = {}
            for k in samples[0]:
                times = sorted(x[k] for x in samples)
                summary[k] = [round(median(times),3),round(times[ceil(.95*len(times))-1],3)]
            print(n,summary,flush=True)
            races = []
            if concurrency:
                for slow in (False,True):
                    races.append(race(db,peer,enc,n,False,slow))
                    db.sync_index("r",enc,batch_size=n)
                races.append(race(db,peer,enc,n,True,True))
                print(n,races,flush=True)
            return dict(n=n,dims=384,samples=samples,ms=summary,races=races)


if __name__=="__main__":
    result = [run(n) for n in (128,192,194,512,2048,10000)]
    out = HERE/"reports"
    out.mkdir(exist_ok=True)
    (out/"v205_w4_scale_report.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
