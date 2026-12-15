"""Faults at the authority read, response and transaction boundaries."""
import json
import os
import sqlite3
import threading
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from persona_memory.app import runtime_authority as auth
from persona_memory.app.service import Service


METHODS = ("emotion.refresh", "role.manage", "ledger.privacy")
DELAYS = [.002, .004, .008]


def lock(code=32):
    error = PermissionError("sharing violation")
    if code is not None:
        error.winerror = code
    return error


class Authority(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.path = root / "runtime.json"
        self.db = root / "memory.db"
        self.ticket = dict(runtime_id="boot", global_generation=0, role_generation=0,
                           session_generation=0, turn_generation=0)
        private = dict(audience_context="private", local_judgment="ok")
        self.ctx = dict(role_id="r", session_id="s", turn_id="t", runtime=self.ticket, **private)
        self.doc = dict(runtime_id="boot", global_generation=0, enabled=True, privacyMode=False,
                        recall_backend="ledger", roles={auth._key("r"): dict(role_generation=0,
                            localOnlyMode=True, autoConsolidate=True)},
                        sessions={auth._key("r", "s"): dict(session_generation=0, **private)},
                        turns={auth._key("r", "s", "t"): dict(turn_generation=0, **private)})
        self.publish()
        self.enterContext(patch.dict(os.environ, LONGTEMPS_AUTH_FILE=str(self.path),
                                     LONGTEMPS_RUNTIME="boot", PERSONA_MEMORY_RETRIEVAL_ARM="lexical"))
        self.service = self.enterContext(Service(self.db, root / "roles"))

    def publish(self, **changes):
        self.path.write_text(json.dumps({**self.doc, **changes}), "utf8")

    def corrupt(self):
        self.path.write_text("{", "utf8")

    def rpc(self, method):
        origin = "main" if method in ("ledger.privacy", "ledger.ingest_turn") else "worker"
        payload = {"role.manage": dict(action="list"), "ledger.privacy": dict(text="你好"),
                   "ledger.ingest_turn": dict(text="午后我在湖边画了幅画。", op_id="write")}.get(method, {})
        return self.service.handle(dict(type="request", contract="1.0", request_id="probe",
                                        method=method, context=dict(self.ctx, origin=origin), payload=payload))

    def denied(self, response):
        self.assertFalse(response["ok"], response)
        self.assertEqual(response["error"]["code"], "denied")
        self.assertNotIn("result", response)

    @contextmanager
    def inject(self, errors=(), *, change=None, oversleep=False, late=False, platform="nt"):
        original, owner = Path.read_text, threading.get_ident()
        state = SimpleNamespace(reads=0, waits=[], now=0., errors=list(errors))
        def read(path, *args, **kwargs):
            if path == self.path and threading.get_ident() == owner:
                state.reads += 1
                if late and state.reads == 2:
                    state.now = .021
                if state.errors:
                    raise state.errors.pop(0)
            return original(path, *args, **kwargs)

        def sleep(delay):
            state.waits.append(delay)
            state.now += .021 if oversleep else delay
            if change:
                change()

        # Keep pathlib, the eviction thread and the database clock independent.
        clock = SimpleNamespace(sleep=auth.time.sleep, monotonic=auth.time.monotonic)
        with patch.object(auth, "os", SimpleNamespace(name=platform, getenv=os.getenv)), \
                patch.object(auth, "time", clock), patch.object(Path, "read_text", read), \
                patch.object(clock, "sleep", sleep), patch.object(clock, "monotonic", lambda: state.now):
            yield state

    def verify(self, errors=(), waits=(), reads=1, *, reject=False, methods=METHODS, **options):
        for method in methods:
            with self.subTest(method=method), self.inject(errors, **options) as state:
                lease = auth.Lease(self.path, "boot", self.ctx, method)
                if reject:
                    with self.assertRaises(auth.RuntimeDenied):
                        lease.validate()
                else:
                    lease.validate()
                self.assertEqual((state.reads, state.waits), (reads, list(waits)))

    def test_A01_A05(self):
        for code in (None, 5, 32, 33):
            self.verify([lock(code)], [.002], 2)
        self.verify([lock()] * 3, DELAYS, 4)
        self.verify()
        for method in METHODS:
            with self.inject([lock()]) as state:
                result = self.rpc(method)
                self.assertTrue(result["ok"], result)
                self.assertEqual(state.waits, [.002])
                self.assertGreaterEqual(state.reads, 3)  # bind entry, retry, bind exit

    def test_B01_B03(self):
        for change in (self.path.unlink, self.corrupt, lambda: self.publish(runtime_id="stale"),
                       lambda: self.publish(recall_backend="invalid")):
            change()
            self.verify(reject=True)
            for method in METHODS:
                with self.inject() as state:
                    self.denied(self.rpc(method))
                    self.assertEqual((state.reads, state.waits), (1, []))

    def test_B04(self):
        for scope, row in (("global", self.doc), ("role", self.doc["roles"][auth._key("r")]),
                           ("session", self.doc["sessions"][auth._key("r", "s")]),
                           ("turn", self.doc["turns"][auth._key("r", "s", "t")])):
            field = scope + "_generation"
            row[field] += 1
            self.publish()
            self.verify(reject=True)
            self.denied(self.rpc("role.manage"))
            self.ticket[field] += 1
            self.verify()
        self.publish(privacyMode=True)
        self.verify(reject=True, methods=("emotion.refresh", "ledger.privacy"))
        self.verify(methods=("role.manage",))
        result = self.rpc("role.manage")
        self.assertTrue(result["ok"], result)

    def test_B05_B07(self):
        for change in (lambda: self.publish(global_generation=1), self.path.unlink, self.corrupt):
            for method in METHODS:
                self.publish()
                self.verify([lock()], [.002], 2, reject=True, change=change, methods=(method,))
                self.publish()
                with self.inject([lock()], change=change) as state:
                    self.denied(self.rpc(method))
                    self.assertEqual((state.reads, state.waits), (2, [.002]))

    def test_C01_C04(self):
        self.verify([lock()] * 4, DELAYS, 4, reject=True)
        self.verify([lock()], [.002], reject=True, oversleep=True)
        self.verify([lock()] * 2, [.002], 2, reject=True, late=True)
        for error in (OSError(5, "EIO"), lock(13), lock(1117), auth.RuntimeDenied("revoked")):
            self.verify([error], reject=True)
        self.verify([lock()], reject=True, platform="posix")
        for method in METHODS:
            with self.inject([lock()] * 4) as state:
                self.denied(self.rpc(method))
                self.assertEqual((state.reads, state.waits), (4, DELAYS))

    def test_D01(self):
        run = self.service._run_request
        completed = []
        def revoke(*args):
            completed.append(run(*args))
            self.publish(global_generation=1)
            return completed[-1]

        with patch.object(self.service, "_run_request", revoke):
            self.denied(self.rpc("emotion.refresh"))
        self.assertEqual(completed, [dict(next_change_at=None)])

    def test_D02(self):
        protect = auth.protect_write
        def counts(db):
            return tuple(db.execute(f"SELECT count(*) FROM {table} WHERE op_id='write'").fetchone()[0]
                         for table in ("v2_raw_spans", "operations"))

        for persistent in (False, True):
            self.publish()
            staged = []
            def before_commit(db):
                staged.append(counts(db))
                if persistent:
                    state.errors.extend([lock()] * 4)
                else:
                    self.publish(global_generation=1)
                return protect(db)

            with self.inject() as state, patch.object(auth, "protect_write", before_commit):
                self.denied(self.rpc("ledger.ingest_turn"))
                self.assertEqual(state.waits, DELAYS if persistent else [])
            self.assertEqual(staged, [(1, 1)])
            self.assertFalse(self.service.store._db.in_transaction)
            self.assertEqual(counts(self.service.store._db), (0, 0))
            with closing(sqlite3.connect(self.db)) as reader:
                self.assertEqual(counts(reader), (0, 0))

    def test_D03(self):
        with self.inject([lock()] * 4) as state:
            response = self.rpc("ledger.sync_index")
            self.assertEqual((state.reads, state.waits), (4, DELAYS))
        self.assertTrue(response["ok"], response)
        result = response["result"]
        self.assertEqual(result["retrieval_status"], "POLICY_BLOCKED")
        self.assertEqual(result["query_embed_calls"] + result["passage_embed_calls"], 0)
        self.assertFalse(result["index_rebuilt"])
