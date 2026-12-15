"""One foreground operation per fresh two-connection trial."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import perf_counter_ns

from persona_memory.app.service import Service
from embedders import Encoder
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager


def race(a, path, c):
    from adapter import permission
    auth=permission(a.ingest_span,dict(audience_context="private",local_judgment="ok"))
    opts, now = c["options"], c["now"]
    op = opts["probe"]
    slow = opts["slow"]
    hold = 1.6 if slow else 0
    enc = Encoder("slow_blocking")
    enc.model_space = "bench-det_fake-v1"
    attempted, done = Event(), Event()
    stamps = {}
    sql = []

    def record(tag):
        stamps[tag] = perf_counter_ns()

    def observe(stmt):
        if stmt.startswith("BEGIN") and not attempted.is_set():
            record("B_begin")
            attempted.set()
        if stmt.startswith(("BEGIN","COMMIT","ROLLBACK")):
            sql.append(stmt)
            if stmt == "COMMIT":
                record("B_commit")

    with Service(path,path.parent/"roles") as service, LedgerStore(path) as b, ThreadPoolExecutor(2) as pool:
        a=LedgerStore.from_store(service.store)
        service.store.embedder=enc
        service.store.model_space=enc.model_space
        assert a.store._db is not b.store._db
        b.store._db.set_trace_callback(observe)

        def observe_sync(stmt):
            if stmt == "COMMIT" and enc.entered.is_set():
                record("A_commit")

        a.store._db.set_trace_callback(observe_sync)

        def check_phase(point,**data):
            if point=="H3":
                stamps["side_free"]=not a.ledger_index.in_transaction()
                assert not data["side_in_transaction"] and stamps["side_free"]

        a.ledger_index._observe=check_phase
        def background():
            ctx=dict(role_id="r",turn_id="bg",session_id=c["session"],origin="worker",**auth)
            reply=service.handle(dict(type="request",contract="1.0",request_id="probe",context=ctx,
                                      method="ledger.sync_index",payload={}))
            assert reply["ok"],reply
            result=reply["result"]
            record("A_return")
            return result

        def foreground():
            record("B_start")
            status = {}
            if op == "read":
                cue = StageManager(b).prepare_recall("r", c["query"], now, now, session_id=c["session"],audience_context="private",
                                                    embedder=Encoder(),online_query_only=True,trace=status)
                status["proof_ids"] = list(cue.proof_ids)
            elif op == "write":
                b.ingest_span("r",RawSpanInput("w","b","窗台刚擦净。",now-1,"w"),**auth)
            else:
                b.record_decision("r",op,c["rows"][0]["id"],now-1,op_id="withdraw")
            record("B_return")
            done.set()
            return status

        f = pool.submit(background)
        if not enc.entered.wait(8):
            raise RuntimeError("encoder never entered")
        record("encoding")
        reserved = a.store._db.in_transaction
        try:
            assert not reserved and stamps.pop("side_free")
            for lock in (service.lock,a.store._lock,a.ledger_index.side_gate.lock,a.ledger_index.send_gate.lock):
                assert lock.acquire(False)
                lock.release()
            a.ingest_span("probe",RawSpanInput("p","s","独立写入。",now-1,"p"),**auth)
            with a._transaction() as db:
                assert db.execute("SELECT 1 FROM v2_raw_spans WHERE role='probe'").fetchone()
            stamps.pop("A_commit",None)
            g = pool.submit(foreground)
            if not attempted.wait(5):
                raise RuntimeError("B did not begin")
            finished = done.wait(hold)
            assert not slow or finished
        finally:
            record("release")
            enc.release.set()
        sync, visible = f.result(),g.result()
        a.store._db.set_trace_callback(None)
        assert "A_commit" in stamps and "B_commit" in stamps
        assert sync["retrieval_status"] == "OK" and "COMMIT" in sql
        elapsed = (stamps["B_return"]-stamps["B_start"])/1e6
        measurements = dict(wait_ms=elapsed, side_in_transaction=False, service_lock=False,
                            same_store_rw=True, finished_before_release=finished, order=sorted(stamps,key=stamps.get),
                            ms={k:(v-stamps["encoding"])/1e6 for k,v in stamps.items()})
        outcome = dict(operation=op, hold_ms=round(hold*1000), transaction_at_encoding=reserved,
                       blocked=bool(slow and not finished and elapsed>=1400),
                       within_250ms=elapsed<250, within_350ms=elapsed<350, sql=sql, sync=sync,
                       read_status=visible.get("retrieval_status"), read_proof=visible.get("proof_ids"))
        return outcome, measurements
