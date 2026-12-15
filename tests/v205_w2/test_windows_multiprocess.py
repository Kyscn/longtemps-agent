"""Real files, spawn even on hosts where fork would be the default."""
from hashlib import sha256
import multiprocessing
import os
import sqlite3
from unittest import skipUnless
from unittest.mock import patch

from _fixtures import Fixture, OPEN
from persona_memory.ledger import LedgerStore
from persona_memory.store import index_coordination as coordination


def child(path, kind, ready, start, reached, release, output):
    if kind=="abandon":
        with coordination.gate(path,"send").hold():
            ready.set()
            if start.wait(12):
                os._exit(17)
        raise TimeoutError()
    if kind in ("reader","idle"):
        with sqlite3.connect(path,isolation_level=None) as db:
            if kind=="reader":
                db.execute("BEGIN")
            db.execute("SELECT * FROM indexed_spans").fetchall()
            ready.set()
            assert start.wait(12)
            db.rollback()
        output.put("done")
        return
    with LedgerStore(path) as ledger:
        def encode(batch):
            assert not ledger.store._db.in_transaction
            assert not ledger.ledger_index.in_transaction()
            assert not ledger.store._lock._is_owned()
            reached.set()
            assert release.wait(12)
            return [[2.,1.]] * len(batch)
        ready.set()
        assert start.wait(12)
        try:
            output.put(ledger.sync_index("r",encode,kind))
        except PermissionError as error:
            output.put(str(error))


class Processes(Fixture):
    def spawn(self, kind="fixture", path=None):
        ctx = multiprocessing.get_context("spawn")
        ready,start,reached,release = [ctx.Event() for _ in range(4)]
        out = ctx.Queue()
        proc = ctx.Process(target=child,args=(path or self.path,kind,ready,start,reached,release,out))
        proc.start()
        def cleanup():
            start.set()
            release.set()
            proc.join(10)
            if proc.is_alive():
                proc.terminate()
                proc.join()
            out.close()
        self.addCleanup(cleanup)
        self.assertTrue(ready.wait(10))
        return proc,start,reached,release,out

    def collect(self, job):
        proc,_,_,release,out = job
        release.set()
        value = out.get(timeout=10)
        proc.join(10)
        self.assertEqual(proc.exitcode,0)
        return value

    def test_read_write_withdraw_before_release(self):
        self.fact()
        job = self.spawn()
        job[1].set()
        self.assertTrue(job[2].wait(8))
        self.assertTrue(self.peer.governed_recent_context("r","s",self.now,**OPEN))
        self.put("c","蓝盒在窗边。")
        self.withdraw()
        self.assertEqual(self.collect(job)["discarded_revoked"],1)
        self.empty_index()
        self.assertEqual(self.sync()["published"],1)
        self.assertEqual(self.calls,["蓝盒在窗边。"])

    def test_delete_during_encode(self):
        catalog,delete = self.delete_request(self.service())
        self.fact()
        job = self.spawn()
        job[1].set()
        self.assertTrue(job[2].wait(8))
        catalog.call(delete)
        self.assertEqual(self.collect(job),"inactive role")
        self.empty_index()

    def race(self):
        jobs = [self.spawn(),self.spawn()]
        for job in jobs:
            job[1].set()
        for job in jobs:
            self.assertTrue(job[2].wait(8))
        for job in jobs:
            job[3].set()
        results = [self.collect(job) for job in jobs]
        self.assertEqual(sum(r["published"] for r in results),1)
        self.assertEqual(sum(r["already_published"] for r in results),1)
        return results

    def test_create_delta_and_duplicate_publication(self):
        self.fact()
        self.assertEqual(sum(r["index_rebuilt"] for r in self.race()),1)
        self.put("c","我的蓝盒在窗边。")
        self.assertFalse(any(r["index_rebuilt"] for r in self.race()))
        self.assertEqual(self.sync()["vector_coverage"]["available"],2)

    def test_concurrent_exclusive_corruption_repair(self):
        self.fact()
        self.index.path.write_bytes(b"not a database")
        self.assertEqual(sum(r["index_rebuilt"] for r in self.race()),1)
        self.assertEqual(self.sync()["published"],0)

    def test_switch_active_space(self):
        self.fact()
        job = self.spawn("old")
        job[1].set()
        self.assertTrue(job[2].wait(8))
        self.assertEqual(self.sync()["published"],1)
        result = self.collect(job)
        self.assertEqual((result["published"],result["discarded_space_changed"]),(0,1))
        with self.index.connection() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT model_space FROM span_vectors")],["fixture"])

    def test_active_reader_denies_receipt_then_retry_idle_connection(self):
        s = self.service()
        catalog,delete = self.delete_request(s)
        self.fact()
        self.sync()
        idle = self.spawn("idle",self.index.path)
        reader = self.spawn("reader",self.index.path)
        with self.assertRaises(sqlite3.OperationalError):
            catalog.call(delete)
        self.assertEqual(s.store._db.execute("SELECT state FROM pm_characters WHERE id='r'").fetchone()[0],"deleting")
        self.assertIsNone(s.store._db.execute("SELECT 1 FROM pm_role_deleted").fetchone())
        reader[1].set()
        self.collect(reader)
        self.assertEqual(catalog.call(delete),catalog.call(delete))
        idle[1].set()
        self.collect(idle)
        self.empty_index()

    @skipUnless(os.name=="nt","Windows kernel")
    def test_abandoned_kernel_mutex_and_casefold(self):
        gate = coordination.gate(str(self.path).upper(),"send")
        self.assertIs(gate,self.index.send_gate)
        proc,start,_,_,_ = self.spawn("abandon")
        name = "Local\\Longtemps-" + sha256(gate.key.encode()).hexdigest()
        kernel = coordination.kernel
        handle = kernel.CreateMutexW(None,False,name)
        self.assertTrue(handle)
        try:
            start.set()
            proc.join(8)
            self.assertEqual(proc.exitcode,17)
            observed = []
            real = kernel.WaitForSingleObject
            def wait(*args):
                observed.append(real(*args))
                return observed[-1]
            with patch.object(kernel,"WaitForSingleObject",wait), gate.hold():
                self.assertEqual(observed,[0x80])
            with gate.hold():
                self.assertTrue(gate.lock.locked())
        finally:
            kernel.CloseHandle(handle)
