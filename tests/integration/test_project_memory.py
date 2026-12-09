import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from persona_memory.app.demo import Story, context, creation
from persona_memory.provenance import project_fields, source_scope
from persona_memory.retrieval.api import build_query, select


@contextmanager
def fixture():
    with tempfile.TemporaryDirectory() as temp:
        story = Story(Path(temp))
        try:
            yield story
        finally:
            story.service.close()


class ProjectMemoryTests(unittest.TestCase):
    def test_named_chinese_questions_reuse_existing_facts_across_projects_and_in_the_lab(self):
        with fixture() as story:
            author = dict(context("source"), project_id="post", project_name="邮局项目")
            owner = "雨靴邮局插件验收"
            quote = "雨靴邮局插件验收的编号定为「云杉铜铃」。"
            story.append(author,"source/1",quote,"好。")
            story.extract("source",[creation("source/1",quote,"fact",quote,
                          [(owner,"acceptance_number","云杉铜铃")],entities=[owner,"云杉铜铃"])])
            mid, = story.service.store.records(author,"memories")
            questions = [
                ("你还记得我给雨靴邮局插件验收定的编号吗？只报编号，想不起来就说不知道，不必查文件。", "post"),
                ("雨靴邮局的验收编号是什么？", "other"),
                ("还记得雨靴邮局插件验收的编号吗？", "other"),
            ]
            slots = {"entities":["雨靴邮局","验收编号"],"topics":["雨靴邮局插件","验收编号"],
                     "asked_key":"雨靴邮局插件验收编号","intent":"查验收编号"}
            for i, (question, project) in enumerate(questions):
                turn = dict(context("new"+str(i)),project_id=project)
                ref = turn["session_id"]+"/1"
                story.prepare(turn,ref,question)
                item, = story.rpc("memory.query",turn,{"user_event_ref":ref,"query":slots})["public_items"]
                self.assertIn("编号是「云杉铜铃」",item["text"])
                self.assertIn("雨靴邮局",item["text"])
                self.assertEqual(item["source_project"],"邮局项目")
                hit, = story.service.last_trace["candidates"]
                self.assertEqual((hit["memory_id"],hit["grade"],hit["source_scope"]),
                                 (mid,2,"same_project" if project=="post" else "other_project"))
                preview = story.rpc("lab.preview",story.worker,{"dataset":"current","query":question})
                self.assertEqual([r["id"] for r in preview["rows"] if r["selected"]],[mid])
            for i, question in enumerate(("雨靴邮局的预算是什么？","雨靴邮局的订单编号是什么？","雨衣邮局的验收编号是什么？")):
                turn = context("absent"+str(i))
                ref = turn["session_id"]+"/1"
                story.prepare(turn,ref,question)
                self.assertEqual(story.rpc("memory.query",turn,{"user_event_ref":ref,"query":slots})["public_items"],[])

    def test_named_field_is_scoped_to_one_subject_and_one_evidenced_value(self):
        from persona_memory.retrieval.named_fact import named_fact_query, resolve_named_fact
        spec = named_fact_query(build_query("北岸展厅的墙面主色是什么？"))
        def attr(owner, value, polarity="affirmed"):
            return {"subject":owner,"key":"wall_accent","value":value,"polarity":polarity,"evidence":"s/1"}
        wall = attr("北岸展厅","柿红色")
        memory = {"body":"北岸展厅的墙面主色定为「柿红色」。","attributes":[wall,attr("西岸展厅","蓝色")]}
        resolved = resolve_named_fact(spec,memory)
        self.assertEqual((resolved["asked_subject"],resolved["asked_key"]),("北岸展厅","wall_accent"))
        other_wall = {**memory,"body":"西岸展厅的墙面主色是「柿红色」。",
                      "attributes":[dict(wall,key="unrelated"),attr("西岸展厅","柿红色")]}
        self.assertIsNone(resolve_named_fact(spec,other_wall))
        for attrs in ([attr("西岸展厅","柿红色")], [dict(wall,evidence="")], [wall,attr("北岸展厅","蓝色")],
                      [wall,attr("北岸展厅","柿红色","denied")], [wall,dict(wall,key="second_choice")]):
            self.assertIsNone(resolve_named_fact(spec,dict(memory,attributes=attrs)))

    def test_project_follows_the_user_event_through_worker_export_and_cross_chat_recall(self):
        with fixture() as story:
            ctx = dict(context("source"), project_id=r"F:\Apps\青羽", project_name="青羽")
            ref = "source/1"
            quote = "我在松桥面馆吃饭，觉得汤太咸。"
            story.prepare(ctx, ref, quote)
            story.rpc("turn.prepare", dict(ctx,project_id="other"), {
                "user_event_ref":ref,"user_text":quote,"recent_public":[]},error="conflict")
            story.append(ctx, ref, quote, "记下了。")
            story.restart()
            story.worker.update(project_id="wrong-project",project_name="误归属")
            job = story.job("extract",source_session_id="source")
            material = json.loads(job["messages"][-1]["content"])["writable"][0]
            self.assertEqual("青羽",material["project_name"])
            self.assertNotIn("Apps",str(material))
            proposal = creation(ref,quote,"event",quote,[("meal","venue_name","松桥面馆"),
                                ("meal","user_reported_taste","汤太咸")],topics=["饮食"],entities=["松桥面馆"])
            story.complete(job,{"proposals":[proposal]})
            story.maintain()
            _, meta = story.memory_file("觉得汤太咸")
            self.assertEqual(meta["source"]["project_id"],r"f:\apps\青羽")
            base_source = meta["source"]
            self.assertEqual(base_source["project_name"],"青羽")
            self.assertEqual(base_source["session_id"],"source")
            for sid, project, expected in [
                ("source", r"f:/apps/青羽", "same_session"), ("new", r"f:/APPS/青羽/", "same_project"),
                ("elsewhere","another-project","other_project"), ("legacy",None,"unknown"),
            ]:
                turn = context(sid,2)
                if project:
                    turn["project_id"] = project
                question_ref = sid+"/2"
                story.prepare(turn,question_ref,"哪家店的汤太咸？")
                result = story.lookup(turn,question_ref)
                self.assertEqual(result["public_items"][0]["source_project"],"青羽")
                trace = story.service.last_trace["candidates"][0]
                self.assertEqual(trace["source_scope"],expected)

    def test_source_scope_ranks_within_relevance_before_raw_and_tier_candidate_limit(self):
        ctx = dict(context("here"),project_id="/a/a")
        with fixture() as story:
            rows = []
            for key, sid, project, strength in [
                ("other","chat-3","/b/a",99), ("near","chat-2","/a/a",91), ("self","here","/a/a",90),
            ]:
                row = {"memory_id":key,"role_id":"role-a","status":"current","storage":"active",
                       "kind":"fact","topics":["饮食"],"entities":["松桥面馆"],"body":"松桥面馆是那家店。",
                       "first_user_evidence_at":story.at.isoformat(),"importance":strength/100,
                       "source":{"ref":sid+"/3","session_id":sid,**project_fields(project)},
                       "attributes":[{"subject":"meal","key":"venue_name","value":"松桥面馆","polarity":"affirmed",
                                      "evidence":sid+"/3"}],"score":{"current":True,"tier":"P0","raw":strength}}
                rows.append({"memory":dict(row,revision=1),"score":row["score"]})
            store = story.service.store
            store.commit(ctx,{"op_id":"plant","expected_epoch":0,"changes":[
                {"collection":"memories","key":r["memory"]["memory_id"],"operation":"upsert","value":r["memory"]}
                for r in rows]})
            grouped = store.active_candidates(ctx,{"entities":["松桥面馆"]},story.at.isoformat(),limit_per_tier=1)
            self.assertEqual([r["memory"]["memory_id"] for r in grouped],["self"])
            spec = build_query("松桥面馆的店名是什么？",{"asked_key":"venue_name","topics":["饮食"]},[])
            picked = select(spec,rows,[],[],{"max_items":3,"max_tokens":600},{**ctx,"at":story.at.isoformat()})
            self.assertEqual([s["memory_id"] for s in picked["seen_updates"]],["self","near","other"])
            self.assertEqual([r["source_priority"] for r in picked["trace"]["candidates"]],[2,1,0])

    def test_windows_paths_opaque_ids_legacy_and_multiple_evidence_sessions(self):
        self.assertEqual(project_fields("F:/A/cache/../Beta/")["project_id"],r"f:\a\beta")
        self.assertNotEqual(project_fields("/a/Beta"),project_fields("/a/beta"))
        self.assertNotEqual(project_fields("OPAQUE"),project_fields("opaque"))
        self.assertEqual(source_scope({"source":{"session_id":"a"}},{"session_id":"b","project_id":"known"}),("unknown",0))
        memory = {"source":{"session_id":"a", "project_id":"one"},
                  "source_contexts":[{"session_id":"b","project_id":"two"}]}
        self.assertEqual(source_scope(memory,{"session_id":"b","project_id":"two"}),("same_session",2))
        self.assertEqual(source_scope(memory,{"session_id":"c","project_id":"two"}),("same_project",1))

    def test_header_backfill_is_idempotent_and_keeps_archived_data_private(self):
        with fixture() as story:
            ctx, ref = context("legacy"), "legacy/1"
            quote = "我在松桥面馆吃了面。"
            story.append(ctx,ref,quote,"收到。")
            story.extract("legacy",[creation(ref,quote,"event",quote,[("meal","venue_name","松桥面馆")],
                                            topics=["饮食"],entities=["松桥面馆"])])
            store = story.service.store
            mid, original = next(iter(store.records(ctx,"memories").items()))
            archived = {**original,"storage":"archived","archived_at":story.at.isoformat()}
            store.commit(story.worker,{"op_id":"archive-test","expected_epoch":store.role_snapshot(ctx)["epoch"],
                "changes":[{"collection":"memories","operation":"upsert","key":mid,"value":archived}],
                "export_keys":[{"object_kind":"memory","object_id":mid}]})
            story.maintain()
            story.append(context("unavailable"),"unavailable/1","我看见一枚邮票。","嗯。")
            def backfill(sessions):
                return story.rpc("project.backfill",story.worker,{"sessions":sessions})
            self.assertEqual(backfill([]),{"missing_sessions":["legacy","unavailable"],"updated":0})
            story.rpc("project.backfill",ctx,{"sessions":[]},error="denied")
            known = {"session_id":"legacy","project_id":r"G:\Shelf\日记"}
            conflict = {**known,"project_id":r"H:\其他"}
            self.assertEqual(backfill([known,conflict])["updated"],0)
            done = backfill([known,{"session_id":"does-not-exist","project_id":"fake"}])
            self.assertEqual(done,{"missing_sessions":["unavailable"],"updated":3})
            epoch = store.role_snapshot(ctx)["epoch"]
            story.restart()
            self.assertEqual(backfill([known]),{"missing_sessions":["unavailable"],"updated":0})
            self.assertEqual(epoch,story.service.store.role_snapshot(ctx)["epoch"])
            self.assertEqual({},story.service.store.records(ctx,"memories"))
            story.maintain()
            path,meta = story.memory_file(quote)
            self.assertEqual(Path(path).parts[0],"存封记忆")
            self.assertEqual(meta["storage"],"archived")
            self.assertEqual(meta["source"]["project_name"],"日记")
            self.assertEqual(meta["memory_id"],mid)
            saved = next(v for v in story.service.store.records(ctx,"turns").values() if v["session_id"]=="legacy")
            self.assertEqual(saved["project_id"],r"g:\shelf\日记")
            self.assertEqual(story.service.store.records(ctx,"evidence")[ref]["project_id"],saved["project_id"])

    def test_known_conflicting_source_is_never_overwritten(self):
        with fixture() as story:
            story.append(context("old"),"old/1","我昨天读了书。","嗯。")
            story.append(dict(context("old",2),project_id="first"),"old/2","我今天也读了书。","嗯。")
            reply = story.rpc("project.backfill",story.worker,{"sessions":[{"session_id":"old","project_id":"other"}]})
            self.assertEqual(reply,{"missing_sessions":["old"],"updated":0})
            saved = story.service.store.records(story.worker,"evidence")
            self.assertEqual("first",saved["old/2"]["project_id"])
            self.assertNotIn("project_id",saved["old/1"])

    def test_worker_confirmation_adds_its_real_project_and_a_correction_resets_old_sources(self):
        with fixture() as story:
            story.worker.update(project_id="scheduler",project_name="调度会话")
            a = dict(context("a"),project_id="one")
            text = "我在松桥面馆吃饭，觉得汤太咸。"
            story.append(a,"a/1",text,"嗯。")
            story.extract("a",[creation("a/1",text,"event",text,[("meal","venue_name","松桥面馆"),
                  ("meal","user_reported_taste","汤太咸")],topics=["饮食"],entities=["松桥面馆"])])
            mid, old = next(iter(story.service.store.records(a,"memories").items()))
            b = dict(context("b"),project_id="two")
            text = "我确认，就是松桥面馆那次，汤确实太咸。"
            story.append(b,"b/1",text,"嗯。")
            job = story.job("extract",source_session_id="b")
            candidates = json.loads(job["messages"][-1]["content"])["candidates"]
            self.assertEqual(candidates[0]["project_name"],"one")
            story.complete(job,{"proposals":[{"action":"confirm","fields":{},"target_id":mid,
                "expected_revision":old["revision"],"quotes":[{"ref":"b/1","quote":text}],
                "evidence_refs":["b/1"],"reason":"用户明确确认原事。"}]})
            confirmed = story.service.store.records(a,"memories")[mid]
            self.assertEqual(confirmed["source"]["project_id"],"one")
            self.assertEqual(confirmed["source_contexts"],[{"session_id":"b","project_id":"two","project_name":"two"}])
            self.assertEqual(source_scope(confirmed,dict(context("later"),project_id="two")),("same_project",1))
            c = dict(context("c"),project_id="three")
            text = "请更正松桥面馆那次的记录。汤偏甜。"
            story.prepare(c,"c/1",text)
            applied = story.rpc("memory.action",c,{"op_id":"correct-meal","user_event_ref":"c/1",
                        "action":"correct","target_hint":"松桥面馆","value":"汤偏甜。"})
            self.assertEqual(applied["state"],"ready")
            corrected = story.service.store.records(a,"memories")[mid]
            self.assertEqual(corrected["source"]["project_id"],"three")
            self.assertEqual(source_scope(corrected,b),("other_project",0))
