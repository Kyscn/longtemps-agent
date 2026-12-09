"""Identity must survive a worker that quotes only personality or mannerisms."""
from copy import deepcopy
import unittest

from persona_memory.persona.growth import profile_job, publish_profile
from persona_memory.persona.identity import identity_excerpt, with_identity_excerpt


class ManuscriptIdentityTests(unittest.TestCase):
    def test_named_card_and_escaped_markdown_are_verbatim(self):
        for escape in ("", "\\"):
            marker = (escape + "*") * 2
            title = "云禾 · 灯塔守望人"
            manuscript = f"{escape}# {title}\n{escape}## 身份\n{escape}- 你是{marker}云禾{marker}，守着灯塔。"
            self.assertEqual(identity_excerpt(manuscript), title)
            short = with_identity_excerpt("守着灯塔。", title)
            self.assertEqual(short.splitlines(), [title, "守着灯塔。"])
            self.assertEqual(with_identity_excerpt(short, title), short)

    def test_explicit_declarations_and_user_names(self):
        for manuscript, expected in [
            ("用户姓名：秋弥。\n角色姓名：云禾。\n她很耐心。", "角色姓名：云禾。"),
            ("你叫我小松。\n你叫云禾。", "你叫云禾。"),
            ("她名叫云禾，是一名灯塔守望人。", "她名叫云禾，是一名灯塔守望人。"),
            ("# 角色姓名：云禾\n## 用户\n我叫小松。", "角色姓名：云禾"),
            ("你是一名灯塔守望人。\n她叫小松，是灯塔的访客。", "你是一名灯塔守望人。"),
            ("青禾是一名钟表匠。她有一位朋友。她叫小兰。", "青禾是一名钟表匠。"),
            ("# 青禾 · 钟表匠\n我有位好友。她叫小兰。", "青禾 · 钟表匠"),
            ("# 青禾·女仆\n说话轻。", "青禾·女仆"),
            ("# 聊天指南 · 示例\n称呼用户为小松。", ""),
            ("你是新来的吗？你叫什么？我叫不出你的名字。你不是小兰。", ""),
            ("你是不是小兰？\n角色姓名：青禾。她的朋友叫小兰。", "角色姓名：青禾。"),
            ("我叫云禾。\n## 用户资料\n姓名：小松。", "我叫云禾。"),
            ("请称呼我为小松。\n## 示例\n我叫小松。\n## 语气\n说话温柔。", ""),
            ("我叫用户小松。\n称呼：主人。\n用户：你好。我叫云禾。", ""),
            ("# 秋弥 · 向导\n我叫秋弥子。", "我叫秋弥子。"),
        ]:
            with self.subTest(manuscript=manuscript):
                self.assertEqual(identity_excerpt(manuscript), expected)

    def test_worker_omission_legacy_activation_and_unnamed_replacement(self):
        at = "2026-12-01T10:00:00+08:00"
        snapshot = {"role_id":"sample", "epoch":0, "at":at, "profiles":{}, "policies":{},
                    "evidence":{}, "memories":{}, "topic_table":{"topics":[]}}
        def commit(proposal, rows=()):
            changeset = publish_profile(proposal, list(rows), snapshot)
            for change in changeset["changes"]:
                snapshot[change["collection"]][change["key"]] = change["value"]
            snapshot["epoch"] += 1

        def publish(ref, text, selected):
            row = {"ref":ref,"text":text,"at":at,"role_id":"sample","origin":"initial","speaker":"user"}
            snapshot["evidence"][ref] = row
            job = profile_job([row],snapshot,"initial")
            commit({"expected_epoch":snapshot["epoch"],"job_id":job["job_id"],"profile_kind":"initial",
                    "fields":{"text":selected,"directions":[]},"evidence_refs":[ref]}, [row])

        def activate():
            version = snapshot["policies"]["pending"]["policy_version"]
            snapshot["recalculation"] = {"complete":True,"expected_epoch":snapshot["epoch"],"policy_version":version,"rows":{}}
            commit({"expected_epoch":snapshot["epoch"], "profile_kind":"activate_policy","op_id":"act-"+version,"version":version})

        publish("manuscript1", "我叫云禾。\n她很耐心。", "她很耐心。")
        self.assertEqual(snapshot["profiles"]["current"]["identity_quote"], "我叫云禾。")
        self.assertIn("我叫云禾。", snapshot["profiles"]["current"]["initial_text"])
        history = snapshot["policies"]["v0001"]["initial"]
        history.pop("identity_quote")
        history["initial_text"] = "她很耐心。"
        commit({"expected_epoch":snapshot["epoch"],"profile_kind":"rollback_policy","op_id":"rollback","version":"v0001"})
        self.assertEqual(snapshot["policies"]["pending"]["initial"]["identity_quote"], "我叫云禾。")
        snapshot["policies"]["pending"]["initial"] = deepcopy(history)
        activate()
        self.assertEqual(snapshot["profiles"]["current"]["initial_text"], "我叫云禾。\n她很耐心。")
        publish("manuscript2", "只说短句。请称呼用户为客人。", "只说短句。")
        activate()
        self.assertEqual(snapshot["profiles"]["current"]["identity_quote"], "")
        self.assertNotIn("云禾", snapshot["profiles"]["current"]["initial_text"])
