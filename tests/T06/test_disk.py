import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from persona_memory.workspaces.disk import RoleDisk, atomic_write, digest, read_bytes_or_none


_LOCK_PROCESS = """
import sys
import time
from pathlib import Path
from persona_memory.workspaces.disk import RoleDisk

root, name = Path(sys.argv[1]), sys.argv[2]
(root / (name + ".started")).touch()
with RoleDisk(root, "role-a").locked():
    (root / (name + ".entered")).touch()
    if name == "holder":
        time.sleep(30)
"""

_CRASH_DURING_WRITE = """
import os
import sys
from persona_memory.workspaces import disk

role = disk.RoleDisk(sys.argv[1], sys.argv[2])
def abrupt_exit(source, dest):
    if sys.argv[5] == "after_replace":
        os.replace(source, dest)
    os._exit(67)
disk._replace = abrupt_exit
with role.locked():
    disk.atomic_write(role.business(sys.argv[3]), sys.argv[4].encode())
"""


class RoleDiskTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.disk = RoleDisk(self.root, "role-a")

    def crash_write(self, relative, text, *, role="role-a", stage="before_replace"):
        result = subprocess.run(
            [sys.executable, "-B", "-c", _CRASH_DURING_WRITE, str(self.root), role,
             relative, text, stage],
            cwd=Path(__file__).resolve().parents[2], timeout=10,
        )
        self.assertEqual(result.returncode, 67)

    def test_isolated_paths_and_portable_components(self):
        self.assertEqual(self.disk.business("人设/版本记录/p0003.md"),
                         self.root / "角色资料/role-a/人设/版本记录/p0003.md")
        self.assertEqual(self.disk.private("任务/任务一.json"),
                         self.root / "程序数据/role-a/文件发布/任务/任务一.json")
        for name in ("", ".", "..", "/tmp", "a/b", "a\\b", "x:alt", "NUL", "a?",
                     "COM1.log", "prN .txt", "lpt²", "file.", "dir ", "c\x00d"):
            with self.subTest(role=name), self.assertRaises(ValueError):
                RoleDisk(self.root, name)
        for path in ("", "../elsewhere", "/outside", "a//b", "a/./b", "c:/test",
                     r"..\windows", "CONOUT$.md", "x/../y"):
            with self.subTest(path=path):
                for get_path in (self.disk.business, self.disk.private):
                    with self.assertRaises(ValueError):
                        get_path(path)

    @unittest.skipUnless(os.name == "nt", "case-insensitive Windows role directories")
    def test_case_alias_cannot_access_existing_role(self):
        earlier_alias = RoleDisk(self.root, "ROLE-A")
        self.disk.role.mkdir(parents=True)
        if not earlier_alias.role.is_dir():
            self.skipTest("the selected volume has case-sensitive role directories")
        with self.assertRaises(ValueError):
            with earlier_alias.locked():
                self.fail("a case variant claimed data for an existing handwritten role")
        self.assertFalse(earlier_alias.state.exists())
        with self.disk.locked():
            pass
        with self.assertRaises(ValueError):
            RoleDisk(self.root, "ROLE-A")
        with self.assertRaises(ValueError):
            with earlier_alias.locked():
                self.fail("a case variant acquired the other role's publishing lock")

    def test_linked_path_cannot_address_external_file(self):
        self.disk.role.mkdir(parents=True)
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "kept").write_bytes(b"original")
        link = self.disk.role / "linked"
        if os.name == "nt":
            import _winapi
            try:
                _winapi.CreateJunction(str(outside), str(link))
            except PermissionError:
                self.skipTest("Windows sandbox disallows creating a test junction")
        else:
            link.symlink_to(outside, target_is_directory=True)
        for operation in (lambda: self.disk.business("linked/kept"),
                          lambda: read_bytes_or_none(link / "kept"),
                          lambda: atomic_write(link / "kept", b"changed")):
            with self.assertRaises(ValueError):
                operation()
        self.assertEqual((outside / "kept").read_bytes(), b"original")

    def test_atomic_writes_preserve_previous_on_failure_then_retry(self):
        target = self.disk.business("人设/当前版本/短人设.md")
        self.assertIsNone(read_bytes_or_none(target))
        atomic_write(target, b"first")
        with patch("persona_memory.workspaces.disk.os.replace",
                   side_effect=OSError("interrupted before replace")):
            with self.assertRaises(OSError):
                atomic_write(target, b"second")
        self.assertEqual(read_bytes_or_none(target), b"first")
        self.assertEqual(list(target.parent.iterdir()), [target])
        atomic_write(target, b"second")
        self.assertEqual(read_bytes_or_none(target), b"second")
        self.assertEqual(digest(b""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649"
                                      "b934ca495991b7852b855")

    def test_new_destination_reclaims_flushed_temp_from_obsolete_active_job(self):
        active = "长期记忆/P2_日常/常规/经历/m0072.md"
        archived = "存封记忆/条目/2027-01/经历/m0072.md"
        target = self.disk.business(active)
        atomic_write(target, b"last published active version")
        self.crash_write(active, "expired")
        self.crash_write(active, "other role", role="role-b")
        other = RoleDisk(self.root, "role-b").business(active)
        other_temp, = other.parent.glob(".t06-*.tmp")
        staged, = target.parent.glob(".t06-*.tmp")
        user_file = target.parent / ".t06-user-notes.tmp"
        user_file.write_bytes(b"user notes")
        with self.disk.locked():
            self.assertFalse(staged.exists())
            self.assertEqual(target.read_bytes(), b"last published active version")
            atomic_write(self.disk.business(archived), b"new archived version")
        self.assertEqual(other_temp.read_bytes(), b"other role")
        self.assertEqual(user_file.read_bytes(), b"user notes")

    def test_recovery_preserves_edited_temp_and_completes_post_replace_cleanup(self):
        relative = "人设/当前版本/短人设.md"
        target = self.disk.business(relative)
        self.crash_write(relative, "staged")
        staged, = target.parent.glob(".t06-*.tmp")
        staged.write_bytes(b"manually edited")
        self.crash_write(relative, "published", stage="after_replace")
        receipts = self.disk.private("暂存登记")
        self.assertEqual(len(list(receipts.glob("*.stage"))), 1)
        with self.disk.locked():
            self.assertEqual(list(receipts.glob("*.stage")), [])
        self.assertEqual(target.read_bytes(), b"published")
        self.assertEqual(staged.read_bytes(), b"manually edited")

    def test_recovery_rejects_marker_path_traversal(self):
        relative = "人设/当前版本/短人设.md"
        self.crash_write(relative, "staged")
        receipts = self.disk.private("暂存登记")
        marker, = receipts.glob("*.stage")
        _, nonce, expected_digest, _ = marker.name.split(".")
        outside = self.root / "角色资料/role-b"
        outside.mkdir()
        sentinel = outside / f".t06-{nonce}.tmp"
        sentinel.write_bytes(b"staged")
        forged = b"business/../role-b/another.md"
        marker.write_bytes(forged)
        marker.rename(receipts / f"{digest(forged)}.{nonce}.{expected_digest}.stage")
        with self.disk.locked():
            self.assertEqual(sentinel.read_bytes(), b"staged")

    def test_thread_lock_serializes_only_its_role(self):
        started, entered = threading.Event(), threading.Event()

        def same_role():
            started.set()
            with RoleDisk(self.root, "role-a").locked():
                entered.set()

        with self.disk.locked():
            thread = threading.Thread(target=same_role, daemon=True)
            thread.start()
            self.assertTrue(started.wait(5))
            with RoleDisk(self.root, "role-b").locked():
                self.assertFalse(entered.wait(0.15))
        thread.join(5)
        self.assertTrue(entered.is_set())

    def test_terminated_process_releases_lock_for_waiter(self):
        prototype = Path(__file__).resolve().parents[2]

        def launch(name):
            proc = subprocess.Popen([sys.executable, "-B", "-c", _LOCK_PROCESS, str(self.root), name],
                                    cwd=prototype, stdout=subprocess.DEVNULL)

            def stop():
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)
            self.addCleanup(stop)
            return proc

        def await_marker(name, proc):
            deadline = time.monotonic() + 10
            while not (self.root / name).exists():
                self.assertIsNone(proc.poll(), name)
                self.assertLess(time.monotonic(), deadline, name)
                time.sleep(0.02)

        holder = launch("holder")
        await_marker("holder.entered", holder)
        waiter = launch("waiter")
        await_marker("waiter.started", waiter)
        with self.assertRaises(subprocess.TimeoutExpired):
            waiter.wait(timeout=0.15)
        self.assertFalse((self.root / "waiter.entered").exists())
        holder.kill()
        holder.wait(timeout=10)
        self.assertEqual(waiter.wait(timeout=10), 0)
        self.assertTrue((self.root / "waiter.entered").is_file())
