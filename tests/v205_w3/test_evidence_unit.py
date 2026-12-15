from unittest.mock import patch
from dataclasses import FrozenInstanceError
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.evidence_unit import EvidenceFragment
from w3_fixture import Fixture, fact


class Units(Fixture):
    def test_interval_immutable(self):
        f = EvidenceFragment("a","s","user","personal",1,4,"M12",(),"core")
        with self.assertRaises(FrozenInstanceError):
            f.text = "M13"
        with self.assertRaises(ValueError):
            EvidenceFragment("a","s","user","personal",1,2,"M12",(),"core")

    def test_qualified_no_zoom(self):
        t = "该楼层的值勤表贴在电梯口。"
        self.put("v","董主任负责。"+t,claims=[fact(t,"值勤表")])
        with patch.object(ReadFrame,"zoom_contexts",side_effect=AssertionError):
            cue = self.ask("值勤表谁负责，贴在哪？",max_groups=1)
        self.assertIn("董主任",cue.text)
        self.assertIn("电梯口",cue.text)
        self.assertEqual((cue.zoom_used,cue.extra_bytes),(0,0))
        self.assertIn("subject",str(self.trace["minimal_units"]))

    def test_incidental_sibling_is_zoom_only(self):
        sentence = "I painted the ceiling."
        self.put("a",sentence+" The skylight is tinted.",claims=[fact(sentence,"ceiling","work")])
        q = "What marks were on my ceiling skylight?"
        base = self.ask(q,force_recall=True)
        zoom = self.ask(q,allow_zoom=True,force_recall=True)
        self.assertNotIn("tinted",base.text)
        self.assertIn("tinted",zoom.text)
        self.assertEqual(zoom.extra_bytes,len(zoom.text.encode())-len(base.text.encode()))
