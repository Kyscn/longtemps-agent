from contextlib import closing
import sqlite3
from unittest.mock import patch
from _fixtures import Fixture
from persona_memory.store import index_coordination as coordination


class Recovery(Fixture):
    def test_busy_retries_after_unlock_without_repair(self):
        self.fact()
        self.sync()
        pause = self.stop_at(None)
        with closing(sqlite3.connect(self.index.path,isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")
            with patch.object(coordination,"wait_retry",lambda _:pause()):
                future = self.pool.submit(self.sync)
                self.reached(pause,future)
                self.unlocked(self.ledger.store)
                other.rollback()
                pause.release.set()
                self.assertFalse(future.result()["index_rebuilt"])
        self.assertEqual(len(self.calls),1)
        snapshot = sqlite3.OperationalError()
        snapshot.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT
        self.assertTrue(coordination.busy(snapshot))
        self.assertFalse(self.index._damaged(snapshot))

    def test_rollback_after_side_clear_no_h7_then_reconstruct(self):
        self.fact()
        self.sync()
        seen = []
        self.peer.ledger_index._observe = lambda point,**kw:seen.append(point)
        with patch("persona_memory.ledger.store._decision",side_effect=RuntimeError("rollback")):
            with self.assertRaises(RuntimeError):
                self.withdraw()
        self.assertNotIn("H7",seen)
        self.empty_index()
        self.assertFalse(self.peer.governance_log("r"))
        self.assertEqual(self.sync()["published"],1)

    def test_invalidate_never_repairs_corruption(self):
        self.fact()
        self.index.path.write_bytes(b"broken sqlite file")
        with self.assertRaises(sqlite3.DatabaseError):
            self.index.invalidate("r")
        self.assertEqual(self.index.path.read_bytes(),b"broken sqlite file")
        self.assertTrue(self.sync()["index_rebuilt"])
        with self.index.connection() as db:
            self.assertIsNone(db.isolation_level)
            for name,expected in (("busy_timeout",50),("journal_mode","wal"),("secure_delete",1)):
                self.assertEqual(db.execute("PRAGMA "+name).fetchone()[0],expected)
