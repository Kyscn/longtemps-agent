import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from persona_memory.app.demo import Story, context, creation
from persona_memory.consolidation.api import interpret, ProposalError
from persona_memory.consolidation.atomic import CLOCK, clocks
from persona_memory.consolidation.jobs import extract_messages
from test_atomic_plans import AT, plan


class PlanRepairs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.story = Story(Path(temp.name))
        self.story.at = datetime.fromisoformat(AT)
        self.addCleanup(self.story.service.close)

    def job(self, text, session="source", turn=1):
        c = context(session, turn)
        ref = f"ref-{session}-{turn}"
        self.story.prepare(c, ref, text)
        self.story.append(c, ref, text, "收到。")
        return self.story.rpc("job.prepare",self.story.worker,{"purpose":"extract","source_session_id":session})["job"], ref

    def test_consistent_period_with_24_hour_clock(self):
        for text,expected in (("下午 17:00",(17,0)),("晚上20:30",(20,30)),("下午15点",(15,0)),
                              ("中午13:00",(13,0)),("晚上十二点",(0,0)),("深夜 00:15",(0,15)),
                              ("中午一点",(13,0)),("凌晨十二点半",(0,30)),("晚上九点一刻",(21,15))):
            with self.subTest(text=text): self.assertEqual({expected},clocks(text))
        for text in ("早上17:00","上午 16 点","中午 20:30","下午 24:00","中午 13:68"):
            with self.subTest(text=text): self.assertEqual(set(),clocks(text))

    def test_third_party_events_require_named_evidence_and_are_excluded_from_personal_agenda(self):
        for i, (name, words) in enumerate((("同事", "我同事明早八点出差"), ("Kevin", "Kevin明天下午三点开会"),
                                          ("沈岚", "沈岚明天九点排练"))):
            job, ref = self.job(words, str(i))
            row = creation(ref, words, "event", words, [], owner_role="third_party", owner_name=name)
            invalid = copy.deepcopy(row)
            invalid["fields"].update(entry_role="plan", plan_state="active")
            with self.assertRaisesRegex(ProposalError, "owner_role"):
                interpret(job, {"proposals":[invalid]})
            self.story.complete(job, {"proposals":[row]})
        c = context("question")
        self.assertEqual([], self.story.prepare(c,"ask","我明天有什么安排")["public_items"])
        self.assertEqual([], self.story.rpc("memory.query",c,{"user_event_ref":"ask","query":{}})["public_items"])

    def test_spoken_schedule_checks_are_not_statements(self):
        from persona_memory.consolidation.grounding import direct_statement
        for text in ("我明天有什么安排","明天下午两点是不是要下雨啊","我下午要不要去修琴","复查是几点"):
            self.assertFalse(direct_statement(text,text),text)

    def test_clauses_with_different_participants_receive_neutral_minutes(self):
        job, _ = self.job("我同事明天九点去排练，我下午四点去修琴")
        hints=json.loads(job["messages"][1]["content"])["writable"][0]["time_hints"]
        self.assertEqual([{"clause", "times"}]*2, [set(h) for h in hints])
        self.assertEqual(["09:00", "16:00"], [h["times"][0][11:16] for h in hints])

    def test_stored_plan_with_third_party_lineage_is_hidden_even_without_json_owner(self):
        from persona_memory.app.common import change
        text="我室友明天九点去排练"
        job,ref=self.job(text)
        self.story.complete(job,{"proposals":[creation(ref,text,"event",text,[],owner_role="third_party",owner_name="室友")]})
        svc=self.story.service
        ctx=svc.context(self.story.worker,"job.prepare")
        memory,=svc.store.records(ctx,"memories").values()
        old={**memory,"body":"明天九点去排练","canonical_text":"09:00去排练","entry_role":"plan",
             "plan_state":"active","event_date":"2026-12-05","event_time":"2026-12-05T09:00+08:00"}
        old.pop("owner_role")
        ctx["request_hash"]="rc1-fixture"
        svc.commit(ctx,"legacy-fixture",svc.snapshot(ctx),[change("memories",old["memory_id"],old)])
        self.assertEqual([],svc.store.active_plans(ctx,ctx["at"]))
        other=self.story.prepare(context("agenda"),"next","我明天有什么安排")
        self.assertEqual([],other["public_items"])
        subsequent,_=self.job("我今天补充一件事","new")
        raw=json.loads(subsequent["messages"][1]["content"])
        self.assertNotIn(old["memory_id"],str(raw["situation"]))
        self.assertNotIn(old["memory_id"],str(raw["candidates"]))

    def test_personal_and_joint_plans_keep_their_time(self):
        for n,(text,hour,day) in enumerate((("我明天早上八点去出差","08:00","2026-12-05"),
                ("我和同事明天八点去出差","08:00","2026-12-05"),
                ("明天下午 17:00 去开会","17:00","2026-12-05"),("今晚 20:30 吃晚饭","20:30","2026-12-04"))):
            job,ref=self.job(text,str(n))
            entry=json.loads(job["messages"][1]["content"])["writable"][0]["time_hints"][0]
            self.assertEqual({"clause", "times"}, set(entry)); self.assertIn(day+"T"+hour+"+08:00",entry["times"])
            row=plan(ref,text,text,hour,day)
            if n==1: row["fields"].update(owner_role="joint",owner_name="同事")
            self.story.complete(job,{"proposals":[row]})

    def test_reopened_basis_for_three_clock_forms_controls_the_real_edge(self):
        text="我明天下午五点去拿干洗衣服，晚上七点去理发"
        job,ref=self.job(text)
        a,b=text.split("，")
        pick=plan(ref,a,"17:00拿干洗衣服","17:00","2026-12-05")
        trim=plan(ref,b,"19:00理发","19:00","2026-12-05")
        pick["links"]=[{"edge_type":"SAME_EPISODE","target_proposal_index":1}]
        self.story.complete(job,{"proposals":[pick,trim]})
        for i,time in enumerate(("下午 17:00","下午 5 点","17:00")):
            session="receipt"+str(i); c=context(session)
            question="拿干洗衣服是几点来着"; mid="reply-"+session
            self.story.prepare(c,session,question)
            self.story.rpc("turn.append",c,{"op_id":"write-"+mid,"user_event_ref":session,"user_text":question,
              "assistant_event_ref":mid,"assistant_message_id":mid,"assistant_text":time+"去拿干洗衣服。",
              "completed_at":self.story.at.isoformat()})
            panel={"session":session,"message":mid}
            items=self.story.rpc("reply.basis",self.story.worker,panel)["items"]
            self.assertEqual(len(items),1); self.assertEqual(items[0]["ref"],ref)
        action={**panel,"target":items[0]["target"]}
        self.story.rpc("reply.basis",self.story.worker,{**action,"action":"wrong"})
        self.assertTrue(self.story.rpc("reply.basis",self.story.worker,panel)["items"][0]["wrong"])
        self.story.rpc("reply.basis",self.story.worker,{**action,"action":"mute"})
        db=self.story.service.store._db
        self.assertEqual([0],[row[0] for row in db.execute("SELECT vis_code FROM memory_links")])
        self.assertNotIn("17:00",str(self.story.prepare(context("next"),"post-mute",question)["public_items"]))

    def test_named_third_party_request_and_unnamed_personal_request(self):
        text="Kevin明天下午三点开会"
        job,ref=self.job(text)
        self.story.complete(job,{"proposals":[creation(ref,text,"event",text,[],owner_role="third_party",owner_name="Kevin")]})
        store=self.story.service.store
        ctx=self.story.service.context(context("ask"),"turn.prepare")
        for query, expected in (("Kevin明天干嘛", True), ("我明天有什么安排", False), ("张三明天干嘛", False)):
            rows=store.active_candidates(ctx,{"natural_recall":True,"keywords":["开会"],"working_plan_query":True,"query_text":query},ctx["at"])
            self.assertEqual(expected, any(x["memory"].get("owner_name")=="Kevin" for x in rows))

    def test_seven_period_and_inheritance_boundaries(self):
        prior = datetime.fromisoformat("2026-12-05T16:00+08:00")
        for text, expected in (("下午 17:00", {(17, 0)}), ("晚上 20:30", {(20, 30)}),
                               ("中午 13:00", {(13, 0)}), ("明晚 20:00", {(20, 0)}),
                               ("早上 17:00", set()), ("下午 0 点", set())):
            with self.subTest(text=text):
                self.assertEqual(expected, clocks(text))
        self.assertEqual({(17, 0)}, clocks("五点", prior))

    def test_explicit_third_party_name_must_survive_both_wordings(self):
        text="亓晏明天九点巡馆"
        job,ref=self.job(text)
        for key in ("body", "canonical_text"):
            row=creation(ref,text,"event",text,[],owner_role="third_party",owner_name="亓晏",canonical_text="亓晏09:00巡馆")
            row["fields"][key]="09:00巡馆"
            with self.assertRaisesRegex(ProposalError,"owner_name"):
                interpret(job,{"proposals":[row]})

    def exercise_compound_update(self, text, old_times, actions, update, changed_index, new_time, *, mute_other=False):
        day = "2026-12-05"
        job, ref = self.job(text)
        rows = [plan(ref, clause, clock + action, clock, day)
                for clause, clock, action in zip(text.split("，"), old_times, actions, strict=True)]
        rows[0]["links"] = [{"edge_type":"SAME_EPISODE", "target_proposal_index":1}]
        self.story.complete(job, {"proposals":rows})
        db = self.story.service.store._db
        def cards():
            return {m["event_time"][11:16]: m for m in self.story.service.store.records(context("source"), "memories").values()}
        def links():
            return [tuple(r) for r in db.execute(
                "SELECT a.memory_id,b.memory_id,l.edge_code,l.vis_code FROM memory_links l "
                "JOIN memory_nodes a ON a.node_id=l.src_id JOIN memory_nodes b ON b.node_id=l.dst_id")]
        initial = cards()
        self.assertEqual(set(old_times), set(initial))
        first, second = (initial[t]["memory_id"] for t in old_times)
        edge, = links()
        self.assertEqual({first, second}, set(edge[:2]))
        self.assertEqual((3, 1), edge[2:])
        other_index = 1 - changed_index
        other = initial[old_times[other_index]]
        if mute_other:
            q = actions[other_index] + "是几点"
            c = context("panel")
            public = self.story.prepare(c, "question", q)["public_items"]
            self.assertIn(old_times[other_index], str(public))
            self.story.rpc("turn.append", c, {"op_id":"q-write", "user_event_ref":"question", "user_text":q,
                           "assistant_event_ref":"answer", "assistant_message_id":"answer", "completed_at":AT,
                           "assistant_text":old_times[other_index] + actions[other_index]})
            panel = {"session":"panel", "message":"answer"}
            items = self.story.rpc("reply.basis", self.story.worker, panel)["items"]
            self.assertIn(other["memory_id"], [item["target"] for item in items])
            self.story.rpc("reply.basis", self.story.worker, {**panel, "target":other["memory_id"], "action":"mute"})
            self.assertTrue(all(vis == 0 for _, _, _, vis in links()))
            self.assertNotIn(actions[other_index], str(self.story.prepare(context("after"), "after", q)["public_items"]))
        old = initial[old_times[changed_index]]
        job, ref = self.job(update, turn=2)
        inputs = json.loads(job["messages"][1]["content"])
        self.assertTrue(inputs["writable"][0]["time_hints"])
        candidate = next(c for c in inputs["candidates"] if c["memory_id"] == old["memory_id"])
        self.assertIn(day+"T"+new_time+"+08:00", candidate["reschedule_time_hints"][0]["times"])
        updated = plan(ref, update, new_time + actions[changed_index], new_time, day)
        updated["links"] = [{"edge_type":"SUPERSEDES", "target_id":old["memory_id"], "target_revision":old["revision"]}]
        self.story.complete(job, {"proposals":[updated]})
        current = cards()
        self.assertEqual(other, current[old_times[other_index]])
        self.assertIn((current[new_time]["memory_id"], old["memory_id"], 1, 1), links())
        previous = self.story.service.store._current(db, "role-a", "memories", old["memory_id"])
        self.assertEqual("superseded", previous["status"])
        if not mute_other:
            # A superseded sibling forbids quoting its full turn. Its co-scheduled
            # action still has an independently grounded, visible plan card.
            agenda = self.story.prepare(context("agenda"), "agenda-ref", "我明天有什么安排")["public_items"]
            self.assertIn(old_times[other_index], str(agenda))
            self.assertIn(new_time, str(agenda))
            self.assertNotIn(old_times[changed_index], str(agenda))


    def test_fronted_schedule_basis_mute_and_update(self):
        self.exercise_compound_update("体检明天早上八点，复查明天下午 17:00", ("08:00", "17:00"),
                                      ("体检", "复查"), "体检改九点再去", 0, "09:00", mute_other=True)

    def test_partial_bare_change_on_second_plan(self):
        self.exercise_compound_update("我明天上午十点去医院复查，下午四点去拿干洗衣服", ("10:00", "16:00"),
                                      ("医院复查", "拿干洗衣服"), "算了，干洗衣服改五点再去", 1, "17:00")

    def test_rare_subject_in_a_temporally_framed_statement(self):
        for i, text in enumerate(("亓晏归舟明天大约八点去巡馆", "明天亓晏八点去巡馆")):
            job, ref = self.job(text, "framed-" + str(i))
            event = creation(ref, text, "event", text, [], owner_role="third_party", owner_name="亓晏")
            self.story.complete(job, {"proposals":[event]})

    def test_restricted_sibling_cannot_lend_words_or_clock_to_visible_card(self):
        from persona_memory.consolidation.atomic import independent_plan_witness
        text = "我明天八点去巡馆，下午五点取书"
        first = text.split("，")[0]
        card = plan("r", first, "08:00去巡馆", "08:00", "2026-12-05")["fields"]
        card["evidence_refs"] = ["r"]
        witness = {"text":text, "at":AT}
        self.assertTrue(independent_plan_witness(card, "r", witness))
        for override in ({"canonical_text":"08:00去取书"}, {"event_time":"2026-12-05T17:00+08:00"},
                         {"entry_role":"event"}, {"body":text}, {"evidence_refs":["r","other"]}):
            self.assertFalse(independent_plan_witness({**card, **override}, "r", witness))

    def test_utc_witness_formats_and_tampered_plan(self):
        from persona_memory.consolidation.atomic import independent_plan_witness, options
        text = "明天上午十点去医院复查，下午四点去拿干洗衣服"
        body = text.split("，")[0]
        card = plan("r", body, "10:00去医院复查", "10:00", "2026-12-05")["fields"]
        card["evidence_refs"] = ["r"]
        for suffix in ("+00:00", "Z"):
            with self.subTest(suffix=suffix):
                witness = {"text": text, "at": "2026-12-04T04:00:00" + suffix}
                original = copy.deepcopy(witness)
                self.assertTrue(independent_plan_witness(card, "r", witness))
                self.assertEqual({"2026-12-05T10:00+00:00"}, options("r", body, {"r": witness}))
                self.assertTrue(independent_plan_witness({**card, "event_time": "2026-12-05T10:00Z"}, "r", witness))
                for changes in ({"canonical_text": "10:00去拿干洗衣服"},
                                {"event_time": "2026-12-05T11:00+08:00"},
                                {"event_time": "2026-12-06T10:00+08:00", "event_date": "2026-12-06"},
                                {"event_time": "2026-12-05T10:00"}, {"event_date": "2026-12-04"},
                                {"body": text}, {"evidence_refs": ["other"]}):
                    with self.subTest(changes=changes):
                        self.assertFalse(independent_plan_witness({**card, **changes}, "r", witness))
                self.assertEqual(original, witness)
        local = {"text": text, "at": "2026-12-04T12:00:00+08:00"}
        original = dict(local)
        self.assertTrue(independent_plan_witness(card, "r", local))
        self.assertFalse(independent_plan_witness({**card, "event_time": "2026-12-05T10:00+09:00"}, "r", local))
        self.assertEqual(original, local)

    def test_utc_witness_tomorrow_after_local_midnight(self):
        from persona_memory.consolidation.atomic import independent_plan_witness
        text = "明天上午十点去医院复查，下午四点去拿干洗衣服"
        witness = {"text": text, "at": "2026-12-04T16:30:00+00:00"}
        original = dict(witness)
        card = plan("r", text.split("，")[0], "10:00去医院复查", "10:00", "2026-12-06")["fields"]
        card["evidence_refs"] = ["r"]
        self.assertTrue(independent_plan_witness(card, "r", witness))
        utc_day = {**card, "event_date": "2026-12-05", "event_time": "2026-12-05T10:00+08:00"}
        self.assertFalse(independent_plan_witness(utc_day, "r", witness))
        self.assertEqual(original, witness)

    def test_utc_rpc_agenda_keeps_active_sibling_after_reschedule(self):
        self.story.at = datetime(2026, 12, 4, 4, 0, tzinfo=timezone.utc)
        self.exercise_compound_update("我明天上午十点去医院复查，下午四点去拿干洗衣服", ("10:00", "16:00"),
                                      ("医院复查", "拿干洗衣服"), "算了，干洗衣服改五点再去", 1, "17:00")
        evidence = self.story.service.store.records(context("source"), "evidence")
        for ref in ("ref-source-1", "ref-source-2"):
            self.assertEqual("2026-12-04T04:00:00+00:00", evidence[ref]["at"])

    def test_utc_morning_agenda_uses_local_calendar(self):
        from persona_memory.retrieval.query import build_query
        self.story.at = datetime(2026, 12, 3, 23, 45, tzinfo=timezone.utc)
        self.exercise_compound_update("我明天上午十点去医院复查，下午四点去拿干洗衣服", ("10:00", "16:00"),
                                      ("医院复查", "拿干洗衣服"), "算了，干洗衣服改五点再去", 1, "17:00")
        def window(query, timestamp):
            return build_query(query, {"at": timestamp})["time_window"]["from_inclusive"]
        self.assertEqual("2026-12-05T00:00:00+08:00", window("我明天有什么安排", self.story.at.isoformat()))
        self.assertEqual("2026-12-04T00:00:00-05:00", window("我明天有什么安排", "2026-12-03T18:45:00-05:00"))
        self.assertEqual("2026-12-03T00:00:00+00:00", window("今天发生了什么", self.story.at.isoformat()))
