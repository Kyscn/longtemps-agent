from _fixtures import Fixture, OPEN


class Judgment(Fixture):
    def test_recovery_cannot_promote_failed_sources(self):
        for n, failure in enumerate(("offline","uncertain","error",None)):
            text = "锻造样件编号甲"+str(n)
            self.put(str(n), text, session=str(n), local_judgment=failure)
            cue, trace = self.recall(local_judgment=failure)
            self.assertEqual(cue.mode,"COMPLY_SILENT")
            self.assertEqual(trace["ranking"],[])
            self.assertFalse(self.ledger.extraction_messages("r","fresh",self.now,text,**OPEN))
        self.reopen()
        self.sync()
        self.empty_index()
        self.assertFalse(self.calls)
