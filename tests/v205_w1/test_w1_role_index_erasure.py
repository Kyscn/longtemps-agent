from unittest.mock import patch
from _fixtures import Fixture, OPEN, TABLES
from persona_memory.ledger import LedgerStore, RawSpanInput
from persona_memory.app.role_catalog import RoleCatalog


class Erasure(Fixture):
    def test_restart_retry_with_byte_probes(self):
        self.ledger.close()
        s=self.service()
        catalog=RoleCatalog(s,"r")
        created=catalog.call(dict(action="create",revision=catalog.call(dict(action="list"))["revision"],name="临时角色"))
        other=created["active"]
        marker="W1Gone4C91DB7A2538"
        keep="W1Kept76EA83B4"
        ledger=LedgerStore.from_store(s.store)
        for role,text in ((other,marker),("r",keep)):
            ledger.ingest_span(role,RawSpanInput("t","s",text,self.now,"write"),**OPEN)
            ledger.sync_index(role,self.encode,model_space="fixture")
        idx=ledger.ledger_index
        side=idx.path
        self.assertIn(marker.encode(),side.read_bytes())
        warning=catalog.call(dict(action="warn",id=other,revision=created["revision"]))
        deletion=dict(action="delete",id=other,name=warning["name"],token=warning["token"])
        with patch.object(idx,"invalidate",side_effect=OSError("synthetic I/O failure")):
            with self.assertRaises(OSError):
                catalog.call(deletion)
        db=s.store._db
        self.assertEqual(db.execute("SELECT state FROM pm_characters WHERE id=?",(other,)).fetchone()[0],"deleting")
        self.assertFalse(db.execute("SELECT 1 FROM pm_role_deleted").fetchone())
        with self.assertRaises(PermissionError):
            ledger.sync_index(other,self.encode)
        s.close()
        self.assertIn(marker.encode(),self.path.read_bytes())
        s=self.service()
        catalog=RoleCatalog(s,"r")
        with s.store.ledger_index.connection() as conn:
            conn.execute("PRAGMA wal_autocheckpoint=0")
            conn.execute("UPDATE indexed_spans SET text=text||'x' WHERE role=?",(other,))
            conn.commit()
            self.assertIn(marker.encode(),side.with_name(side.name+"-wal").read_bytes())
            done=catalog.call(deletion)
            self.assertEqual(done,catalog.call(deletion))
            for table in TABLES:
                self.assertFalse(conn.execute(f"SELECT 1 FROM {table} WHERE role=?",(other,)).fetchone())
            self.assertFalse(conn.execute("SELECT 1 FROM idx_meta WHERE key IN (?,?)",
                ("role_epoch:"+other,"model_space:"+other)).fetchone())
            self.assertTrue(conn.execute("SELECT 1 FROM span_vectors WHERE role='r'").fetchone())
            for path in (side,self.path):
                for filename in (path,path.with_name(path.name+"-wal")):
                    data=filename.read_bytes() if filename.exists() else b""
                    self.assertNotIn(marker.encode(),data,filename.name)
                    print(filename.name,len(data),"deleted_marker_bytes",data.count(marker.encode()))
                self.assertIn(keep.encode(),path.read_bytes())
        self.assertTrue(s.store._db.execute("SELECT 1 FROM pm_role_deleted WHERE token=?",(warning["token"],)).fetchone())

    def test_missing_side_file_stays_missing(self):
        idx=self.ledger.ledger_index
        idx.invalidate("r")
        self.assertFalse(idx.path.exists())
