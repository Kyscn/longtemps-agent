import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from persona_memory.app.demo import Story, context, creation


class SpeechRecallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.story = Story(Path(temp.name))
        self.addCleanup(lambda:self.story.service.close())

    def clock(self, hour, minute=0, day=1, second=0):
        # The service clock is UTC in production. Construct the fixture in local civil time.
        local = datetime(2026,12,day,hour,minute,second).astimezone()
        self.story.at = local.astimezone(timezone.utc)

    def context(self, session, project="邮局项目", n=1, **fields):
        return {**context(session,n),"project_id":project,"project_name":project,**fields}

    def seed(self):
        self.clock(19,42)
        src = self.context("source")
        quote = "苔灯邮局验收编号是0721。隐藏的无关原话只有这条记录里有。"
        body = "苔灯邮局验收编号是0721。"
        self.story.append(src,"source/1",quote,"模型自己编的袜子故事。")
        self.story.extract("source",[creation("source/1",quote,"fact",body,
                      [("苔灯邮局验收","acceptance_number","0721")],entities=["苔灯邮局"])])
        return next(iter(self.story.service.store.records(src,"memories").values()))

    def ask(self, ctx, ref, question):
        prepared = self.story.prepare(ctx,ref,question)
        checked = self.story.rpc("memory.query",ctx,{"user_event_ref":ref,"query":{"intent":"open"}})
        self.assertEqual(checked["conversation_recall"],prepared["conversation_recall"])
        self.assertEqual(checked["verified_answer"],prepared["verified_answer"])
        return checked["conversation_recall"]

    def test_character_gets_only_grounded_facts_and_explicit_uncertainty(self):
        self.seed()
        self.clock(20)
        self.story.append(self.context("other-activity"),"activity/1","不能当作已整理内容的原话","答复")
        self.clock(21)

        def facts(text, tag):
            return self.story.prepare(self.context(tag, "新项目"),tag+"/q",text)["verified_answer"]

        receipt = facts("我什么时候说过 0721？", "when")
        self.assertEqual(receipt["kind"], "speech")
        self.assertEqual(receipt["status"], "found")
        self.assertEqual(receipt["records"], [{"date": "2026-12-01", "time": "19:42", "relative_day": "今天", "project": "邮局项目",
                                               "summary": "苔灯邮局验收编号是0721。"}])
        different_time = facts("我今天上午说过0721吗？", "earlier")
        self.assertEqual(different_time["status"], "outside_period")
        self.assertEqual(different_time["period"], "上午")
        self.assertEqual(different_time["records"][0]["time"], "19:42")
        for question, tag, status in [
            ("今天晚上我说过月桂吗？", "not-in-notes", "activity_only"),
            ("我什么时候说过雪松？", "unknown", "unverified"),
            ("我什么时候说过这句话？", "ambiguous", "clarify"),
        ]:
            answer = facts(question, tag)
            self.assertEqual((answer["status"], answer["records"]), (status, []), question)

        # Relative dates change at local midnight, even before 24 hours have elapsed.
        for day, expected in ((2, "昨天"), (3, "前天"), (4, None)):
            self.clock(0, 0, day=day)
            past = facts("我什么时候说过0721？", "midnight" + str(day))["records"][0]
            self.assertEqual((past["relative_day"], past["date"], past["time"]),
                             (expected, "2026-12-01", "19:42"))

    def test_daily_and_precise_routes_share_authorized_records_without_workspace_slug(self):
        self.clock(14,9)
        for i,text in enumerate(("我家的小猫咪叫咕噜。","我家的小狗狗叫呼呼。")):
            sid="pets"+str(i)
            ref=sid+"/1"
            self.story.append(self.context(sid,"default-workspace"),ref,text,"嗯。")
            self.story.extract(sid,[creation(ref,text,"fact",text,[])])
        self.clock(21)
        for i,query in enumerate(("我今天下午和你说过话吗","今天下午咱聊了什么","今天下午都聊啥了")):
            p=self.story.prepare(self.context("ask"+str(i)),str(i),query)
            v=p["verified_answer"]
            self.assertEqual(v["render_mode"],"conversational")
            self.assertEqual([(r["speaker"],r["time"],r["period"]) for r in v["records"]],[("user","14:09","下午")]*2)
            self.assertNotIn("default-workspace",str(p))
            self.assertIn("咕噜",p["conversation_recall"])
            self.assertIn("呼呼",p["conversation_recall"])
        for i,ending in enumerate(("你没说","你没有说","你怎么没说","你刚才说","你咋不提")):
            p=self.story.prepare(self.context("detail"+str(i)),str(i),"我今晚吃的什么"+ending)
            self.assertNotIn("conversation_recall",p)
        p=self.story.prepare(self.context("precise"),"pq","我什么时候说过咕噜？")
        self.assertEqual("strict",p["verified_answer"]["render_mode"])

    def test_time_follows_user_speech_across_projects_and_followup_survives_restart(self):
        self.seed()
        self.clock(15,day=2)
        ctx = self.context("other","新工作区")
        q = "我昨天下午是不是和你说过什么？"
        answer = self.ask(ctx,"other/q1",q)
        self.assertIn("无法判断",answer)
        self.story.append(ctx,"other/q1",q,answer)
        self.story.restart()
        follow = self.ask(self.context("other","新工作区",2),"other/q2","那晚上呢？")
        self.assertIn("2026-12-01",follow)
        self.assertIn("19:42",follow)
        self.assertIn("邮局项目",follow)
        self.assertIn("0721",follow)
        self.assertNotIn("隐藏",follow)
        self.assertNotIn("袜子",follow)
        self.assertNotIn("0721",self.ask(self.context("local","新工作区"),"local/q","本项目昨晚我说过什么？"))
        self.assertNotIn("0721",self.ask(self.context("topic","新工作区"),"topic/q","我昨晚说过袜子吗？"))

    def test_unconsolidated_activity_has_no_contents_and_does_not_cross_users(self):
        self.clock(16)
        self.story.append(self.context("unfiled"),"unfiled/1","仅在原聊天存在的私密字符串","答复")
        self.clock(19)
        q = "我今天下午是不是和你说过什么？"
        raw = self.ask(self.context("another"),"another/1",q)
        self.assertIn("有你发言的记录",raw)
        self.assertNotIn("私密字符串",raw)
        unseen = self.ask(self.context("other-user",user_id="another"),"other-user/q",q)
        self.assertIn("无法判断",unseen)
        self.assertNotIn("有你发言的记录",unseen)

    def test_corrected_archived_and_revoked_evidence_cannot_reappear_as_anonymous_activity(self):
        memory = self.seed()
        store = self.story.service.store
        worker = self.story.worker
        self.clock(20,day=2)
        fixed = self.context("correct","新项目")
        q = "请更正苔灯邮局的记录。苔灯邮局验收编号是9281。"
        self.story.prepare(fixed,"correct/1",q)
        reply = self.story.rpc("memory.action",fixed,{"op_id":"correct-speech",
                    "user_event_ref":"correct/1","action":"correct","target_hint":"苔灯邮局",
                    "value":"苔灯邮局验收编号是9281。"})
        self.assertEqual("ready",reply["state"])
        self.story.append(fixed,"correct/1",q,"收到。")
        # Simulate a deployed schema-3 database, including obsolete versions.
        self.story.service.close()
        with closing(sqlite3.connect(self.story.database)) as db:
            db.execute("DROP TABLE memory_speech_refs")
            db.execute("DROP INDEX evidence_speech_time")
            db.execute("PRAGMA user_version=3")
        self.story.service = self.story.open()
        store = self.story.service.store
        old = self.ask(self.context("after-fix"),"after-fix/1","昨晚我说过什么？")
        self.assertIn("无法判断",old)
        self.assertNotIn("0721",old)
        current = store.records(worker,"memories")[memory["memory_id"]]
        reply = self.ask(self.context("read-fix"),"read-fix/1","我今天晚上说过什么？")
        self.assertIn("9281",reply)
        for i, fields in enumerate(({"storage":"archived"},{"status":"revoked","storage":"active"})):
            mid = current["memory_id"]
            store.commit(worker,{"op_id":"hide"+str(i),"expected_epoch":store.role_snapshot(worker)["epoch"],
                         "changes":[{"collection":"memories","key":mid,"operation":"upsert",
                                     "value":{**current,**fields}}]})
            receipt = self.ask(self.context("hidden"+str(i)),"hidden/"+str(i),"今天晚上我说过什么？")
            self.assertIn("无法判断",receipt)
            self.assertNotIn("9281",receipt)

    def test_daypart_boundaries_and_ordinary_conversation(self):
        self.clock(17,59,second=59)
        self.story.append(self.context("unfiled"),"unfiled/1","未整理的下午发言","收到")
        self.clock(18)
        self.seed()
        self.clock(21)
        for i,(query,expected) in enumerate([("今天下午我说过些什么？","有你发言的记录"),
                                               ("今天晚上我说过些什么？","19:42"),
                                               ("但我今天早上和你说过吗？","关键词")]):
            self.assertIn(expected,self.ask(self.context("q"+str(i)),"q/"+str(i),query))
        for i,q in enumerate(["晚上呢？","我今天早上说过这件事情。","今天晚上吃什么？","你今晚和我说过什么？",
                               "今天你想跟我聊件什么小事？","今晚我想跟你聊点什么好呢？","我今天想告诉你一件事，可以吗？"]):
            self.assertNotIn("conversation_recall",self.story.prepare(self.context("no"+str(i)),"no/"+str(i),q))

    def test_when_uses_actual_subject_and_user_only_clues(self):
        self.seed()
        self.clock(21)
        for i,q in enumerate(["我什么时候说过0721？","我给苔灯邮局定编号是什么时候？"]):
            reply = self.ask(self.context("when"+str(i),"新项目"),"when/"+str(i),q)
            self.assertIn("2026-12-01 19:42",reply)
            self.assertIn("邮局项目",reply)
            self.assertIn("0721",reply)
        ctx = self.context("when0","新项目")
        query = "我什么时候说过0721？"
        self.story.append(ctx,"when/0",query,"我在上午见过你晒袜子。")
        confirm = self.ask(self.context("when0","新项目",2),"when/fu","我是上午说的吗？")
        self.assertNotIn("袜子",confirm)
        self.assertIn("上午",confirm)
        self.assertIn("19:42",confirm)
        self.assertIn("0721",confirm)
        self.assertNotIn("0721",self.ask(self.context("unknown"),"unknown/q","我什么时候说过那个口令？"))

    def test_queued_host_message_keeps_utterance_time(self):
        self.clock(19)
        old = datetime(2026,12,1,15,4).astimezone().isoformat()
        ctx = self.context("queued")
        self.story.rpc("turn.prepare",ctx,{"user_event_ref":"queued/1","user_text":"下午留下的字条",
                       "recent_public":[],"user_spoken_at":old})
        self.story.append(ctx,"queued/1","下午留下的字条","收到")
        self.clock(21)
        self.assertIn("有你发言的记录",self.ask(self.context("read1"),"read/1","我今天下午说过些什么？"))
        self.assertIn("无法判断",self.ask(self.context("read2"),"read/2","我今天晚上说过些什么？"))

    def test_legacy_and_merged_summaries_only_report_current_speaker_evidence(self):
        memory = self.seed()
        self.clock(20,18)
        self.story.append(self.context("second-source"),"second/1","今天刚路过一所学校。","收到。")
        self.clock(21)
        store,worker = self.story.service.store,self.story.worker
        for i,refs in enumerate((["source/1"],["source/1","second/1"])):
            # Even a single source reference must not certify invented prose. The
            # actual number is recoverable from its own evidenced attribute.
            store.commit(worker,{"op_id":"mixed-summary-"+str(i),"expected_epoch":store.role_snapshot(worker)["epoch"],
                         "changes":[{"collection":"memories","key":memory["memory_id"],"operation":"upsert",
                                     "value":{**memory,"evidence_refs":refs,"body":"验收编号已确认，还说秘密纸船看星星。"}}]})
            overview = self.ask(self.context("overview"+str(i),"新项目"),"overview/"+str(i),"我今天晚上说过什么？")
            self.assertIn("19:42",overview)
            self.assertIn("苔灯邮局",overview)
            self.assertIn("0721",overview)
            for secret in ("秘密纸船","看星星","隐藏","20:18"):
                self.assertNotIn(secret,overview)
            time = self.ask(self.context("verified"+str(i)),"verified/"+str(i),"我什么时候说过0721？")
            self.assertIn("19:42",time)
            self.assertNotIn("20:18",time)
            unknown = self.ask(self.context("unverified"+str(i)),"unverified/"+str(i),"我什么时候说过秘密纸船？")
            self.assertIn("没找到",unknown)
            self.assertNotIn("19:42",unknown)

    def test_time_inside_a_quotation_belongs_to_its_contents(self):
        self.clock(19,42)
        src = self.context("source")
        q = "昨天上午去了松桥面馆。"
        self.story.append(src,"source/1",q,"收到。")
        self.story.extract("source",[creation("source/1",q,"event",q,
                      [("meal","venue_name","松桥面馆")],entities=["松桥面馆"])])
        self.clock(21)
        reply = self.ask(self.context("look"),"look/1","我什么时候说过「昨天上午去了松桥面馆」？")
        self.assertIn("2026-12-01 19:42",reply)
        self.assertIn("昨天上午去了松桥面馆",reply)

    def test_personal_speech_carries_only_a_literal_user_sentence(self):
        self.clock(19)
        for i, (witness, body, topic, expected) in enumerate([
            ("我最爱戴黄雨衣？我最爱戴黄雨衣！！别把下一句带进去。", "我最爱戴黄雨衣。", "黄雨衣", "我最爱戴黄雨衣！！"),
            ("你叫我小竹", "你叫我小竹。", "小竹", "你叫我小竹"),
            ("我把冬青项目的编号定为「0162」！", "我说过冬青的编号是0162。", "0162", None),
        ]):
            sid = "source-personal-" + str(i)
            ref = sid + "/1"
            self.story.append(self.context(sid),ref,witness,"收到。")
            quote = expected if expected is not None else "编号定为「0162」"
            self.story.extract(sid,[creation(ref,quote,"fact",body,
                                 [("冬青项目" if topic=="0162" else topic,"编号" if topic=="0162" else "事项",topic)],
                                 entities=[topic])])
            self.clock(20+i)
            tag = "check-personal-" + str(i)
            facts = self.story.prepare(self.context(tag),tag+"/1","我什么时候说过"+topic+"？")["verified_answer"]
            self.assertEqual(facts["status"], "found")
            self.assertEqual(facts["records"][0].get("user_sentence"), expected)
