import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.common import change
from persona_memory.app.service import Service
from persona_memory.retrieval.local_embedding import DIM, MODEL, LocalEmbedding, QUERY_INSTRUCTION


ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-12-04T10:00:00+08:00"
WORKER = dict(role_id="role-a",session_id="jobs",turn_id="jobs-1",origin="worker",at=NOW,audience_context="private",local_judgment="ok")
MAIN = {**WORKER,"session_id":"chat","origin":"main"}
WORD = "蓝色文件夹"


def envelope(method, ctx, payload):
    return dict(type="request",contract="1.0",request_id="channel-test",method=method,context=ctx,payload=payload)


def call(service,method,ctx,payload):
    response = service.handle(envelope(method,ctx,payload))
    if not response["ok"]:
        raise AssertionError((method,response["error"]["code"]))
    return response["result"]


def mock_model(path,body=None,timeout=1):
    if path=="/api/tags":
        return {"models":[{"name":MODEL,"digest":"fixture"}]}
    if path!="/api/embed" or body["keep_alive"]!="30m":
        raise AssertionError(path)
    return {"embeddings":[[1.]+[0.]*(DIM-1) for _ in body["input"]]}


def seed(service, count):
    batch=[]
    for i in range(count):
        ref=f"inventory-{i}"
        body=f"{WORD}{i}放在书架上。"
        c={**MAIN,"session_id":"inventory","turn_id":ref}
        turn=call(service,"turn.append",c,dict(op_id=ref,user_event_ref=ref,user_text=body,
                  assistant_event_ref=ref+"-reply",assistant_text="收到。",completed_at=NOW))
        source=dict(session_id=c["session_id"],ref=ref,user_event_ref=ref,turn_ref=turn["turn_ref"],
                    origin="main",speaker="user",user_id="local-user")
        batch.append(change("memories",str(i),dict(kind="fact",body=body,source_user="local-user",
                     source=source,evidence_refs=[ref],first_user_evidence_at=NOW,importance=.6,
                     entities=[WORD],topics=[],trait_matches={},attributes=[])))
    service.store.commit(WORKER,{"op_id":"seed","expected_epoch":service.store.current_epoch(WORKER),"changes":batch})


def wait_file(path, seconds=20):
    end=time.monotonic()+seconds
    while not path.exists():
        if time.monotonic()>end:
            raise TimeoutError(path.name)
        time.sleep(.005)


def exercise_channel(directory,side):
    # Only vector inference is deterministic. Each child owns its actual Service,
    # SQLite connection and RPC dispatcher. The handshake forces live overlap.
    os.environ["PERSONA_MEMORY_ONLINE_QUERY_ONLY"]="1" if side=="fg" else "0"
    with Service(directory/"memory.db",directory/"roles",clock=lambda:NOW) as svc:
        calls=[];timings=[];event_ms=[];visible_vectors=[]
        begin_event=svc.store.begin_event
        def measured_event(*args,**kwargs):
            start=time.perf_counter()
            try:return begin_event(*args,**kwargs)
            finally:event_ms.append(round((time.perf_counter()-start)*1000,3))
        svc.store.begin_event=measured_event
        def model(path,body=None,timeout=1):
            if path=="/api/embed":
                assert not svc.store._db.in_transaction
                calls.append(len(body["input"]))
                if side=="bg":
                    batch=len(calls)
                    if batch in (1,2,7):
                        (directory/f"encoding-{batch}").touch()
                        wait_file(directory/f"foreground-{batch}")
                    time.sleep(.025)
            return mock_model(path,body,timeout)
        svc.embedding.request=model
        if side=="bg":
            result=call(svc,"embedding.backfill",WORKER,{"batch_size":8})
            assert result=={"saved":96,"remaining":0,"provider":"ollama"},result
            (directory/"backfill-finished").touch()
        else:
            for i in range(24):
                # Observe an empty cache, one committed batch and six committed
                # batches before releasing the concurrently encoding worker.
                checkpoint={0:1,1:2,12:7}.get(i)
                if checkpoint:wait_file(directory/f"encoding-{checkpoint}")
                ctx={**MAIN,"turn_id":str(i)};ref="msg-"+str(i)
                visible_vectors.append(svc.store._db.execute("SELECT count(*) FROM memory_vectors").fetchone()[0])
                start=time.perf_counter()
                call(svc,"turn.prepare",ctx,dict(user_event_ref=ref,user_text="上次蓝色文件夹是怎么回事来着？",recent_public=[]))
                mid=time.perf_counter()
                call(svc,"memory.query",ctx,dict(user_event_ref=ref,query={"intent":"open","entities":[WORD]}))
                timings.append([round((mid-start)*1000,3),round((time.perf_counter()-mid)*1000,3)])
                if checkpoint:
                    assert not (directory/"backfill-finished").exists()
                    (directory/f"foreground-{checkpoint}").touch()
            result={"rounds":24,"all_embed_calls_query_only":all(n==1 for n in calls)}
        print(json.dumps(dict(pid=os.getpid(),side=side,result=result,batches=calls,timings_ms=timings,
              begin_event_ms=event_ms,visible_vectors=visible_vectors,
              busy_timeout_ms=svc.store._db.execute("PRAGMA busy_timeout").fetchone()[0],
              journal_mode=svc.store._db.execute("PRAGMA journal_mode").fetchone()[0])))


class DualChannelTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)
        self.s=Service(self.dir/"memory.db",self.dir/"roles",clock=lambda:NOW)
        self.addCleanup(self.s.close)

    def test_worker_only_prewarm_and_backfill_validation(self):
        e=self.s.embedding
        e.retry_at=time.monotonic()+50
        with patch.object(e,"request",side_effect=mock_model) as req:
            result=call(self.s,"embedding.prewarm",WORKER,{})
            self.assertTrue(result["ready"])
            self.assertEqual(result["model_space"],list(e.space()))
            self.assertEqual((e.retry_at,result["provider"]),(0,"ollama"))
            self.assertGreaterEqual(result["elapsed_ms"],0)
            self.assertEqual(req.call_args_list[0].kwargs["timeout"],2)
            self.assertEqual(req.call_args_list[1].args[1],{"model":MODEL,"input":["预热"],"keep_alive":"30m"})
        for failure in (ConnectionRefusedError(),{"models":[]},{"embeddings":[[float("nan")]*DIM]}):
            def fail(path,body=None,timeout=1):
                if isinstance(failure,Exception):raise failure
                return mock_model(path,body,timeout) if path=="/api/tags" and "embeddings" in failure else failure
            with patch.object(e,"request",side_effect=fail):
                result=call(self.s,"embedding.prewarm",WORKER,{})
                self.assertEqual((result["ready"],result["provider"],result["model_space"]),(False,"unavailable",None))
                self.assertGreater(e.retry_at,time.monotonic())
        for method in ("embedding.prewarm","embedding.backfill"):
            self.assertEqual(self.s.handle(envelope(method,MAIN,{}))["error"]["code"],"denied")
        for payload in ({"batch_size":0},{"batch_size":17},{"batch_size":True},{"max_docs":-1},{"max_docs":1.5}):
            self.assertEqual(self.s.handle(envelope("embedding.backfill",WORKER,payload))["error"]["code"],"invalid_input")

    def test_frontend_encodes_only_query_reads_cache_and_defers_misses(self):
        self.assertFalse(LocalEmbedding().online_query_only)
        with patch.dict(os.environ,PERSONA_MEMORY_ONLINE_QUERY_ONLY=" YES "), Service(":memory:",self.dir/"env") as foreground:
            self.assertTrue(foreground.embedding.online_query_only)
        seed(self.s,3)
        store=self.s.store;e=LocalEmbedding(online_query_only=True)
        rows=[{"memory":v} for v in store.records(WORKER,"memories").values()]
        with patch.object(e,"request",side_effect=mock_model) as http, patch.object(e,"_save_batch",side_effect=AssertionError):
            empty,diag=e.similarities(store,"role-a",WORD,[])
            self.assertEqual((empty,diag["provider"],diag["query_only"],diag["deferred_backfill"]),({},"character-ngrams",True,0))
            http.assert_not_called()
            _,diag=e.similarities(store,"role-a",WORD,rows)
            self.assertEqual((diag["provider"],diag["query_only"],diag["deferred_backfill"]),("character-ngrams",True,3))
            self.assertFalse(any(c.args[0]=="/api/embed" for c in http.call_args_list))
            with patch.object(self.s.embedding,"request",side_effect=mock_model):
                self.assertEqual(call(self.s,"embedding.backfill",WORKER,{"max_docs":0})["remaining"],3)
                self.assertEqual(call(self.s,"embedding.backfill",WORKER,{"max_docs":1}),{"saved":1,"remaining":2,"provider":"ollama"})
            http.reset_mock();before=store._db.total_changes
            scores,diag=e.similarities(store,"role-a",WORD,rows)
            self.assertEqual(store._db.total_changes,before)
            self.assertEqual((diag["hits"],diag["misses"],diag["query_only"],diag["deferred_backfill"]),(1,2,True,2))
            self.assertEqual(sorted(scores.values()),[0.,0.,1.])
            self.assertEqual(http.call_count,1)
            path,body,budget=http.call_args.args
            self.assertEqual((path,body["input"],body["keep_alive"]),("/api/embed",[QUERY_INSTRUCTION+WORD],"30m"))
            self.assertEqual(budget,3.5)
            http.side_effect=TimeoutError()
            _,fallback=e.similarities(store,"role-a",WORD,rows)
            self.assertEqual((fallback["provider"],fallback["deferred_backfill"]),("character-ngrams",2))
            self.assertEqual(store._db.total_changes,before)

    def test_real_processes_share_wal_and_yield_to_foreground(self):
        seed(self.s,96)
        children=[]
        env={**os.environ,"PYTHONPATH":str(ROOT),"PYTHONDONTWRITEBYTECODE":"1"}
        try:
            for side in ("bg","fg"):
                children.append(subprocess.Popen([sys.executable,"-B","-X","utf8",__file__,side,str(self.dir)],
                                cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE))
            stats=[];outcomes=[]
            for child in children:
                out,err=child.communicate(timeout=60)
                outcomes.append((child.returncode,err.decode("utf8","replace")))
                if out.strip():stats.append(json.loads(out))
            self.assertEqual([code for code,_ in outcomes],[0,0],outcomes)
            for _,err in outcomes:self.assertNotRegex(err.lower(),r"sqlite_busy|database is locked")
        finally:
            for child in children:
                if child.poll() is None:child.kill()
                child.wait()
        bg,fg=stats
        self.assertNotEqual(bg["pid"],fg["pid"])
        self.assertTrue(all(x["journal_mode"]=="wal" and x["busy_timeout_ms"]==15000 for x in stats))
        self.assertEqual(bg["batches"],[8]*12);self.assertTrue(fg["result"]["all_embed_calls_query_only"])
        self.assertEqual([fg["visible_vectors"][i] for i in (0,1,12)],[0,8,48])
        self.assertTrue(fg["batches"])
        self.assertEqual(len(fg["begin_event_ms"]),24)
        self.assertEqual(self.s.store._db.execute("SELECT count(*) FROM memory_vectors").fetchone()[0],96)
        self.assertEqual(self.s.store._db.execute("SELECT count(*) FROM host_events WHERE delivery_status='pending'").fetchone()[0],24)
        print("DUAL_WAL "+json.dumps({"bg":bg,"fg":fg,"sqlite_busy_errors":0,"rpc_errors":0}))

    def test_catalog_in_other_process_denies_retiring_and_deleted_role(self):
        admin=lambda **p:call(self.s,"role.manage",WORKER,p)
        state=admin(action="create",name="将删除",revision=admin(action="list")["revision"])
        role=state["active"];warn=admin(action="warn",id=role,revision=state["revision"])
        delete=dict(action="delete",id=role,name=warn["name"],token=warn["token"])
        args=[sys.executable,"-B","-m","persona_memory","serve","--db",str(self.dir/"memory.db"),"--workspace",str(self.dir/"roles")]
        with subprocess.Popen(args,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,encoding="utf8") as child:
            try:
                def ask(method,payload):
                    child.stdin.write(json.dumps(envelope(method,{**WORKER,"role_id":role},payload))+"\n")
                    child.stdin.flush()
                    return json.loads(child.stdout.readline())
                self.assertTrue(ask("job.status",{})["ok"])
                with patch("persona_memory.app.role_catalog.shutil.rmtree",side_effect=PermissionError), self.assertLogs(level="ERROR"):
                    self.assertFalse(self.s.handle(envelope("role.manage",WORKER,delete))["ok"])
                for state_name in ("deleting","deleted"):
                    self.assertEqual(self.s.store._db.execute("SELECT state FROM pm_characters WHERE id=?",(role,)).fetchone()[0],state_name)
                    for method,payload in (("job.status",{}),("maintenance.run",{"reason":"auto"}),("embedding.backfill",{})):
                        self.assertEqual(ask(method,payload)["error"]["code"],"denied")
                    if state_name=="deleting":admin(**delete)
            finally:
                child.stdin.close()
                child.wait(timeout=10)

    def test_background_annotation_uses_only_foreground_captured_ids(self):
        raw="这是一份蓝色文件夹清单。".encode()
        digest=hashlib.sha256(raw).hexdigest()
        name="清单.txt";ref="original"
        home=self.dir/"dsh";file=home/"attachments/v1/files"/digest[:2]/digest/name
        file.parent.mkdir(parents=True);file.write_bytes(raw)
        block={"type":"file","attachment":{"attachmentId":"sha256:"+digest,"bytes":len(raw),"name":name}}
        with patch.dict(os.environ,DSH_HOME=str(home)), Service(self.dir/"memory.db",self.dir/"roles") as bg:
            call(self.s,"turn.prepare",MAIN,dict(user_event_ref=ref,user_text="附件",attachment_refs=[block],recent_public=[]))
            mid=call(self.s,"attachment.capture",MAIN,{"user_event_ref":ref,"index":0})["memory_id"]
            note=dict(user_event_ref=ref,index=0,basis="文件文字摘录",note="蓝色文件夹",captured_ids=[mid])
            for ctx,fields in (({**MAIN,"user_id":"wrong"},{}),(MAIN,{"captured_ids":["other"]})):
                self.assertEqual(bg.handle(envelope("attachment.annotate",ctx,{**note,**fields}))["error"]["code"],"denied")
            self.assertTrue(call(bg,"attachment.annotate",MAIN,note)["changed"])
            call(self.s,"turn.prepare",{**MAIN,"turn_id":"later"},dict(user_event_ref="later",user_text="好",recent_public=[]))
            self.assertEqual(bg.handle(envelope("attachment.annotate",MAIN,note))["error"]["code"],"denied")


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1] in ("fg","bg"):
        exercise_channel(Path(sys.argv[2]),sys.argv[1])
    else:
        unittest.main()
