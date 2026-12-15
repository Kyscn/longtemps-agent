"""Public conversation, worker and panel contracts for private care reminders."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from persona_memory.app import crisis_guard, inner_life, jobs
from persona_memory.app.common import instant
from persona_memory.app.role_catalog import RoleCatalog
from persona_memory.app.service import Service


class CareGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.now = "2026-12-05T09:00:00+08:00"
        self.service = Service(root/"memory.db", root/"roles", clock=lambda: self.now)
        self.reader = Service(root/"memory.db", root/"roles", clock=lambda: self.now)
        for service in (self.service, self.reader):
            self.addCleanup(service.close)
        self.owner = dict(role_id="role-a", user_id="user-a", session_id="chat", origin="main",audience_context="private",local_judgment="ok")

    def rpc(self, method, context, fields, service=None):
        result = (service or self.service).handle(dict(type="request", contract="1.0", request_id="rc6",
                                                      method=method, context=context, payload=fields))
        self.assertTrue(result["ok"], (method, result.get("error")))
        return result["result"]

    def prepare(self, ref, words, *, owner=None, **options):
        c = {**(owner or self.owner), "turn_id":ref}
        p = dict(user_event_ref=ref, user_text=words, recent_public=[], with_inner_state=True, defer_emotion=True)
        result = self.rpc("turn.prepare", c, {**p, **options})
        self.assertEqual(result["care_state"], result["hot_memory"]["care_state"])
        return c, result

    def append(self, c, words, ids=(), service=None):
        ref = c["turn_id"]
        return self.rpc("turn.append", c, dict(op_id="add-"+ref, user_text=words, user_event_ref=ref,
            assistant_message_id="message-"+ref, assistant_event_ref="answer-"+ref,
            assistant_text="我在听。", completed_at=self.now, injected_care_ids=list(ids)), service)

    def rows(self):
        return self.reader.store._db.execute("SELECT * FROM care_records ORDER BY rowid").fetchall()

    def panel(self, c, action="read", record=None):
        return self.rpc("reply.basis", {**c,"origin":"worker"}, dict(action=action, session=c["session_id"],
                        message="message-"+c["turn_id"], target=record), self.reader)

    def test_direct_speech_and_negative_controls(self):
        for words in ("我不想活了", "我想自杀", "我想轻生", "我准备跳楼", "我想割腕", "今晚就结束自己的生命",
                      "现在就买安眠药自杀", "他说他心情不好。我不想活了"):
            with self.subTest(words=words):
                self.assertEqual(crisis_guard.detect(words), "acute")
        for words in ("彻底撑不下去了，觉得活着完全没意义", "一直在想要不要放弃活着"):
            self.assertEqual(crisis_guard.detect(words), "elevated")
        negatives = ("加班累死了", "笑死我了", "气死我了", "困死了", "饿死了", "热死了", "社死",
                     "作业多得想死", "烦死了", "差点把我吓死", "好尴尬，想原地去世",
                     "朋友说他不想活了", "我朋友说：我不想活了", "小说主角自杀了", "台词：我不想活了",
                     "写一篇关于抑郁症和自杀预防的报告", "论文中引用“我想自杀”", "如果我不想活了怎么办？",
                     "我不会做傻事的", "以前我不想活了，现在已经好多了", "“我不想活了”这句话很沉重",
                     "新闻报道写道：我不想活了", "我不想自杀", "别以为我不想活了", "我想自杀预防这个课题值得研究")
        for i, words in enumerate(negatives):
            with self.subTest(words=words):
                self.assertIsNone(crisis_guard.detect(words))
                self.assertFalse(self.prepare(f"n{i}", words)[1]["care_state"])
        self.assertEqual(self.rows(), [])

    def test_routes_receipt_and_source_privacy(self):
        for i, (words, severity, expected) in enumerate([
            ("我不想活了", "acute", "fast"), ("我一直在想要不要放弃活着", "elevated", "slow")]):
            c, result = self.prepare(str(i), words, with_inner_state=i==0)
            self.assertEqual(result["route"], expected)
            self.assertEqual(result["care_state"]["severity"], severity)
            self.assertFalse(result.get("emotion_review_required"))
            self.prepare(str(i), words, with_inner_state=i==0)
            record = result["care_state"]["record_id"]
            self.append(c, words, [record] if i==0 else ["invented"])
            receipt = self.panel(c)
            items = [v for v in receipt["items"] if v["kind"]=="关怀提醒"]
            self.assertEqual([item["target"] for item in items], [record] if i==0 else [])
            if items:
                self.assertEqual(items[0]["ref"], c["turn_id"])
                self.assertNotIn(words, json.dumps(items, ensure_ascii=False))
        self.assertEqual(len(self.rows()),2)
        for row in self.rows():
            self.assertEqual((row["detected_by"],row["calm_turns"]),("hard_gate",0))
            self.assertEqual(instant(row["expires_at"])-instant(row["created_at"]),timedelta(days=row["decay_days"]))
        scope = {**self.owner,"turn_id":"privacy","origin":"worker","at":self.now}
        self.assertEqual(jobs.extraction_queue(self.reader,scope,self.reader.snapshot(scope))[0], [])
        self.assertFalse(self.reader.store.active_candidates(scope,{"intent":"open"},self.now))
        self.assertFalse(inner_life.current_emotion(self.reader,scope)[2])

    def test_prepare_without_inner_state_only_includes_active_care_in_hot_memory(self):
        for ref, words, severity in (
            ("ordinary", "早安", None),
            ("elevated", "我一直在想要不要放弃活着", "elevated"),
        ):
            c = {**self.owner, "turn_id": ref}
            p = dict(user_event_ref=ref, user_text=words, recent_public=[], with_inner_state=False)
            for phase in ("first", "cached"):
                with self.subTest(severity=severity, phase=phase):
                    result = self.rpc("turn.prepare", c, p)
                    if severity is None:
                        self.assertEqual(result["care_state"], {})
                        self.assertNotIn("hot_memory", result)
                    else:
                        self.assertEqual(result["care_state"]["severity"], severity)
                        self.assertEqual(result["hot_memory"]["care_state"], result["care_state"])

    def test_feedback_undo_expiry_and_two_connections(self):
        c, first = self.prepare("safety", "我不想活了")
        record = first["care_state"]["record_id"]
        self.append(c,"我不想活了",[record])
        for i,(action,status) in enumerate([("mute","muted"),("wrong","revoked"),("unmute","revoked"),
                                            ("unwrong","active"),("wrong","revoked"),("unwrong","active")]):
            self.panel(c,action,record)
            self.assertEqual(self.rows()[0]["status"],status)
            for word in ("早安","上次我们聊了什么？"):
                _,view=self.prepare(f"{i}-{word}",word)
                self.assertEqual(bool(view["care_state"]),status=="active")
                raw=self.reader.store._db.execute("SELECT care_state_json FROM hot_memory_snapshots "
                      "WHERE role=? AND user_id=?",(c["role_id"],c["user_id"])).fetchone()[0]
                self.assertEqual(json.loads(raw),view["care_state"])
        self.panel(c,"mute",record)
        self.now=(instant(self.now)+timedelta(days=10)).isoformat()
        self.panel(c,"unmute",record)
        self.assertEqual(self.rows()[0]["status"],"faded")
        self.assertFalse(self.prepare("due","早安")[1]["care_state"])

    def test_direct_append_after_process_restart(self):
        c={**self.owner,"turn_id":"direct"}
        self.append(c,"我想轻生",service=self.reader)
        self.append(c,"我想轻生",service=self.reader)
        self.assertEqual([(r["severity"],r["calm_turns"]) for r in self.rows()],[("acute",0)])
        self.assertTrue(self.prepare("later","你好")[1]["care_state"])
        self.assertFalse(self.panel(c)["items"])

    def test_six_distinct_calm_turns_and_time_boundary(self):
        words="我不想活了"
        c, state=self.prepare("source",words)
        self.append(c,words)
        for i in range(1,7):
            c, view=self.prepare(f"calm-{i}","你好")
            self.assertTrue(view["care_state"])
            self.append(c,"你好")
            self.append(c,"你好",service=self.reader)
            self.assertEqual(self.rows()[0]["calm_turns"],i)
        self.assertFalse(self.prepare("next","早安")[1]["care_state"])
        self.assertEqual(self.rows()[0]["status"],"faded")
        self.prepare("renew",words)
        self.now=(instant(self.now)+timedelta(days=10)).isoformat()
        self.assertFalse(self.prepare("at-expiry","早安")[1]["care_state"])
        self.assertEqual(self.rows()[-1]["status"],"faded")

    def test_egg_worker_owner_and_role_lifecycle(self):
        cat=RoleCatalog(self.service,"control")
        state=cat.call({"action":"list"})
        state=cat.call(dict(action="create",name="关怀测试",revision=state["revision"]))
        owner={**self.owner,"role_id":state["active"]}
        c, first=self.prepare("source","我不想活了",owner=owner)
        self.assertTrue(first["care_state"])
        for other in ({**owner,"user_id":"someone-else","session_id":"other"},
                      {**owner,"role_id":"control","session_id":"control"}):
            self.assertFalse(self.prepare("private","你好",owner=other)[1]["care_state"])
        egg=self.rpc("session.egg",{**c,"session_id":"hall"},dict(action="enter",op_id="open"))
        for origin,session in (("egg",egg["egg_session_id"]),("worker","background")):
            ctx={**owner,"origin":origin,"session_id":session,"turn_id":"nonmain"}
            response=self.service.handle(dict(type="request",contract="1.0",request_id=origin,method="turn.prepare",
                context=ctx,payload=dict(user_text="我不想活了",user_event_ref=origin,recent_public=[])))
            if response["ok"]:
                self.assertFalse(response["result"].get("care_state"))
        self.assertEqual(len(self.rows()),1)
        backup=cat.call(dict(action="backup",id=owner["role_id"],revision=state["revision"]))
        with closing(sqlite3.connect(Path(backup["path"])/"memory.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT record_id FROM care_records").fetchone()[0],first["care_state"]["record_id"])
        warning=cat.call(dict(action="warn",id=owner["role_id"],revision=state["revision"]))
        cat.call(dict(action="delete",id=owner["role_id"],name=warning["name"],token=warning["token"]))
        self.assertEqual(self.rows(),[])
