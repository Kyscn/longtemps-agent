from _fixtures import Fixture, OPEN
from persona_memory.ledger import ClaimInput
from persona_memory.ledger.barrier import load_authorized_atoms


class Exits(Fixture):
    def test_denied_even_for_an_open_fact(self):
        text="我的储物柜在松露湾。"
        fact=ClaimInput(quote=text,value_text="松露湾",value_key="松露湾",entity_key="松露湾",
            modality="state",predicate_class="unclassified",value_type="item",
            claim_kind="user_assertion",polarity="affirm",epistemic="asserted",stance="literal")
        self.put("open",text,events=(fact,))
        g=self.ledger
        t=self.now
        self.assertTrue(g.project_star_graph("r",t,t,**OPEN).nodes)
        for kw in ({},dict(OPEN,local_judgment="offline"),dict(audience_context="bystander_present")):
            with g._transaction() as db:
                self.assertFalse(load_authorized_atoms(db,"r",t,**kw))
            self.assertFalse(g.project_star_graph("r",t,t,**kw).nodes)
            self.assertFalse(g.read_snapshot("r",t,t,**kw).facts)
            self.assertFalse(g.governed_recent_context("r","s",t,**kw))
            self.assertFalse(g.lookup_span_pointers("r","open",t,t,**kw).full_text)
            self.assertIsNone(g.read_external_ref("r","open.0",t,t,**kw))
            self.assertFalse(g.query_constrained_hub("r",{"entity_key":"松露湾"},t,t,**kw)["items"])
            self.assertFalse(g.query_two_hop_facts("r",["松露湾"],t,t,**kw))
            self.assertFalse(g.query_unmapped_evidence("r","unclassified",t,t,**kw))
            self.assertFalse(g.query_soft_track("r","plan",t,t,**kw))
            self.assertNotIn("松露湾",repr(g.query_state_timeline("r","label",None,t,t,**kw)))
            self.assertNotIn("松露湾",repr(g.query_distinct_count("r","label",t,t,**kw)))
