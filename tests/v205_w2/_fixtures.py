from concurrent.futures import ThreadPoolExecutor
from threading import Event
from persona_memory.ledger import ClaimInput
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.app.service import Service

OPEN = dict(audience_context="private", local_judgment="ok")
TABLES = ("indexed_spans", "span_vectors", "span_fts", "span_entities", "span_slots", "span_sessions")


class Pause:
    def __init__(self, point=None):
        self.point = point
        self.reached = Event()
        self.release = Event()

    def __call__(self, point=None, **data):
        if point == self.point:
            self.data = data
            self.reached.set()
            if not self.release.wait(12):
                raise TimeoutError("missed release")


class Fixture(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "main.sqlite"
        self.now = 2000000000
        self.calls = []
        self.reopen()
        self.peer = LedgerStore(self.path)
        self.addCleanup(self.peer.close)
        self.index = self.ledger.ledger_index
        self.pool = ThreadPoolExecutor(4)
        self.addCleanup(self.pool.shutdown)

    def stop_at(self, point, fn=None, index=None):
        pause = Pause(point)
        self.addCleanup(pause.release.set)
        if point:
            (index or self.index)._observe = pause
        if fn:
            future = self.pool.submit(fn)
            self.reached(pause, future)
            return pause, future
        return pause

    def reached(self, pause, future):
        if not pause.reached.wait(5):
            self.fail(f"missed {pause.point}: {future.result(timeout=1)}")

    def unlocked(self, store, service=None):
        self.assertFalse(store._db.in_transaction)
        locks = [store._lock,store.ledger_index.send_gate.lock,store.ledger_index.side_gate.lock]
        if service:
            locks.append(service.lock)
        for lock in locks:
            self.assertTrue(lock.acquire(False))
            lock.release()

    def fact(self):
        text = "我留存了铬丝。"
        event = ClaimInput(quote=text,value_text="铬丝",value_key="铬丝",entity_key="铬丝",
            modality="state",predicate_class="unclassified",value_type="item",claim_kind="user_assertion",
            polarity="affirm",epistemic="asserted",stance="literal")
        self.put("b",text,events=(event,))

    def withdraw(self, action="DISABLE", key="b"):
        return self.peer.record_decision("r",action,key,self.now+1,op_id="op-"+key+action)

    def delete_request(self, service):
        from persona_memory.app.role_catalog import RoleCatalog
        catalog = RoleCatalog(service,"r")
        warning = catalog.call(dict(action="warn",id="r",revision=catalog.call(dict(action="list"))["revision"]))
        return catalog,dict(action="delete",id="r",name=warning["name"],token=warning["token"])

    def reopen(self):
        if hasattr(self, "ledger"):
            self.ledger.close()
        self.ledger = LedgerStore(self.path)
        self.addCleanup(self.ledger.close)

    def put(self, key, text, session="s", speaker="user", events=(), **kw):
        self.now += 10
        span = RawSpanInput(key, session, text, self.now, key, speaker)
        self.ledger.ingest_span("r", span, events, **{**OPEN, **kw})
        return span

    def encode(self, batch):
        self.calls.extend(batch)
        return [[1., 0.]] * len(batch)

    def sync(self):
        return self.ledger.sync_index("r", self.encode, model_space="fixture", batch_size=1)

    def empty_index(self):
        with self.ledger.ledger_index.connection() as conn:
            for table in TABLES:
                self.assertEqual(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)

    def recall(self, query="还记得我的东西在哪吗？", **kw):
        trace = {}
        result = StageManager(self.ledger).prepare_recall("r", query, self.now, self.now,
            force_recall=True, trace=trace, **{**OPEN,"embedder":self.encode,"model_space":"fixture", "session_id":"s", **kw})
        return result, trace

    def service(self):
        s = Service(self.path, self.path.parent / "roles")
        self.addCleanup(s.close)
        return s

    def rpc(self, service, method, payload, **context):
        c = {**OPEN, "role_id":"r", "session_id":"s", "turn_id":"t", "origin":"main", **context}
        return service.handle(dict(type="request", contract="1.0", request_id="probe",
                                   method=method, context=c, payload=payload))
