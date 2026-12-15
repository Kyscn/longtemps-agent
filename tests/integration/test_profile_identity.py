import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.app import Service
from persona_memory.workspaces import read_initial
from persona_memory.workspaces.layout import INITIAL


class PublishedIdentityTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.service = Service(root/"memory.db", root/"roles")
        self.addCleanup(self.service.close)
        self.ctx = {"audience_context":"private","local_judgment":"ok","role_id":"role-a", "session_id":"maintenance", "turn_id":"r1", "origin":"worker"}
        read_initial(root/"roles", "role-a")
        self.role = root/"roles"/"角色资料"/"role-a"
        self.manual = self.role/INITIAL
        self.manual.write_text(r"\# 商陆 · 图书管理员" + "\n" + r"\- 你是\*\*商陆\*\*，在镇上图书馆工作。说话很轻。", encoding="utf8")
        self.source = self.manual.read_bytes()
        self.sha = hashlib.sha256(self.source).hexdigest()

    def seed(self, **overrides):
        row = {"version":"p0001", "profile_version":"p0001", "initial_ref":"initial-"+self.sha,
               "source_hash":self.sha, "initial_text":"说话很轻。", "policy_version":"v0001",
               "entries":[], **overrides}
        records = [("profiles","current",dict(row,status="current")), ("profiles","p0001",dict(row,status="historical")),
                   ("policies","current",{"policy_version":"v0001","status":"current","directions":{"保管书籍":0.6}})]
        self.service.store.commit(self.ctx,{"op_id":"fixture","expected_epoch":0,
            "changes":[{"operation":"upsert","collection":col,"key":key,"value":val} for col,key,val in records]})

    def rpc(self, method, payload, ctx=None):
        reply = self.service.handle({"contract":"1.0","type":"request","method":method,"request_id":"test",
                                     "context":ctx or self.ctx,"payload":payload})
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def test_existing_approved_manuscript_repaired_locally_and_idempotently(self):
        self.seed()
        snapshot = lambda: self.service.store.role_snapshot(self.ctx)
        before = snapshot()
        op = {"reason":"repair_identity", "op_id":"repair-approved-profile"}
        result = self.rpc("maintenance.run",op)
        self.assertEqual(result["published"],2)
        self.assertEqual(self.rpc("maintenance.run",op),result)
        after = snapshot()
        restored = after["profiles"]["current"]
        self.assertEqual(restored["version"],"p0002")
        for key in ("initial_ref","source_hash","entries","policy_version"):
            self.assertEqual(restored[key], before["profiles"]["current"][key])
        self.assertEqual(after["policies"], before["policies"])
        self.assertEqual(after["profiles"]["p0001"], before["profiles"]["p0001"])
        self.assertEqual(self.manual.read_bytes(), self.source)
        short = (self.role/"人设"/"当前版本"/"短人设.md").read_text(encoding="utf8").split("---\n",2)[2].strip()
        self.assertIn("商陆",short)
        self.assertIn("图书管理员",short)
        self.assertIn("说话很轻",short)
        for sid in ("old","new"):
            ctx = dict(self.ctx,session_id=sid,origin="main")
            response = self.rpc("turn.prepare",{"user_text":"讲讲你自己","user_event_ref":sid+"/1","recent_public":[]},ctx)
            self.assertTrue(response["roleplay_active"])
            self.assertEqual(response["profile_text"],short)
        self.assertEqual(self.rpc("maintenance.run",{"reason":"repair_identity"})["published"],0)
        self.assertEqual(snapshot()["profiles"]["current"]["version"],"p0002")

    def test_unpublished_manuscript_edit_does_not_enter_current_profile(self):
        self.seed()
        self.manual.write_text("我叫秋晓。",encoding="utf8")
        self.assertEqual(self.rpc("maintenance.run",{"reason":"repair_identity"})["published"],0)
        self.assertEqual(self.service.store.role_snapshot(self.ctx)["profiles"]["current"]["version"],"p0001")

    def test_revoked_manuscript_is_not_reintroduced(self):
        self.seed(revoked_refs=["initial-"+self.sha])
        self.assertEqual(self.rpc("maintenance.run",{"reason":"repair_identity"})["published"],0)

