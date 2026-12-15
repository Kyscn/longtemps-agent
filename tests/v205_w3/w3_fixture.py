from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger import evidence_unit
from persona_memory.ledger.claims import Cue
from persona_memory.ledger.evidence_unit import RetrievalPolicy

ALL = RetrievalPolicy(True,True,True,True,True,True)
OPEN = dict(audience_context="private",local_judgment="ok")


def fact(text, value, domain="unclassified", cue=None):
    return ClaimInput(quote=text,value_text=value,value_key=value,entity_key=value,
        modality="occurred" if domain!="unclassified" else "state",
        predicate_class=domain,value_type="activity" if domain!="unclassified" else "item",
        claim_kind="user_assertion",polarity="affirm",epistemic="asserted",stance="literal",
        cues=(Cue("episode",cue),) if cue else ())


class Fixture(TestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(folder.cleanup)
        self.db = LedgerStore(Path(folder.name)/"trial.sqlite")
        self.addCleanup(self.db.close)
        self.clock = 100
        self.trace = {}

    def put(self,key,text,speaker="user",session="s",claims=(),**kw):
        self.clock += 1
        ids = self.db.ingest_span("r",RawSpanInput(key,session,text,self.clock,key,speaker=speaker),
                                  claims,**{**OPEN,**kw})
        self.assertEqual(len(ids),len(claims))
        return ids

    def hide(self,key,action="DISABLE",**kw):
        self.clock += 1
        self.db.record_decision("r",action,key,self.clock,op_id="op"+str(self.clock),**kw)

    def ask(self,text,policy=ALL,**kw):
        with patch.object(evidence_unit,"DEFAULT_POLICY",policy):
            return StageManager(self.db).prepare_recall("r",text,self.clock+1,self.clock+1,session_id="s",
                    trace=self.trace,**{**OPEN,"online_query_only":True,**kw})
