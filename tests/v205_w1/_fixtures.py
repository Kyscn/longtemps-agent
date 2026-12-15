from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.app.service import Service

OPEN = dict(audience_context="private", local_judgment="ok")
TABLES = ("indexed_spans", "span_vectors", "span_fts", "span_entities", "span_slots", "span_sessions")


class Fixture(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "main.sqlite"
        self.now = 2000000000
        self.calls = []
        self.reopen()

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
            force_recall=True, trace=trace, embedder=self.encode, **{**OPEN, "session_id":"s", **kw})
        return result, trace

    def service(self):
        s = Service(self.path, self.path.parent / "roles")
        self.addCleanup(s.close)
        return s

    def rpc(self, service, method, payload, **context):
        c = {**OPEN, "role_id":"r", "session_id":"s", "turn_id":"t", "origin":"main", **context}
        return service.handle(dict(type="request", contract="1.0", request_id="probe",
                                   method=method, context=c, payload=payload))
