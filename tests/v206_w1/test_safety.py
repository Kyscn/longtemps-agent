import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"v205_w1"))
from _fixtures import Fixture, OPEN
from persona_memory.ledger.audience_privacy import restricts_utterance, audience_privacy
from persona_memory.app.role_catalog import RoleCatalog
from persona_memory.ledger import LedgerStore, RawSpanInput
from persona_memory.ledger.disclosure import ReadFrame


class Safety(Fixture):
    def test_clauses(self):
        for text in ("请你，保密一下，今晚出发","帮我，瞒着家里人","请你,保密一下"):
            self.assertTrue(restricts_utterance(text))
        for text in ("朋友说她有个秘密，先帮她保密","手册规定采购明细要保密",
                     "剧里的人说：“别告诉别人。”","别告诉我猜谜的结果","请你，朋友说她要保密"):
            self.assertFalse(restricts_utterance(text))

    def test_old_marker(self):
        self.put("original","没有直接请求。")
        def marker():
            return dict(decision_id=1,permission_version=1,role="r",action_type="SILENT_SCOPE",
                target_turn_id="original",created_at=self.now,target_event_id=None,reason_text=None,
                op_id="privacy:"+hashlib.sha256(b"original").hexdigest(),
                scope_rule=json.dumps(dict(v=2,op="turn_privacy",sticky=True,restricted=True,causes=["inherited"])))
        bad=marker()
        bad["scope_rule"]=bad["scope_rule"].replace("true","false")
        with self.assertRaises(ValueError): self.ledger.replay_governance_after_restore("r",[bad])
        self.ledger.replay_governance_after_restore("r",[marker()])
        self.reopen()
        self.put("new","没有直接请求的下文。")
        with self.ledger._transaction() as db:
            view=audience_privacy(db,"r",self.now)
            self.assertEqual(view.turns,{"original"})
            self.assertEqual(view.restricted_sessions,{"s"})
        self.sync()
        self.assertEqual(self.calls,["没有直接请求的下文。"])

    def test_derived(self):
        s=self.service()
        body=dict(text="收到。",speaker="assistant",turn_id="t/assistant",parent_turn_id="t",op_id="reply")
        self.assertFalse(self.rpc(s,"ledger.ingest_turn",body)["ok"])
        self.assertTrue(self.rpc(s,"ledger.ingest_turn",dict(text="请保密。",op_id="parent"))["ok"])
        self.assertFalse(self.rpc(s,"ledger.ingest_turn",body,session_id="elsewhere")["ok"])
        self.assertTrue(self.rpc(s,"ledger.ingest_turn",body)["ok"])
        log=self.ledger.governance_log("r")
        self.assertEqual(json.loads(log[-1]["scope_rule"])["causes"],["derived"])
        self.sync()
        self.empty_index()

    def test_worker_and_credentials(self):
        s=self.service()
        with patch.object(s.embedding,"request",side_effect=AssertionError) as send:
            for method,payload in (("job.prepare",dict(purpose="extract")),("job.status",{}),
                    ("embedding.prewarm",{}),("embedding.backfill",{}),("embedding.sync",dict(model_space=[])),
                    ("maintenance.run",dict(reason="auto")),("emotion.refresh",{}),("project.backfill",dict(sessions=[])),
                    ("reply.basis",dict(session="s",message="m")),("lab.preview",{})):
                result=self.rpc(s,method,payload,origin="worker",local_judgment=None)
                self.assertEqual(result["error"]["code"],"denied",method)
            self.assertEqual(self.rpc(s,"ledger.sync_index",{},origin="worker",audience_context=None)
                             ["result"]["retrieval_status"],"POLICY_BLOCKED")
            secret="sk-"+"a"*24
            self.assertTrue(self.rpc(s,"ledger.privacy",dict(text=secret))["result"]["no_capture"])
            self.assertFalse(self.rpc(s,"ledger.ingest_turn",dict(text=secret,op_id="skip"))["result"]["recorded"])
            self.assertFalse(self.rpc(s,"ledger.privacy",dict(text="看看 .env"),turn_id="b")["result"]["locked"])
            send.assert_not_called()

    def test_erase_retry(self):
        s=self.service()
        self.assertEqual(s.store._db.execute("PRAGMA secure_delete").fetchone()[0],1)
        self.put("a","青铜匣在顶层。")
        payload=dict(entity_key="青铜匣",op_id="forget",mode="tombstone")
        with patch("persona_memory.store.source_erasure.cleanup",side_effect=OSError):
            self.assertFalse(self.rpc(s,"ledger.forget_entity",payload)["ok"])
        db=s.store._db
        body=lambda:json.loads(db.execute("select receipt from operations where op_id='forget'").fetchone()[0])
        self.assertTrue(body()["in_progress"])
        self.assertFalse(db.execute("select 1 from v2_raw_spans").fetchone())
        answer=self.rpc(s,"ledger.forget_entity",payload)
        self.assertTrue(answer["ok"],answer)
        self.assertEqual(answer["result"]["affected_turns"],1)
        self.assertEqual(answer,self.rpc(s,"ledger.forget_entity",payload))
        self.assertNotIn("in_progress",body())
        self.assertNotIn("青铜匣".encode(),self.path.read_bytes())

    def test_reader_blocks_and_other_role_survives(self):
        self.ledger.close()
        s=self.service()
        cat=RoleCatalog(s,"r")
        catalog=cat.call(dict(action="create",revision=cat.call(dict(action="list"))["revision"],name="临时"))
        other=catalog["active"]
        ledger=LedgerStore.from_store(s.store)
        keep="keptDocumentABCDE"
        gone="privateDeletedXYZ"
        for role,body in (("r",keep),(other,gone)):
            ledger.ingest_span(role,RawSpanInput("a","s",body,self.now,"a"),**OPEN)
            ledger.sync_index(role,self.encode,model_space="fixture")
            with s.store._transaction(True) as db:
                for table in ("active_fts","archive_fts"):
                    db.execute(f"insert into {table} values (?,?,?)",(role,"key",body))
            path=s.workspace/"程序数据"/role/"文件发布"/"test.md"
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(body)
        warn=cat.call(dict(action="warn",id=other,revision=catalog["revision"]))
        delete=dict(action="delete",id=other,token=warn["token"],name=warn["name"])
        db=s.store._db
        reader=sqlite3.connect(self.path)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM pm_characters").fetchall()
            with self.assertRaises((OSError,sqlite3.OperationalError,RuntimeError)):
                cat.call(delete)
            self.assertEqual(db.execute("select state from pm_characters where id=?",(other,)).fetchone()[0],"deleting")
            self.assertFalse(db.execute("select 1 from pm_role_deleted").fetchone())
        finally:
            reader.close()
        self.assertEqual(cat.call(delete),cat.call(delete))
        self.assertTrue(db.execute("select 1 from pm_role_deleted").fetchone())
        self.assertEqual(db.execute("pragma integrity_check").fetchone()[0],"ok")
        for table in ("active_fts","archive_fts"):
            self.assertEqual(db.execute(f"select role from {table} where {table} match ?",(keep,)).fetchone()[0],"r")
            for blob, in db.execute(f"select block from {table}_data"):
                self.assertNotIn(gone.lower().encode(),blob)
        with ledger.ledger_index.connection() as conn:
            self.assertEqual([x[0] for x in conn.execute("select role from span_vectors")],["r"])
        self.assertEqual((s.workspace/"程序数据"/"r"/"文件发布"/"test.md").read_text(),keep)
        for path in self.path.parent.rglob("*"):
            if path.is_file():
                for codec in ("utf8","utf-16-le"):
                    self.assertNotIn(gone.encode(codec),path.read_bytes(),path.name)

    def test_managed_fail_closed_and_commit_fence(self):
        import os
        from persona_memory.app.runtime_authority import bind, _key, RuntimeDenied
        path=self.path.parent/"policy.json"
        ticket=dict(runtime_id="boot",global_generation=1,role_generation=0,session_generation=0,turn_generation=0)
        doc=dict(runtime_id="boot",global_generation=1,privacyMode=False,enabled=True,
                 roles={_key("r"):dict(role_generation=0,localOnlyMode=False,autoConsolidate=True)},
                 sessions={},turns={})
        context=dict(**OPEN,role_id="r",session_id="s",turn_id="t",runtime=ticket)
        with patch.dict(os.environ,LONGTEMPS_AUTH_FILE=str(path),LONGTEMPS_RUNTIME="boot"):
            s=self.service()
            def call():
                return self.rpc(s,"job.status",dict(standalone=True),runtime=ticket,origin="worker")
            self.assertEqual(call()["error"]["code"],"denied")
            path.write_text("{")
            self.assertEqual(call()["error"]["code"],"denied")
            path.write_text(json.dumps(doc))
            self.assertTrue(call()["ok"])
            with self.assertRaises(RuntimeDenied):
                with bind(context,"turn.append"),s.store._transaction(True) as db:
                    db.execute("INSERT INTO roles(role) VALUES ('temporary')")
                    doc["global_generation"]+=1
                    path.write_text(json.dumps(doc))
            self.assertIsNone(s.store._db.execute("select 1 from roles where role='temporary'").fetchone())
            self.assertEqual(call()["error"]["code"],"denied")
            ticket["global_generation"]+=1
            self.assertTrue(call()["ok"])
            doc["runtime_id"]="new-boot"
            path.write_text(json.dumps(doc))
            self.assertEqual(call()["error"]["code"],"denied")

    def test_direct_compatibility_and_rpc_boundary(self):
        self.put("plain","小茶壶在橱柜里。")
        with self.ledger._transaction() as db:
            self.assertFalse(ReadFrame(db,"r",self.now,self.now).authorized_spans())
            self.assertEqual([r.turn_id for r in ReadFrame(db,"r",self.now,self.now,
                audience_context="private").authorized_spans()],["plain"])
        s=self.service()
        ctx=dict(role_id="r",session_id="s",turn_id="t",origin="worker",audience_context="private")
        request=dict(type="request",contract="1.0",request_id="incomplete",method="job.status",context=ctx,payload=OPEN)
        self.assertEqual(s.handle(request)["error"]["code"],"denied")
