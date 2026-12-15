from _fixtures import Fixture


class Boundary(Fixture):
    def test_accept_after_read_and_before_unlock(self):
        self.fact()
        order = []
        class Protocol:
            def accept(encoder, batch):
                self.assertIsInstance(batch,tuple)
                self.assertFalse(self.ledger.store._db.in_transaction)
                self.assertFalse(self.index.side_gate.lock.locked())
                self.assertTrue(self.index.send_gate.lock.locked())
                with self.assertRaises(RuntimeError), self.index.send_gate.hold():
                    self.fail()
                order.append("accepted")
                return encoder

            def compute(encoder):
                self.assertFalse(self.index.send_gate.lock.locked())
                order.append("computed")
                return [[1.,2.]]
        pause,pending = self.stop_at("H3",lambda:self.ledger.sync_index("r",Protocol(),"fixture"))
        self.assertEqual(order,["accepted"])
        self.withdraw()
        pause.release.set()
        self.assertEqual(pending.result()["discarded_revoked"],1)
        self.assertEqual(order,["accepted","computed"])

    def test_continuous_authority_before_and_after_send(self):
        self.fact()
        for i,point in enumerate(("H2","H5")):
            pause,pending = self.stop_at(point,self.sync)
            self.peer.record_decision("r","DISABLE","b",self.now+1+i*2,op_id=f"off{i}")
            last = self.peer.governance_log("r")[-1]
            self.peer.revoke_decision("r",last["decision_id"],self.now+2+i*2,op_id=f"undo{i}")
            pause.release.set()
            result = pending.result()
            self.assertEqual(result["skipped_before_send" if not i else "discarded_revoked"],1)
            self.assertEqual(len(self.calls),i)
            self.empty_index()
        self.assertEqual(self.sync()["published"],1)
