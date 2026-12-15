from _fixtures import Fixture, OPEN
from persona_memory.ledger.audience_privacy import normalize_audience, normalize_local_judgment
from persona_memory.ledger.rpc import dispatch


class Inputs(Fixture):
    def test_strict(self):
        class Mimic(str):
            pass
        for fn, good, denied in ((normalize_audience,"private","bystander_present"),
                                 (normalize_local_judgment,"ok","error")):
            self.assertEqual(fn(good, good), good)
            self.assertEqual(fn(), denied)
            for bad in (None, "", True, 1, [], {}, good.upper(), " "+good, Mimic(good)):
                self.assertEqual(fn(good, bad), denied)
        for bad in (1, "true", None, []):
            with self.assertRaises(ValueError):
                self.put("bad","海边散步",paragraph_boundary=bad)

    def test_context_is_required(self):
        self.put("a","请保密。")
        c = dict(role_id="r",session_id="s",at="2034-01-01T00:00:00Z")
        p = dict(text="今天午餐吃什么？",paragraph_boundary=True,**OPEN)
        def locked(**kw):
            return dispatch(self.ledger.store,"ledger.privacy",{**c,**kw},p)["locked"]
        self.assertTrue(locked())
        self.assertTrue(locked(**OPEN))
        self.assertFalse(locked(**OPEN,paragraph_boundary=True))
        p["local_judgment"]="offline"
        self.assertTrue(locked(**OPEN,paragraph_boundary=True))
