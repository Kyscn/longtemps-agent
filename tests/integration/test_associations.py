import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from persona_memory.app.demo import Story, context, creation


class AssociationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Story(Path(tmp.name))
        self.addCleanup(lambda:self.s.service.close())

    def ctx(self, sid, project="江边", user="local-user"):
        return {**context(sid), "project_id":project, "project_name":project,"user_id":user}

    def visit(self, day, sid, text, attrs, project="江边", entity=None, links=False):
        self.s.at = datetime(2026,12,day,3,tzinfo=timezone.utc)
        ctx,ref = self.ctx(sid,project),sid+"/1"
        self.s.append(ctx,ref,text,"收到。")
        job = self.s.job("extract",source_session_id=sid)
        inputs = json.loads(job["messages"][1]["content"])
        proposal = creation(ref,text,"event",text,[("meal",k,v) for k,v in attrs],
                            entities=[entity] if entity else [])
        if links:
            prior = inputs["association_candidates"]
            self.assertTrue(any("汤太咸" in x["prior"] for x in prior))
            target = next(x for x in prior if x["entity"]=="松桥面馆")
            proposal["association_links"] = [{k:target[k] for k in ("ref","entity","previous_ref")}]
        self.s.complete(job,{"proposals":[proposal]})
        return ref

    def ask(self, text, sid, project="江边", user="local-user"):
        ctx,ref = self.ctx(sid,project,user),sid+"/q"
        prepared = self.s.prepare(ctx,ref,text)
        queried = self.s.rpc("memory.query",ctx,{"user_event_ref":ref,"query":{}})
        self.assertEqual(prepared.get("related_memory"),queried.get("related_memory"))
        return prepared.get("related_memory","")

    def test_model_links_separate_visits_and_main_reads_published_evidence(self):
        self.visit(1,"old","上周我在松桥面馆吃饭，汤太咸。",
                   [("venue_name","松桥面馆"),("user_reported_taste","汤太咸")],entity="松桥面馆")
        self.visit(4,"next","前天我又去松桥面馆，这次面煮得刚好。",
                   [("venue_name","松桥面馆"),("user_reported_taste","面煮得刚好")],"西城","松桥面馆")
        self.s.at = datetime(2026,12,7,3,tzinfo=timezone.utc)
        report = self.ask("我昨天去那家吃饭了。","fresh")
        self.assertIn("汤太咸",report)
        self.assertIn("面煮得刚好",report)
        self.assertLess(report.index("汤太咸"),report.index("面煮得刚好"))  # same project first
        self.assertNotIn("汤太咸",self.ask("我昨天去了那家店。","other",user="someone-else"))
        self.assertFalse(self.ask("今天想写一段代码。","unrelated"))
        self.visit(8,"third","昨天我去那家吃饭了，这次多了花生。",
                   [("user_reported_taste","多了花生")],links=True)
        self.s.restart()
        report = self.ask("松桥面馆之前怎么样？","after")
        for item in ("汤太咸","面煮得刚好","多了花生"):
            self.assertIn(item,report)
        self.s.service.export("role-a")
        path = self.s.role_dir/"长期记忆/关联记忆/关联记忆.md"
        written = path.read_text(encoding="utf8")
        for item in ("old/1","next/1","third/1","指代所依据","西城","花生"):
            self.assertIn(item,written)
        # Invalidation goes through the same store path used by correction and capacity eviction.
        store = self.s.service.store
        rows = store.records(self.ctx("inspect"),"memories")
        key,row = next((k,r) for k,r in rows.items() if "汤太咸" in r["body"])
        store.commit(self.ctx("worker"),{"op_id":"test-archive","expected_epoch":store.role_snapshot(self.ctx("worker"))["epoch"],
                     "changes":[{"collection":"memories","key":key,"operation":"upsert","value":{**row,"storage":"archived"}}]})
        after = self.ask("松桥面馆之前怎么样？","after-archiving")
        self.assertNotIn("汤太咸",after)
        self.s.service.export("role-a")
        self.assertNotIn("汤太咸",path.read_text(encoding="utf8") if path.exists() else "")

    def test_spoken_feedback_is_ordered_across_projects_and_only_claims_attested_utterances(self):
        self.visit(1,"first","上周我在松桥面馆吃饭，汤太咸。",
                   [("venue_name","松桥面馆"),("user_reported_taste","汤太咸")],entity="松桥面馆")
        self.visit(4,"second","前天我去松桥面馆，这次面煮得刚好。",
                   [("venue_name","松桥面馆"),("user_reported_taste","面煮得刚好")],"西城","松桥面馆")
        def ask(sid,text):
            c=self.ctx(sid)
            return self.s.rpc("turn.prepare",c,{"user_event_ref":sid+"/q","user_text":text,
                "recent_public":[],"allow_direct_answer":True}).get("verified_answer",{})
        for number,text in enumerate(["我昨天去那家吃饭了。","松桥面馆之前几次吃得怎么样？"]):
            answer=ask("question"+str(number),text)
            self.assertEqual(answer["kind"],"venue")
            self.assertEqual(answer["venue"],"松桥面馆")
            self.assertEqual([r["speaker"] for r in answer["records"]],["user","user"])
            self.assertEqual([r["ref"] for r in answer["records"]],["first/1","second/1"])
            self.assertIn("汤太咸",answer["records"][0]["excerpt"])
            self.assertIn("面煮得刚好",answer["records"][1]["excerpt"])
        for number,text in enumerate(["那家公司昨天招人了。","请帮我订松桥面馆周六的座位。",
                                      "我昨天去那家吃饭了，帮我算算我消费了多少。"]):
            self.assertNotEqual(ask("ordinary"+str(number),text).get("kind"),"venue")
        self.visit(5,"other","今天去小石餐厅吃饭，鱼汤很鲜。",
                   [("venue_name","小石餐厅"),("user_reported_taste","鱼汤很鲜")],entity="小石餐厅")
        unclear=ask("unclear","昨天去那家吃饭了。")
        self.assertEqual(unclear["status"],"ambiguous")
        self.assertCountEqual(unclear["candidates"],["小石餐厅","松桥面馆"])
        self.assertNotIn("records",unclear)
        user=self.ctx("no-history",user="new-user")
        unseen=self.s.rpc("turn.prepare",user,{"user_event_ref":"new/q","user_text":"我昨天去那家吃饭了。",
            "recent_public":[],"allow_direct_answer":True})["verified_answer"]
        self.assertEqual(unseen,{"kind":"venue","status":"unknown"})

    def test_ambiguous_venue_requires_user_topic(self):
        for i,name in enumerate(("石桥餐厅","河畔饭店"),1):
            self.visit(i,"place"+str(i),"我去了"+name+"，点了番茄。",[("venue_name",name)],entity=name)
        answer = self.ask("我昨天去那家吃饭了。","forgot")
        self.assertIn("指哪家",answer)
        self.assertIn("石桥餐厅",answer)
        self.assertIn("河畔饭店",answer)
        self.assertNotIn("番茄",answer)
        ctx = self.ctx("recent")
        self.s.append(ctx,"recent/1","我正在想石桥餐厅。","听着呢。")
        next_ctx = dict(ctx,turn_id="recent/r000002")
        next_reply = self.s.prepare(next_ctx,"recent/2","我昨天去那家吃饭了。")["related_memory"]
        self.assertIn("石桥餐厅",next_reply)
        self.assertNotIn("河畔饭店",next_reply)

    def test_unrelated_sentence_in_the_same_turn_cannot_be_linked(self):
        self.visit(1,"first","我去过松桥面馆。",[("venue_name","松桥面馆")],entity="松桥面馆")
        self.s.at = datetime(2026,12,2,3,tzinfo=timezone.utc)
        ctx, ref = self.ctx("mixed"), "mixed/1"
        self.s.append(ctx,ref,"我昨天又去了那家店。我正在学德语。","收到。")
        job = self.s.job("extract",source_session_id="mixed")
        prior = json.loads(job["messages"][1]["content"])["association_candidates"][0]
        proposal = creation(ref,"我正在学德语。","fact","我正在学德语。",[("user","language","德语")])
        proposal["association_links"] = [{k:prior[k] for k in ("ref","entity","previous_ref")}]
        clean={k:v for k,v in proposal.items() if k!="association_links"}
        receipt=self.s.complete(job,{"proposals":[proposal,clean]})
        self.assertEqual(1,receipt["rejected_proposals"])
        self.assertNotIn("德语",self.ask("那家店怎么样？","check"))

    def test_expired_and_replaced_details_are_not_read_or_exported(self):
        for day,taste in ((1,"有点酸"), (2,"回甘")):
            self.visit(day,"cup"+str(day),"在栀子茶楼喝茶，"+taste+"。",
                       [("venue_name","栀子茶楼"),("user_reported_taste",taste)],entity="栀子茶楼")
        store = self.s.service.store
        ctx = {**self.ctx("check"),"at":self.s.at.isoformat()}
        key, row = next((k,m) for k,m in store.records(ctx,"memories").items() if "有点酸" in m["body"])
        store.commit(ctx,{"op_id":"time-limit","expected_epoch":store.role_snapshot(ctx)["epoch"], "changes":[
                     {"collection":"memories","key":key,"operation":"upsert","value":{**row,"valid_to":"2026-12-03"}}]})
        self.s.at = datetime(2026,12,5,3,tzinfo=timezone.utc)
        self.assertNotIn("有点酸",self.ask("那家店怎么样？","later"))
        self.s.append(self.ctx("heartbeat"),"heartbeat/q","我今天带了一把黑伞。","收到。")
        job = self.s.job("extract",source_session_id="heartbeat")
        path = "长期记忆/关联记忆/关联记忆.md"
        self.s.rpc("job.files",self.s.worker,{"job_id":job["job_id"],"action":"read","path":path},error="not_found")
        self.s.service.export("role-a")
        self.assertFalse((self.s.role_dir/"长期记忆/关联记忆/关联记忆.md").exists())
