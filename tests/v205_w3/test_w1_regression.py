from unittest.mock import patch
from w3_fixture import Fixture


class Governance(Fixture):
    def test_private_assistant_and_pairs(self):
        self.put("q","体育馆几点开门？","assistant",audience_context="bystander_present")
        self.put("a","清晨六点。")
        self.assertNotIn("助手提问",self.ask("体育馆几点开门？").text)
        self.put("b","我在东门取了保温壶。","assistant",audience_context="bystander_present")
        self.assertNotIn("保温壶",self.ask("你在东门取了什么？").text)

    def test_no_connection_when_request_is_locked(self):
        self.put("m","备用电池压在书下。要用吗？")
        idx = self.db.ledger_index
        with patch.object(idx,"connection",side_effect=AssertionError),patch.object(idx,"space",side_effect=AssertionError):
            for options in (dict(audience_context=None),dict(local_judgment="offline"),dict(audience_context="bystander_present")):
                cue = self.ask("备用电池放在哪？",embedder=self.fail,**options)
                self.assertEqual((cue.mode,cue.proof_ids),("COMPLY_SILENT",()))
