import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from persona_memory.app import Service
from persona_memory.workspaces.api import publish


class MaintenanceRetryTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.svc = self.open()
        self.ctx = {"audience_context":"private","local_judgment":"ok","role_id":"role-a","session_id":"worker","turn_id":"r1","origin":"worker"}
        old = {"version":"p0001","profile_version":"p0001","status":"historical","entries":[],
               "initial_text":"我是读书伙伴。"}
        current = {**old,"version":"p0002","profile_version":"p0002","status":"current"}
        self.svc.store.commit(self.ctx,{"op_id":"seed","expected_epoch":0,
            "changes":[{"collection":"profiles","key":key,"operation":"upsert","value":row}
                       for key,row in [("p0001",old),("current",current)]]})
        self.rollback = {"op_id":"rollback-1","reason":"rollback_profile","version":"p0001"}
        self.serial = 0

    def open(self):
        service = Service(self.root/"roles.db",self.root/"workspace")
        self.addCleanup(service.close)
        return service

    def rpc(self, svc, payload, method="maintenance.run", ctx=None):
        self.serial += 1
        return svc.handle({"type":"request","contract":"1.0","request_id":str(self.serial),"method":method,
                           "context":ctx or self.ctx,"payload":payload})

    def result(self, reply):
        self.assertTrue(reply["ok"],reply)
        return reply["result"]

    def test_rollback_replays_across_restart(self):
        result = self.result(self.rpc(self.svc,self.rollback))
        self.assertEqual({"moved":0,"published":2,"pressure_pending":False,"next_check_at":None},result)
        before = self.svc.store.role_snapshot(self.ctx)
        self.assertEqual("p0003",before["profiles"]["current"]["version"])
        self.assertEqual("p0001",before["profiles"]["current"]["restored_from"])
        self.svc.close()
        self.svc = self.open()
        self.assertEqual(result,self.result(self.rpc(self.svc,self.rollback)))
        for payload in [{**self.rollback,"version":"p0002"},{**self.rollback,"reason":"scheduled"}]:
            self.assertEqual("conflict",self.rpc(self.svc,payload)["error"]["code"])
        self.assertEqual(before,self.svc.store.role_snapshot(self.ctx))
        self.assertEqual([],self.svc.store.unfinished_exports("role-a"))
        path = self.root/"workspace"/"角色资料"/"role-a"/"人设"/"版本记录"/"p0003.md"
        self.assertTrue(path.is_file())

    def test_partial_publish_failure_resumes_remaining_files_without_reapplying_rollback(self):
        written = []
        def crash_after_one(job,snapshot,root):
            if written:
                raise OSError("injected write interruption")
            receipt = publish(job,snapshot,root)
            written.append(receipt["job_id"])
            return receipt
        with self.assertLogs(level="ERROR"), patch("persona_memory.workspaces.api.publish",crash_after_one):
            response = self.rpc(self.svc,self.rollback)
        self.assertEqual("unavailable",response["error"]["code"])
        self.assertEqual(1,len(written))
        self.assertEqual(1,len(self.svc.store.unfinished_exports("role-a")))
        epoch = self.svc.store.role_snapshot(self.ctx)["epoch"]
        # The second job remains leased. A retry on the running process cannot declare publication complete.
        self.assertEqual("unavailable",self.rpc(self.svc,self.rollback)["error"]["code"])
        self.assertEqual("conflict",self.rpc(self.svc,{**self.rollback,"version":"p0002"})["error"]["code"])
        self.svc.close()
        self.svc = self.open()
        completed = self.result(self.rpc(self.svc,self.rollback))
        self.assertEqual(2,completed["published"])
        self.assertEqual(epoch,self.svc.store.role_snapshot(self.ctx)["epoch"])
        self.assertEqual(completed,self.result(self.rpc(self.svc,self.rollback)))
        self.assertEqual([],self.svc.store.unfinished_exports("role-a"))

    def test_unrelated_method_cannot_reuse_id_while_publication_in_progress(self):
        other = self.open()
        inside, allow = threading.Event(), threading.Event()
        drain = self.svc.export
        def pause(role):
            inside.set()
            if not allow.wait(10):
                raise RuntimeError("timed out waiting for the second request")
            return drain(role)
        with patch.object(self.svc,"export",pause), ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.rpc,self.svc,self.rollback)
            try:
                self.assertTrue(inside.wait(10))
                main = {**self.ctx,"origin":"main","session_id":"another"}
                append = {"op_id":self.rollback["op_id"],"user_event_ref":"other-ref","user_text":"今天读了书。",
                          "assistant_event_ref":"answer","assistant_text":"嗯。","completed_at":"2026-12-01T11:00:00+08:00"}
                self.assertEqual("conflict",self.rpc(other,append,"turn.append",main)["error"]["code"])
                self.assertEqual("conflict",self.rpc(other,{**self.rollback,"reason":"manual"})["error"]["code"])
                self.assertEqual({},other.store.records(main,"turns"))
                twin = self.result(self.rpc(other,self.rollback))
            finally:
                allow.set()
            result = self.result(future.result(10))
        self.assertEqual(twin,result)
        self.assertEqual(result,self.result(self.rpc(other,self.rollback)))

    def test_generic_operation_counts_backlog_once_and_legacy_scheduler_can_drain_new_backlog(self):
        p = {"op_id":"drain-1","reason":"scheduled"}
        first = self.result(self.rpc(self.svc,p))
        self.assertEqual(0, first["published"])
        c = {**self.ctx,"origin":"main","session_id":"discussion"}
        append = {"op_id":"add-after-maintenance","user_event_ref":"new-ref","user_text":"我又来了。",
                  "assistant_event_ref":"a","assistant_text":"欢迎。","completed_at":"2026-12-01T11:00:00+08:00"}
        self.result(self.rpc(self.svc,append,"turn.append",c))
        self.assertEqual(first,self.result(self.rpc(self.svc,p)))
        self.assertEqual(1,len(self.svc.store.unfinished_exports("role-a")))
        self.assertEqual("conflict",self.rpc(self.svc,{**p,"reason":"test"})["error"]["code"])
        self.assertEqual(1,self.result(self.rpc(self.svc,{"reason":"manual"}))["published"])
        self.assertEqual(0,self.result(self.rpc(self.svc,{"reason":"manual"}))["published"])


if __name__ == "__main__":
    unittest.main()
