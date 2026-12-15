import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.demo import Story, context, creation
from persona_memory.consolidation.fields import validate_fields
from persona_memory.retrieval.local_embedding import LocalEmbedding, MODEL, DIM
from test_dual_channel_and_prewarm import Service, WORKER, MAIN, NOW, seed, mock_model, call


class ConsolidationEmbedding(unittest.TestCase):
    def service(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        return self.enterContext(Service(root/"memory.db", root/"roles", clock=lambda:NOW))

    def test_entities_follow_referenced_speech_and_old_target(self):
        text = "我今天和 Robin 参观了青枫书馆。"
        proposal = creation("u",text,"fact",text,[])
        fields = proposal["fields"]
        for action, entity, previous, allowed in (
                ("create"," 青枫书馆 ",None,True), ("create","robin",None,True),
                ("create","虚构人物",None,False), ("create","旧地址",{"entities":["旧地址"]},False),
                ("merge","旧地址",{"entities":["旧地址"]},True),
                ("correct","旧门牌",{"body":"旧门牌在柜里。"},True)):
            with self.subTest(action=action,entity=entity):
                def verify():
                    return validate_fields({**fields,"entities":[entity]},quotes={"u":[text]},
                        source_texts={"u":text,"unused":"虚构人物"},policy={},action=action,previous=previous)
                if allowed:
                    self.assertTrue(verify()["entities"])
                else:
                    with self.assertRaisesRegex(ValueError,"entities"):verify()

    def test_cached_identity_partial_batches_and_offline_status(self):
        svc=self.service()
        seed(svc,16)
        emb=svc.embedding
        with patch.object(emb,"request",side_effect=mock_model):
            self.assertTrue(emb.prewarm()["ready"])
        old=emb.identity
        emb.refresh_at=0
        with patch.object(emb,"request",side_effect=TimeoutError()):
            self.assertEqual(emb.space(),old)
            self.assertEqual(emb.fallback_count,0)
        calls=[]
        def transport(path,body=None,timeout=1):
            calls.append((len(body["input"]),timeout))
            if len(calls)==3:raise TimeoutError("private-request-data")
            return mock_model(path,body,timeout)
        rows=[{"memory":m} for m in svc.store.records(WORKER,"memories").values()]
        with patch.object(emb,"request",side_effect=transport):
            scores,diag=emb.similarities(svc.store,"role-a","文件夹",rows)
        with patch.object(emb,"request",side_effect=AssertionError("status opened network")):
            status=call(svc,"job.status",WORKER,{})
        self.assertEqual([n for n,_ in calls],[1,8,8])
        self.assertEqual(calls[0][1],5)
        self.assertEqual((diag["provider"],diag["partial_missing"],sum(v>0 for v in scores.values())),("ollama",8,8))
        self.assertEqual(status["embedding"]["missing_vectors"],8)
        self.assertEqual(status["embedding"]["last_error_code"],"TimeoutError")
        self.assertNotIn("private-request-data",json.dumps(status))
        self.assertEqual((status["embedding"]["fallback_count"],status["health_level"]),(0,"degraded"))
        print("RC10_PARTIAL",json.dumps({"batches":[n for n,_ in calls],"diag":diag,"health":status["embedding"]}))

    def test_progressive_cooldown_and_recovery(self):
        emb=LocalEmbedding()
        with patch("time.monotonic",return_value=100),patch.object(emb,"request",side_effect=TimeoutError()):
            waits=[]
            for _ in range(4):
                self.assertFalse(emb.prewarm()["ready"])
                waits.append(emb.retry_at-100)
        self.assertEqual(waits,[3,8,15,15])
        with patch.object(emb,"request",side_effect=mock_model):
            self.assertTrue(emb.prewarm()["ready"])
        self.assertEqual((emb.consecutive_failures,emb.retry_at,emb.last_error_code),(0,0,None))

    def test_append_public_assistant_and_explicit_memory_incremental_vectors(self):
        svc=self.service()
        ctx={**MAIN,"project_id":"project-one"}
        for i,(user,answer) in enumerate([("如何练习？","我推荐先用空弦练习，再慢慢加入左手指法。"),
                                        ("请记住，我的手册名字是青舟。","收到。")]):
            ref="vector-turn-"+str(i)
            out=call(svc,"turn.append",{**ctx,"turn_id":ref},{"op_id":ref,"user_event_ref":ref,
                "user_text":user,"assistant_event_ref":ref+"-reply","assistant_text":answer,"completed_at":NOW,"public":True})
            self.assertTrue(out["check_vectors"])
        worker=WORKER  # Startup has no active project; each card retains its own witnessed scope.
        self.assertGreaterEqual(len(svc.store.records(worker,"memories")),2)
        with patch.object(svc.embedding,"request",side_effect=mock_model):
            saved=call(svc,"embedding.backfill",worker,{"batch_size":8,"max_docs":32})
        self.assertGreaterEqual(saved["saved"],2)
        self.assertEqual(call(svc,"job.status",worker,{})["embedding"]["missing_vectors"],0)

    def test_five_healthy_turns_commit_as_three_then_two(self):
        story=Story(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.addCleanup(story.service.close)
        phrases={}
        for i in range(5):
            ref=f"desk/{i}"
            phrases[ref]=f"我把今天的记录放在第{i}个抽屉里。"
            story.append(context("desk",i+1),ref,phrases[ref],"收到。")
        groups=[]
        for _ in range(3):
            job=story.rpc("job.prepare",story.worker,{"purpose":"extract","reason":"auto"})["job"]
            if job is None:break
            refs=job["source_refs"]
            groups.append(refs)
            story.complete(job,{"proposals":[creation(ref,phrases[ref],"fact",phrases[ref],[]) for ref in refs]})
        self.assertEqual(groups,[["desk/0","desk/1","desk/2"],["desk/3","desk/4"]])
        print("RC10_BATCH",json.dumps([len(g) for g in groups]))

    def test_small_batch_split_rescue_restart_and_private_budget(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        story=Story(root)
        self.addCleanup(lambda:story.service.close())
        def claim(reason="auto",**opts):
            return story.rpc("job.prepare",story.worker,{"purpose":"extract","reason":reason,**opts})["job"]
        def fail(job,n):
            return story.rpc("job.validation_failed",story.worker,{"op_id":job["job_id"]+str(n),"job_id":job["job_id"],
                "attempt":n,"diagnostic":"entities","code":"invalid_input","extractor_model":"local/demo"})["state"]
        def status():return story.rpc("job.status",story.worker,{})
        for i in range(5):
            ref=f"desk/{i}"
            story.append(context("desk",i+1),ref,"我把手册放在第"+str(i)+"个书柜里。","收到。")
        job=claim()
        self.assertEqual(len(job["source_refs"]),3)
        self.assertEqual([fail(job,1),fail(job,2)],["retry","split"])
        first=claim()
        self.assertEqual(first["source_refs"],["desk/0"])
        self.assertEqual([fail(first,1),fail(first,2)],["retry","quarantined"])
        for i in range(1,3):
            one=claim()
            self.assertEqual(one["source_refs"],[f"desk/{i}"])
            phrase="我把手册放在第"+str(i)+"个书柜里。"
            story.complete(one,{"proposals":[creation(f"desk/{i}",phrase,"fact",phrase,[])]})
        last=claim()
        self.assertEqual(len(last["source_refs"]),2)
        story.complete(last,{"proposals":[]})
        self.assertEqual(status()["quarantined_rescuable"],1)
        story.restart()
        self.assertIsNone(claim("rescue"))
        # Independent connections, the same clock, role, job, epoch and request.
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from persona_memory.app import jobs
        gate=Barrier(2)
        register=jobs.register
        def synchronize(*args):
            gate.wait(timeout=5)
            return register(*args)
        envelope={"type":"request","contract":"1.0","request_id":"race","method":"job.prepare",
                  "context":story.worker,"payload":{"purpose":"extract","reason":"rescue","rescue_model":"configured/strong"}}
        with story.open() as peer, patch.object(jobs,"register",side_effect=synchronize), ThreadPoolExecutor(2) as pool:
            replies=list(pool.map(lambda svc:svc.handle(envelope),(story.service,peer)))
        winners=[r["result"]["job"] for r in replies if r["ok"]]
        self.assertEqual([r["error"]["code"] for r in replies if not r["ok"]],["conflict"])
        rescue,=winners
        self.assertEqual(rescue["source_refs"],["desk/0"])
        self.assertEqual(status()["quarantined_rescuable"],0)
        self.assertEqual(fail(rescue,1),"quarantined")
        story.restart()
        self.assertIsNone(claim("rescue",rescue_model="configured/strong"))
        state=status()
        self.assertEqual(state["health_level"],"attention")
        self.assertEqual(state["recent_failure_codes"],{"invalid_input":5})
        receipt=next(r for r in story.service.store.records(story.worker,"batches").values()
                     if r.get("kind")=="extract_failure" and r["source_refs"]==["desk/0"])
        self.assertEqual((receipt["last_model"],receipt["rescue_attempts"]),("local/demo",1))
        self.assertNotIn("书柜",json.dumps(state,ensure_ascii=False))
        self.assertIsNotNone(claim("manual",retry_run="user-click"))
        print("RC10_RESCUE",json.dumps(state))
    
    def test_local_only_and_private_turn_remain_quarantined(self):
        for private in (True,False):
            root=Path(self.enterContext(tempfile.TemporaryDirectory()))
            story=Story(root)
            self.addCleanup(story.service.close)
            story.rpc("turn.append",context("desk",1),dict(op_id="save",user_event_ref="u",user_text="我把便签贴在柜门上。",
                assistant_event_ref="a",assistant_text="好的。",completed_at=NOW,sensitive=private))
            payload={"purpose":"extract","reason":"auto"}
            job=story.rpc("job.prepare",story.worker,payload)["job"]
            for n in (1,2):
                story.rpc("job.validation_failed",story.worker,dict(op_id=f"f{n}",job_id=job["job_id"],
                    attempt=n,code="INVALID_JSON",diagnostic="invalid",extractor_model="bad model text"))
            if private:
                self.assertEqual(story.rpc("job.status",story.worker,{})["quarantined_rescuable"],0)
            req={**payload,"reason":"rescue","rescue_local_only":not private,"rescue_model":"configured/strong"}
            self.assertIsNone(story.rpc("job.prepare",story.worker,req)["job"])
            state=story.rpc("job.status",story.worker,{})
            self.assertEqual((state["quarantined"],state["quarantined_rescuable"]),(1,0))
            rec=next(r for r in story.service.store.records(story.worker,"batches").values() if r.get("kind")=="extract_failure")
            self.assertTrue(rec["rescue_blocked"])
            self.assertEqual((rec["rescue_attempts"],rec["last_model"]),(0,None))
