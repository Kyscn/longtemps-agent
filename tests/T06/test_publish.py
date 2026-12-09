import json
from pathlib import Path
import tempfile
import unittest

from persona_memory.workspaces.api import publish, read_initial
from t06_cases import (
    ACTIVE_INDEX, ARCHIVE_INDEX, ARCHIVED, CANDIDATE, CURRENT_PROFILE, EGG_TURN,
    INITIAL, ITEM, REGULAR, ROLE, SAMPLE, bodies, crash, egg_case, memory_case,
    migration_case, profile_case, supporting_records, task,
)


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.role = self.root / "角色资料" / ROLE

    def send(self, pair, expected="written"):
        job, snap = pair
        receipt = publish(job, snap, self.root)
        self.assertEqual(receipt["job_id"], job["job_id"])
        self.assertEqual(receipt["revision"], job["revision"])
        self.assertEqual(receipt["result"], expected)
        if expected == "written":
            self.assertEqual(receipt["relative_path"], job["new_relative_path"])
        return receipt

    def read(self, relative):
        return (self.role / relative).read_text(encoding="utf-8")

    def test_noodles_archive_and_restore(self):
        for rev, where, raw in [
            (1, REGULAR, 47), (2, CANDIDATE, 23.5), (3, ARCHIVED, 23.5), (4, REGULAR, 47),
        ]:
            with self.subTest(revision=rev):
                self.send(memory_case(rev))
                self.assertEqual(bodies(self.role), [where])
                doc = self.read(where)
                self.assertTrue(doc.startswith("---\n"))
                header, body = doc[4:].split("\n---\n", 1)
                for field in (ITEM, ROLE, str(raw), "2026-11-24", "s007/124"):
                    self.assertIn(field, header)
                self.assertIn("松桥面馆", body)
                if rev == 3:
                    self.assertIn(CANDIDATE, header)
                    self.assertIn("容量整理", header)
                in_index, out_index = (
                    (ARCHIVE_INDEX, ACTIVE_INDEX) if rev == 3 else (ACTIVE_INDEX, ARCHIVE_INDEX)
                )
                self.assertIn(ITEM, self.read(in_index))
                self.assertNotIn(ITEM, self.read(out_index))
                if rev >= 3:
                    migration = migration_case(restored=rev == 4)
                    self.send(migration)
                    log = json.loads(self.read(migration[0]["new_relative_path"]))
                    for key in ("memory_id", "moved_at", "old_relative_path", "new_relative_path"):
                        self.assertEqual(log[key], migration[1]["value"][key])
        self.assertEqual(
            {p.name for p in self.role.iterdir() if p.is_dir()},
            {"人设", "临时记忆", "长期记忆", "存封记忆", "潜意识", "最高意志"},
        )

    def test_display_rounding_never_selects_physical_tier(self):
        pair = memory_case(2)
        pair[1]["value"]["score"] = SAMPLE["tier_edges"][0].copy()
        self.send(pair)
        self.assertEqual(bodies(self.role), [CANDIDATE])
        self.assertIn("29.8", self.read(CANDIDATE))
        self.assertIn("30", self.read(CANDIDATE))
        pair[1]["value"]["score"] = SAMPLE["score_cases"][2].copy()
        pair[0]["revision"] = pair[1]["revision"] = pair[1]["current_revision"] = 3
        pair[1]["value"]["revision"] = 3
        pair[0]["job_id"] = "x-capped-3"
        self.send(pair)
        self.assertEqual(bodies(self.role), [CANDIDATE])
        self.assertIn("29.14", self.read(CANDIDATE))

    def test_recover_after_process_termination(self):
        for stage in ("before_replace", "after_replace", "before_receipt"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                role = root / "角色资料" / ROLE
                publish(*memory_case(1), root)
                publish(*memory_case(2), root)
                stopped = crash(root, memory_case(3), stage)
                self.assertEqual(stopped.returncode, 73, stopped.stderr.decode(errors="replace"))
                present = bodies(role)
                if stage == "before_replace":
                    self.assertEqual(present, [CANDIDATE])
                if stage == "after_replace":
                    self.assertCountEqual(present, [CANDIDATE, ARCHIVED])
                if stage == "before_receipt":
                    self.assertEqual(present, [ARCHIVED])
                first = publish(*memory_case(3), root)
                again = publish(*memory_case(3), root)
                self.assertEqual(first, again)
                self.assertEqual(first["result"], "written")
                self.assertEqual(bodies(role), [ARCHIVED])
                self.assertNotIn(ITEM, (role / ACTIVE_INDEX).read_text(encoding="utf-8"))
                self.assertIn(ITEM, (role / ARCHIVE_INDEX).read_text(encoding="utf-8"))

    def test_skipped_version_and_previously_fetched_stale_snapshot(self):
        self.send(memory_case(1))
        stopped = crash(self.root, memory_case(2), "after_replace")
        self.assertEqual(stopped.returncode, 73, stopped.stderr.decode(errors="replace"))
        self.send(memory_case(3))
        self.send(memory_case(2), "obsolete")
        self.assertEqual(bodies(self.role), [ARCHIVED])
        delayed = memory_case(4)
        delayed[1].update(current_revision=5, obsolete=True)
        self.send(delayed, "obsolete")
        self.assertEqual(bodies(self.role), [ARCHIVED])

    def test_modify_generated_file_then_migrate(self):
        self.send(memory_case(1))
        edit = "手改生成文件的虚构备注\r\n".encode("utf-8")
        (self.role / REGULAR).write_bytes(edit)
        pair = memory_case(2)
        first = self.send(pair, "conflict")
        self.assertEqual(bodies(self.role), [CANDIDATE])
        self.assertIn("松桥面馆", self.read(CANDIDATE))
        copies = [p for p in self.root.rglob("*") if p.is_file() and p.read_bytes() == edit]
        self.assertTrue(copies, "外部改件应逐字节保留")
        self.assertEqual(self.send(pair, "conflict"), first)
        self.assertTrue(all(p.read_bytes() == edit for p in copies))

    def test_initial_profile_handwritten_wins(self):
        path = self.role / INITIAL
        path.parent.mkdir(parents=True)
        path.write_text("这是一份虚构手稿。", encoding="utf-8")
        original = read_initial(self.root, ROLE)
        self.assertEqual(original["text"], "这是一份虚构手稿。")
        edit = "我手写的虚构角色喜欢听雨。\r\n".encode("utf-8")
        path.write_bytes(edit)
        self.assertNotEqual(original["source_hash"], read_initial(self.root, ROLE)["source_hash"])
        self.send(task("initial_profile", "initial", 1, INITIAL, {"text": original["text"]}), "conflict")
        self.assertEqual(path.read_bytes(), edit)

    def test_deliberately_cleared_initial_profile_stays_empty(self):
        self.send(task("initial_profile", "initial", 1, INITIAL, {"text": "虚构的原始手稿。"}))
        path = self.role / INITIAL
        path.write_bytes(b"")
        self.assertEqual(read_initial(self.root, ROLE)["text"], "")
        self.send(task("initial_profile", "initial", 2, INITIAL,
                       {"text": "后台持有的旧手稿。"}, old=INITIAL), "conflict")
        self.assertEqual(path.read_bytes(), b"")

    def test_same_path_external_edit_has_comparable_versions(self):
        self.send(profile_case(1))
        path = self.role / CURRENT_PROFILE
        edit = "这是编辑器保存的虚构短句。"
        path.write_bytes(edit.encode("utf-8"))
        receipt = self.send(profile_case(2), "conflict")
        self.assertIn("直接问候用户", self.read(CURRENT_PROFILE))
        # 回执应能定位冲突证据；同一路径前后两种措辞均可被人核对。
        other_paths = [self.root / v for k, v in receipt.items() if isinstance(v, str)
                       and k not in {"job_id", "result", "relative_path", "lease_token"}]
        folders = [p for p in other_paths if p.is_dir()]
        self.assertTrue(folders, receipt)
        patches = [p.read_text(encoding="utf-8") for d in folders for p in d.rglob("*.diff")]
        self.assertTrue(any(edit in diff and "直接问候用户" in diff for diff in patches))

    def test_interleaved_items_have_separate_rows_in_index(self):
        self.send(memory_case(1))
        second = memory_case(1)
        other = "m0088"
        second[0].update(job_id="x-second-item", object_id=other,
                         new_relative_path=REGULAR.replace(ITEM, other))
        second[1]["value"].update(memory_id=other, body="虚构的第二条经历。")
        self.send(second)
        self.send(memory_case(3))
        self.assertIn(other, self.read(ACTIVE_INDEX))
        self.assertNotIn(ITEM, self.read(ACTIVE_INDEX))
        self.assertIn(ITEM, self.read(ARCHIVE_INDEX))
        self.assertNotIn(other, self.read(ARCHIVE_INDEX))

    def test_retirement_removes_current_body_and_blocks_old_file_task(self):
        self.send(memory_case(1))
        job, snap = memory_case(2)
        job["new_relative_path"] = None
        snap["value"]["status"] = "revoked"
        self.send((job, snap))
        self.send(memory_case(1), "obsolete")
        self.assertEqual(bodies(self.role), [])
        self.assertNotIn(ITEM, self.read(ACTIVE_INDEX))

    def test_revoked_profile_survives_late_old_job(self):
        first = profile_case(1)
        self.send(first)
        self.assertIn("松果", self.read(CURRENT_PROFILE))
        self.send(profile_case(2))
        self.send(first, "obsolete")
        self.assertNotIn("松果", self.read(CURRENT_PROFILE))
        self.assertIn("直接问候用户", self.read(CURRENT_PROFILE))
        self.assertIn("松果", self.read("人设/版本记录/p0001.md"))
        self.assertIn("直接问候用户", self.read("人设/版本记录/p0002.md"))

    def test_t05_separate_history_jobs_keep_single_writer(self):
        for kind, current, ver, history in [
            ("profile", CURRENT_PROFILE, "p0003", "人设/版本记录/p0003.md"),
            ("policy", "最高意志/生效规则/成长规则.yaml", "v0003", "最高意志/版本记录/v0003.yaml"),
        ]:
            with self.subTest(kind=kind):
                data = {f"{kind}_version": ver, "text": "虚构当前短句。", "status": "current"}
                history_fields = {**data, "status": "historical", "source_ref": "fiction/snapshot"}
                self.send(task(kind, ver, 1, history, history_fields, job_id=f"x-{kind}-history"))
                original = self.read(history)
                self.assertIn("fiction/snapshot", original)
                self.send(task(kind, "current", 1, current,
                               {**data, "history_separately_exported": True},
                               job_id=f"x-{kind}-head"))
                self.assertEqual(self.read(history), original)

    def test_egg_turn_lives_only_in_its_session(self):
        self.send(egg_case())
        self.assertIn("星纹胡桃树", self.read(EGG_TURN))
        for p in self.role.rglob("*"):
            if p.is_file() and p != self.role / EGG_TURN:
                self.assertNotIn("星纹胡桃树".encode("utf-8"), p.read_bytes(), p)

    def test_batch_clarification_rule_publication_and_egg_summary(self):
        for pair in supporting_records():
            self.send(pair)
            self.assertTrue((self.role / pair[0]["new_relative_path"]).is_file())
        q = json.loads(self.read("临时记忆/待澄清/s007/q0002.json"))
        self.assertEqual(q["state"], "closed")
        self.assertIn("s007/124", self.read("临时记忆/整理批次/s007/b0004.json"))
        self.assertIn("s007/124", self.read("临时记忆/回合记录/s007/2026-12/r000012.md"))
        self.assertIn("饭菜", self.read("最高意志/生效规则/主题词表.yaml"))
        self.assertIn("虚构后台边界标记", self.read("最高意志/版本记录/v0003.yaml"))
        summary = self.read("最高意志/彩蛋可读/原则摘要.md")
        self.assertIn("留意日常饮食回忆", summary)
        self.assertNotIn("虚构后台边界标记", summary)
        self.assertNotIn("high_water", summary)
        self.assertIn("给树取了名字", self.read("潜意识/彩蛋会话/e003/会话摘要.md"))


if __name__ == "__main__":
    unittest.main()
