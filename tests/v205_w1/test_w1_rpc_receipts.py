from _fixtures import Fixture


class Receipts(Fixture):
    def test_permission_change_conflicts_in_both_directions(self):
        service=self.service()
        for i, change in enumerate((dict(audience_context=None),dict(local_judgment="offline"),
                                    dict(paragraph_boundary=True))):
            for j, (a,b) in enumerate((({},change),(change,{}))):
                key=f"turn{i}-{j}"
                def send(auth):
                    return self.rpc(service,"ledger.ingest_turn",dict(op_id=key,text="已有记录。"),
                                    session_id=key,turn_id=key,**auth)
                self.assertTrue(send(a)["ok"])
                self.assertTrue(send(a)["ok"])
                self.assertEqual(send(b)["error"]["code"],"conflict")

    def test_tighten_evicts_current_turn_and_never_upgrades(self):
        s=self.service()
        p=dict(user_event_ref="s/m",user_text="早安。",recent_public=[])
        self.assertTrue(self.rpc(s,"turn.prepare",p)["ok"])
        state=s.events["r","s","t"]
        self.assertIn("prepared",state)
        s.recall_jobs["fixture"]=("s",None,None,{"role_id":"r"})
        self.assertTrue(self.rpc(s,"ledger.privacy",dict(text=""),audience_context=None)["result"]["locked"])
        self.assertFalse(s.events)
        self.assertFalse(s.recall_jobs)
        self.assertFalse(state)
        for method, body in (("turn.prepare",p),("memory.query",dict(user_event_ref="s/m",query={})),
            ("turn.append",dict(p,op_id="append",assistant_event_ref="s/a",assistant_text="收到。",
                                completed_at="2026-12-01T10:00:00Z"))):
            self.assertEqual(self.rpc(s,method,body)["error"]["code"],"denied")
        self.assertFalse(s.store._db.execute("SELECT 1 FROM versions WHERE collection='turns'").fetchone())
