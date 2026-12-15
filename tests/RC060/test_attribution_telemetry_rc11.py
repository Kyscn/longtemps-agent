"""Exercise correction ownership and role-level counters through the same RPC as the host."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest

from persona_memory.app import hot_memory, reply_basis
from persona_memory.app.common import change
from persona_memory.app.role_catalog import RoleCatalog
from persona_memory.app.service import Service


class AttributionTelemetryTests(unittest.TestCase):
    now = "2026-12-06T09:01:00+08:00"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.service = Service(root/"db",root/"roles",clock=lambda:self.now)
        self.peer = Service(root/"db", root/"roles",clock=lambda:self.now)
        self.addCleanup(self.peer.close)
        self.addCleanup(self.service.close)
        self.ctx = dict(role_id="r",user_id="u",session_id="s",turn_id="t",origin="main",audience_context="private",local_judgment="ok")
        self.worker = {**self.ctx,"origin":"worker"}
        self.index = 0

    def rpc(self, name, ctx, payload, service=None, ok=True):
        r=(service or self.service).handle(dict(type="request",contract="1.0",request_id="rc11",
                                               method=name,context=ctx,payload=payload))
        self.assertEqual(r["ok"],ok,r)
        return r.get("result",r.get("error"))

    def append(self, user, answer, sent=()):
        self.index+=1
        ref=str(self.index)
        c={**self.ctx,"turn_id":ref}
        self.rpc("turn.prepare",c,dict(user_event_ref=ref,user_text=user,recent_public=[],
                                      with_inner_state=True,defer_emotion=True))
        result=self.rpc("turn.append",c,dict(op_id="append-"+ref,user_event_ref=ref,user_text=user,
                 assistant_text=answer,assistant_event_ref="a"+ref,assistant_message_id="m"+ref,
                 injected_hot_ids=list(sent),completed_at=self.now))
        return result["turn_ref"],"m"+ref

    def seed(self):
        body="我把折尺放在蓝色布袋里。"
        self.append(body,"好。")
        source={**self.ctx,"ref":"1","user_event_ref":"1","speaker":"user"}
        self.save("memories","ruler",dict(kind="fact",body=body,source=source,source_user="u",
             evidence_refs=["1"],entities=["折尺"],topics=[],attributes=[],importance=.6,first_user_evidence_at=self.now,trait_matches={}))
        hot_memory.refresh_snapshot(self.service,{**self.worker,"at":self.now})
        key,mid=self.append("早安","你把折尺放在蓝色布袋里。",["ruler"])
        row=self.service.store.records(self.ctx,"turns")[key]
        self.assertTrue(any(i["target"]=="ruler" for i in row["memory_basis"]))
        return key,mid

    def save(self, table, key, value):
        s=self.service.store
        epoch=s.current_epoch(self.ctx)
        s.commit({**self.ctx,"at":self.now},dict(op_id="seed-"+str(epoch),expected_epoch=epoch,
                                              changes=[change(table,key,value)]))

    def basis(self, message, action, **p):
        return self.rpc("reply.basis",self.worker,dict(session="s",message=message,action=action,**p))

    def counters(self):
        return self.rpc("job.status",self.worker,{})["telemetry"]

    def test_panel_faithful_card_is_corrected_once_and_undo_restores(self):
        _,msg=self.seed()
        self.assertEqual(self.basis(msg,"read")["attribution"],"memory_fault")
        self.assertEqual(self.basis(msg,"wrong")["attribution"],"memory_fault")
        self.assertTrue(self.basis(msg,"wrong")["items"][0]["wrong"])
        self.assertEqual(self.counters()["user_correction_memory_fault"],1)
        self.assertFalse(self.basis(msg,"unwrong")["items"][0]["wrong"])

    def test_panel_contradiction_or_no_card_cannot_penalize_innocent_memory(self):
        key,msg=self.seed()
        row=self.service.store.records(self.ctx,"turns")[key]
        self.save("turns",key,{**row,"assistant_text":"你把折尺放在绿色木盒里。"})
        v=self.basis(msg,"wrong",target="ruler")
        self.assertEqual(v["attribution"],"model_fault")
        self.assertFalse(v["items"][0]["wrong"])
        _,msg=self.append("我爱吃什么？","你亲口说过喜欢甜玉米。")
        self.assertEqual(self.basis(msg,"wrong")["attribution"],"model_fault")
        self.assertEqual(self.counters()["user_correction_model_fault"],2)

    def test_explicit_next_turn_correction_and_scope(self):
        self.seed()
        self.append("你记错了","谢谢你提醒我。")
        self.assertEqual(self.counters()["user_correction_memory_fault"],1)
        _,msg=self.append("还记得吗？","你上次说过喜欢编花环。")
        self.append("我没说过这个","我明白了。")
        self.assertEqual(self.counters()["user_correction_model_fault"],1)
        self.append("你是不是记错了？","我再想想。")
        self.append("如果你记错了，我会告诉你。","嗯。")
        self.assertEqual(self.counters()["user_correction_model_fault"],1)
        for s in ["你搞混了","不是这样","不对，我从没去过"]:self.assertTrue(reply_basis.correction_signal(s))

    def test_both_connections_count_without_epoch_or_free_text(self):
        epoch=self.service.store.current_epoch(self.ctx)
        def add(i):
            return self.rpc("telemetry.record",self.ctx,{"metric_key":"guard_turns","delta":2},
                            self.peer if i%2 else self.service)
        with ThreadPoolExecutor(4) as pool:list(pool.map(add,range(20)))
        for p in [dict(metric_key="raw"),dict(metric_key="guard_turns",text="禁止写入的原文"),
                  *[dict(metric_key="audit_hits",delta=d) for d in [0,-1,False,1.5,101]]]:
            self.rpc("telemetry.record",self.ctx,p,ok=False)
        for key in ["audit_hits","yellow_retries","red_cards"]:
            self.rpc("telemetry.record",self.ctx,{"metric_key":key,"delta":2})
        self.rpc("telemetry.record",self.ctx,{"metric_key":"yellow_retry_success"})
        v=self.counters()
        self.assertEqual((v["guard_turns"],v["audit_hit_rate"],v["yellow_retry_success_rate"],
                          v["red_card_rate"],v["quarantined_backlog"]),(40,.05,.5,.05,0))
        self.assertEqual(epoch,self.service.store.current_epoch(self.ctx))
        with self.service.store._transaction() as db:
            self.assertEqual([r[1] for r in db.execute("PRAGMA table_info(runtime_telemetry)")],
                             ["role","metric_key","count","updated_at"])
            self.assertEqual(db.execute("SELECT count(*) FROM runtime_telemetry").fetchone()[0],5)

    def test_retired_role_telemetry_fence(self):
        catalog=RoleCatalog(self.service,"r")
        state=catalog.call({"action":"list"})
        state=catalog.call(dict(action="create",name="测试角色",revision=state["revision"]))
        rid=state["active"]
        self.rpc("telemetry.record",{**self.ctx,"role_id":rid},{"metric_key":"guard_turns"})
        backup=Path(catalog.call(dict(action="backup",id=rid,revision=state["revision"]))["path"])/"memory.sqlite3"
        from contextlib import closing
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("SELECT role,count FROM runtime_telemetry").fetchall(),[(rid,1)])
        warning=catalog.call(dict(action="warn",id=rid,revision=state["revision"]))
        catalog.call(dict(action="delete",id=rid,name=warning["name"],token=warning["token"]))
        with self.service.store._transaction(True) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM runtime_telemetry WHERE role=?",(rid,)).fetchone())
            with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                db.execute("INSERT INTO runtime_telemetry VALUES(?,?,?,?)",(rid,"guard_turns",1,self.now))
