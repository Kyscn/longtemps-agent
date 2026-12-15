from contextlib import closing
import sqlite3
from unittest.mock import patch
from _fixtures import Fixture


class Erasure(Fixture):
    def test_main_pinned_snapshot_retry_and_wal_bytes(self):
        s = self.service()
        catalog,delete = self.delete_request(s)
        marker = "EraseW2A1b95F"
        self.put("b",marker)
        self.sync()
        with closing(sqlite3.connect(self.path,isolation_level=None)) as reader:
            reader.execute("BEGIN")
            self.assertEqual(reader.execute("SELECT full_text FROM v2_raw_spans").fetchone()[0],marker)
            with self.assertRaises(sqlite3.OperationalError):
                catalog.call(delete)
            self.assertEqual(s.store._db.execute("SELECT state FROM pm_characters WHERE id='r'").fetchone()[0],"deleting")
            self.assertFalse(s.store._db.execute("SELECT 1 FROM pm_role_deleted").fetchone())
            reader.rollback()
        with self.index.connection() as idle:
            done = self.pool.submit(catalog.call,delete).result(5)
            self.assertFalse(idle.in_transaction)
        self.assertEqual(done,catalog.call(delete))
        self.empty_index()
        for path in [self.path,self.index.path]:
            for item in (path,path.with_name(path.name+"-wal")):
                raw = item.read_bytes() if item.exists() else b""
                self.assertNotIn(marker.encode(),raw)
                print(item.name,len(raw),"marker_bytes",raw.count(marker.encode()))

    def test_deleting_at_h5_no_late_side_open(self):
        s = self.service()
        catalog,delete = self.delete_request(s)
        self.fact()
        pause,late = self.stop_at("H5",self.sync)
        with patch.object(s.store.ledger_index,"invalidate",side_effect=OSError("blocked")):
            with self.assertRaises(OSError):
                catalog.call(delete)
        with patch.object(self.index,"_open",side_effect=AssertionError):
            pause.release.set()
            with self.assertRaisesRegex(PermissionError,"inactive role"):
                late.result()
        catalog.call(delete)
        self.empty_index()
