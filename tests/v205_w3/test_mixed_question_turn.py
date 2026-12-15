from w3_fixture import Fixture, OPEN
from persona_memory.ledger.disclosure import ReadFrame


class Mixed(Fixture):
    def test_scoped_view_only(self):
        self.put("m","档案牌锁进保险箱。猜猜口令是什么？")
        self.db.sync_index("r",None)
        with self.db._transaction() as db:
            f = ReadFrame(db,"r",200,200,session_id="s",**OPEN)
            self.assertFalse(f.authorized_spans() or f.recent_context())
        result = self.ask("档案牌收在哪里？")
        self.assertIn("保险箱",result.text)
        self.assertNotIn("口令",result.text)
        with self.db.ledger_index.connection() as conn:
            self.assertFalse(conn.execute("select 1 from indexed_spans").fetchone())
        self.hide("m")
        self.assertFalse(self.ask("档案牌收在哪里？").proof_ids)
