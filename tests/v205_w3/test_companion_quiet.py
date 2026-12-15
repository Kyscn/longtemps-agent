from unittest.mock import patch
from w3_fixture import Fixture


class Quiet(Fixture):
    def test_no_probe_even_when_forced(self):
        self.put("t","我在展馆做志愿者。")
        idx = self.db.ledger_index
        with patch.object(idx,"connection",side_effect=AssertionError),patch.object(idx,"space",side_effect=AssertionError):
            for q in ("想起展馆就心烦，抱抱我。","我是不是又太矫情了？","如果考试失常怎么办？",
                      "我委屈得想哭。","你是不是嫌我烦？","你好！","帮我写篇游记。"):
                with self.subTest(q=q):
                    cue = self.ask(q,force_recall=True,embedder=self.fail)
                    self.assertEqual((cue.mode,cue.text,cue.hot_tail),("RECALL_SILENT","",()))
