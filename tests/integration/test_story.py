import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from persona_memory.app.demo import Story, context, creation, run


class StoryTests(unittest.TestCase):
    def test_red_black_tree_uses_published_topic_and_revoke_removes_catalog_entry(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as cleanup:
            story = Story(Path(folder))
            cleanup.callback(story.service.close)
            topic, sentence, ref = "算法与数据结构", "以后讲算法时先举例，直到我改口。", "rules/1"
            story.append(context("rules"), ref, sentence, "我会先举例。")
            story.extract("rules", [creation(
                ref, sentence, "agreement", sentence, [("assistant", "action", "先举例")],
                topics=[topic], agreement_mode="standing", rule_action="先举例",
                applicable_topics=[topic], importance=.8)])
            job = story.job("profile", profile_kind="standing", source_refs=[ref])
            supplied = json.loads(job["messages"][-1]["content"])
            mid = supplied["standing"][0]["id"]
            story.complete(job, {"fields": {"text": "讲算法时先举例。", "scope": "topic",
                           "topics": [topic], "memory_ids": [mid]}, "evidence_refs": [ref]})
            for sid, expected in (("before", [{"text": "先举例", "speaker": "user", "spoken_date":"2026-12-01"}]), ("after", [])):
                ctx, ref, question = context(sid), sid + "/1", "红黑树怎么旋转？"
                pre = story.prepare(ctx, ref, question)
                self.assertEqual(pre["rule_topics"], [topic] if expected else [])
                self.assertEqual(pre["public_items"], [])
                query = story.rpc("memory.query", ctx, {"user_event_ref": ref, "query": {"topics": [topic]}})
                self.assertEqual(query["public_items"], expected)
                story.append(ctx, ref, question, "左旋时，右孩子上升。")
                if sid == "before":
                    revoke, user_ref = context("revoke"), "revoke/1"
                    story.prepare(revoke, user_ref, "撤回讲算法时先举例的约定。")
                    result = story.rpc("memory.action", revoke, {"op_id": "withdraw-rule",
                                       "user_event_ref": user_ref, "action": "revoke", "target_hint": "先举例"})
                    self.assertEqual(result["state"], "ready")

    def test_from_empty_directory_through_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            result = run(root)
            role = root / "角色资料/role-a"
            self.assertEqual({p.name for p in role.iterdir() if p.is_dir()},
                             {"人设", "临时记忆", "长期记忆", "存封记忆", "潜意识", "最高意志"})
            self.assertEqual(json.loads(Path(result["report"]).read_text(encoding="utf-8")), result)
            self.assertEqual(result["restaurant"]["first_raw"], 47)
            self.assertEqual(result["restaurant"]["day45_raw"], 23.5)
            self.assertEqual(result["restaurant"]["capacity"]["moved"], 1)
            self.assertEqual(result["recall"]["public_answer"], "那家店叫松桥面馆。")
            self.assertTrue((role / result["confirmation"]["current_path"]).exists())
            self.assertFalse((role / result["restaurant"]["archive_path"]).exists())
            self.assertEqual(result["recall"]["confirmations"], 0)
            self.assertEqual(result["revoke"]["late_job_result"], "conflict")
            self.assertTrue(result["egg"]["resumed_after_restart"])
            self.assertEqual(result["confirmation"]["moved_at_day7"], 0)
            self.assertEqual(result["confirmation"]["moved_next_microsecond"], 1)
            self.assertEqual(result["confirmation"]["confirmations"], 1)
            self.assertEqual(result["confirmation"]["half_life_days"], 67.5)


if __name__ == "__main__":
    unittest.main()
