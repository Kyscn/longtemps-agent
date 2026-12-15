import hashlib
import json
from unittest.mock import patch
from _fixtures import Fixture, OPEN


class Persistent(Fixture):
    def test_atomic_metadata(self):
        g=self.ledger
        with patch.object(g,"_append_privacy_marker",side_effect=OSError):
            with self.assertRaises(OSError):
                self.put("fail","请保密。")
        self.assertEqual(g.store._db.execute("SELECT count(*) FROM v2_raw_spans").fetchone()[0],0)
        span=self.put("t","保温杯是红的。",audience_context=None)
        marker,=g.governance_log("r")
        self.assertEqual(marker["op_id"],"privacy:"+hashlib.sha256(b"t").hexdigest())
        self.assertEqual(marker["created_at"],span.created_at)
        self.assertIsNone(marker["reason_text"])
        self.assertEqual(json.loads(marker["scope_rule"]),dict(v=2,op="turn_privacy",
                         restricted=True,sticky=True,causes=["audience"]))
        g.ingest_span("r",span)
        self.assertEqual(len(g.governance_log("r")),1)
        with self.assertRaises(ValueError):
            g.ingest_span("r",span,**OPEN)

    def test_restart_bystander(self):
        self.put("plain","我的水壶在桌上。",audience_context="bystander_present")
        self.reopen()
        self.sync()
        self.empty_index()
        self.assertEqual(self.calls,[])
        self.assertFalse(self.ledger.lookup_span_pointers("r","plain",self.now,self.now,**OPEN).full_text)

    def test_ordinary_m1_digest_matches_original_wire_format(self):
        from dataclasses import asdict
        from persona_memory.ledger.writer import request_hash
        span=self.put("old","今天把木盒放在柜里。")
        raw=json.dumps([asdict(span),[],[],True],ensure_ascii=False,sort_keys=True,
                       separators=(",",":"),allow_nan=False).encode()
        digest=hashlib.sha256(raw).hexdigest()
        self.assertEqual(request_hash(span,(),(),True,**OPEN),digest)
        for change in (dict(audience_context=None),dict(local_judgment="error"),dict(paragraph_boundary=True)):
            self.assertNotEqual(request_hash(span,(),(),True,**{**OPEN,**change}),digest)
