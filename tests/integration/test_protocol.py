"""Exercise the UTF-8 stdio server as a separate process. All data is synthetic."""
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from persona_memory.store.api import open_store


ROOT = Path(__file__).resolve().parents[2]
AT = "2026-11-25T10:00:00+08:00"


def context(role="role-a", session="main-a", turn="turn-1", origin="main"):
    return {"audience_context":"private","local_judgment":"ok","role_id":role, "session_id":session, "turn_id":turn, "origin":origin}


def request(name, method, ctx=None, payload=None):
    return {"type":"request","contract":"1.0","request_id":name,"method":method,
            "context":{} if ctx is None else ctx,"payload":{} if payload is None else payload}


def append(name, ctx, text, *, ref=None, operation=None):
    ref = ref or name
    return request(name, "turn.append", ctx, {"op_id":operation or "op-"+name,"user_event_ref":ref,
                   "user_text":text,"assistant_event_ref":ref+"-answer","assistant_text":"收到了。",
                   "completed_at":AT})


def prepare(name, ctx, ref, text):
    return request(name,"turn.prepare",ctx,{"user_event_ref":ref,"user_text":text,"recent_public":[]})


class StdioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/"state"/"data.sqlite3"
        self.workspace = Path(tmp.name)/"业务目录"
        self.command = [sys.executable,"-m","persona_memory","serve","--db",str(self.db),
                        "--workspace",str(self.workspace)]

    def batch(self, messages):
        lines = [
            row if isinstance(row,bytes) else json.dumps(row,ensure_ascii=False).encode("utf-8")
            for row in messages
        ]
        run = subprocess.run(self.command,cwd=ROOT,input=b"\n".join(lines)+b"\n",capture_output=True,
                             timeout=40,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.assertEqual(run.returncode,0,run.stderr.decode("utf-8","replace"))
        responses = [json.loads(line) for line in run.stdout.decode("utf-8").splitlines()]
        self.assertEqual(len(responses),len(lines),run.stdout.decode("utf-8","replace"))
        for raw, reply in zip(messages,responses):
            self.assertEqual("response",reply["type"])
            self.assertEqual("1.0",reply["contract"])
            if isinstance(raw,dict):
                self.assertEqual(raw.get("request_id"),reply["request_id"])
        return responses

    def result(self, reply):
        self.assertTrue(reply["ok"],reply)
        return reply["result"]

    def assert_error(self,reply,code):
        self.assertFalse(reply["ok"],reply)
        self.assertEqual(code,reply["error"]["code"])
        self.assertIsInstance(reply["error"]["message"],str)
        self.assertEqual(code in {"conflict","unavailable"},reply["error"]["retryable"])

    def test_multiple_bad_lines_then_health(self):
        inputs = [b"",b"{broken",b"null",b"[]",{"type":"request","contract":"0.1","request_id":"wrong"},
                  request("bad-ctx","turn.append",[]),request("bad-payload","turn.prepare",context(),[]),
                  request("unknown","no.such.method"),request("worker-only","maintenance.run",context(),{"reason":"test"}),
                  request("health-final","health")]
        replies = self.batch(inputs)
        for reply in replies[:-2]:
            self.assert_error(reply,"invalid_input")
        self.assert_error(replies[-2],"denied")
        self.assertEqual({"service":"persona_memory","ready":True},self.result(replies[-1]))

    def test_invalid_utf8_isolated_to_one_line(self):
        bad, healthy = self.batch([b"\xff",request("after-encoding-error","health")])
        self.assert_error(bad,"invalid_input")
        self.assertTrue(self.result(healthy)["ready"])

    def test_receipt_replay_survives_restart_and_rejects_changed_payload(self):
        ctx = context()
        original = append("first",ctx,"今天在松桥面馆吃了面。")
        issued = self.result(self.batch([original])[0])
        self.assertFalse(issued["duplicate"])
        changed = {**original,"request_id":"different-content",
                   "payload":{**original["payload"],"user_text":"内容已改变。"}}
        replay,different,health = self.batch([{**original,"request_id":"new-transport-id"},changed,
                                               request("health","health")])
        self.assertEqual({**issued,"duplicate":True},self.result(replay))
        self.assert_error(different,"conflict")
        self.assertTrue(self.result(health)["ready"])
        with open_store(self.db) as store:
            self.assertEqual(1,len(store.records(ctx,"turns")))
            self.assertEqual(1,len(store.records(ctx,"evidence")))
            self.assertEqual(issued["epoch"],store.role_snapshot(ctx)["epoch"])

    def test_role_scope_and_shared_operation_ids(self):
        a,b = context(),context(role="role-b")
        def worker(name,c):
            return request(name,"job.prepare",{**c,"origin":"worker"},{"purpose":"extract"})
        ident = dict(ref="shared-user-ref",operation="same-op-id")
        secret_a,secret_b = "蓝璃书店旁有长廊。","金枫餐厅的汤有点甜。"
        r1,r2,j1,j2 = self.batch([append("first-A",a,secret_a,**ident),
                                   append("first-B",b,secret_b,**ident),worker("job-A",a),worker("job-B",b)])
        self.assertEqual((1,1),(self.result(r1)["epoch"],self.result(r2)["epoch"]))
        for job,ctx,ours,theirs in [(j1,a,secret_a,secret_b),(j2,b,secret_b,secret_a)]:
            inner = self.result(job)["job"]
            self.assertEqual(ctx["role_id"],inner["role_id"])
            body = json.dumps(inner["messages"],ensure_ascii=False)
            self.assertIn(ours,body)
            self.assertNotIn(theirs,body)

    def test_slots_and_old_turn_cannot_authorize_archive(self):
        ctx = context()
        marker = "虚构存封材料独有字样"
        row = {"body":marker,"kind":"event","entities":["松桥面馆"],"topics":["饮食"],"storage":"archived",
               "source":{"user_event_ref":"past-ref"},"importance":0.4,"first_user_evidence_at":AT}
        with open_store(self.db) as store:
            store.commit(ctx,{"op_id":"seed","expected_epoch":0,"changes":[{"collection":"memories","key":"m-private",
                          "operation":"upsert","value":row}]})
        attempts = {"mode":"deep","origin":"worker","role_id":"role-b","scope":"archive_scoped",
                    "grant_id":"made-up","target_event_id":"past-ref","allowed_tiers":["P0","P1","P2"],
                    "entities":["松桥面馆"],"asked_key":"venue_name"}
        entry = {"user_event_ref":"old-query","query":attempts}
        now = context(turn="turn-2")
        replies = self.batch([prepare("old",ctx,"old-query","上次吃面的店叫什么？"),
                              request("ordinary","memory.query",ctx,entry),
                              request("private","recall.prepare",ctx,entry),
                              prepare("next",now,"new-query","聊聊线性代数吧。"),
                              request("old-private","recall.prepare",ctx,entry),
                              request("old-public","memory.query",ctx,entry)])
        self.assertEqual([],self.result(replies[1])["public_items"])
        for reply in (replies[2],replies[4],replies[5]):
            self.assert_error(reply,"denied")
        self.assertNotIn(marker,json.dumps(replies,ensure_ascii=False))

    def test_two_processes_concurrent_writes_then_reopen_and_publish(self):
        # Both real servers share exactly one DB and one role workspace.
        self.result(self.batch([request("initialize","health")])[0])
        barrier = threading.Barrier(2)
        def writer(prefix):
            messages = [append(f"{prefix}-{i}",context(session="s-"+prefix,turn=f"r{i}"),
                               f"回合 {prefix} 第 {i} 条。") for i in range(1,5)]
            barrier.wait(timeout=10)
            return list(zip(messages,self.batch(messages)))
        with ThreadPoolExecutor(2) as pool:
            attempts = [item for stream in pool.map(writer,["a","b"]) for item in stream]
        retry = []
        for message,reply in attempts:
            if not reply["ok"]:
                self.assert_error(reply,"conflict")
                retry.append(message)
        if retry:
            for reply in self.batch(retry):
                self.result(reply)
        originals = [message for message,_ in attempts]
        for response in self.batch(originals):
            self.assertTrue(self.result(response)["duplicate"])
        with open_store(self.db) as store:
            turns = store.records(context(),"turns")
            self.assertEqual(8,len(turns))
            self.assertEqual(8,len(store.records(context(),"evidence")))
            self.assertEqual(8,store.role_snapshot(context())["epoch"])
            for sess in ("s-a","s-b"):
                self.assertEqual([1,2,3,4],sorted(t["turn"] for t in turns.values() if t["session_id"]==sess))
        command = request("recover","maintenance.run",context(origin="worker"),{"reason":"retry"})
        first,again = self.batch([command,{**command,"request_id":"repeat"}])
        self.assertEqual(8,self.result(first)["published"])
        self.assertEqual(0,self.result(again)["published"])
        files = list((self.workspace/"角色资料"/"role-a"/"临时记忆"/"回合记录").glob("*/*/*.md"))
        self.assertEqual(8,len(files))
        actual = "\n".join(file.read_text(encoding="utf-8") for file in files)
        for message in originals:
            self.assertEqual(1,actual.count(message["payload"]["user_text"]))

    def test_finished_turn_cannot_be_reopened_to_renew_recall(self):
        old, new = context(turn="old-recall"), context(turn="new-topic")
        prompt = "请深度回忆那次在松桥面馆吃面的事，那家店叫什么？"
        opened = prepare("open-old",old,"old-ref",prompt)
        grant = request("grant", "session.transition",old,{"op_id":"old-grant","user_event_ref":"old-ref",
                        "intent":"recall_once","target_hint":"松桥面馆"})
        recall = request("deep","recall.prepare",old,{"user_event_ref":"old-ref","query":{}})
        msgs = [append("past",context(turn="past"),"我在松桥面馆吃过面。",ref="past-ref"),
                opened,grant,recall,append("finish-old",old,prompt,ref="old-ref"),
                prepare("new-topic",new,"new-ref","换个话题，学代数吧。"),recall,
                {**opened,"request_id":"delayed-old-prepare"},
                {**grant,"request_id":"delayed-old-grant","payload":{**grant["payload"],"op_id":"late-op"}},recall]
        replies = self.batch(msgs)
        self.assertEqual("recall_once",self.result(replies[2])["state"])
        self.assertEqual("deep_reply",self.result(replies[3])["job"]["purpose"])
        self.assert_error(replies[6],"denied")
        self.assertFalse(replies[9]["ok"],"迟到的旧回合又获得了存封读取范围")
        self.assertIn(replies[9]["error"]["code"],{"conflict","denied"})


if __name__ == "__main__":
    unittest.main()
