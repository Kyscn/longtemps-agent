import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.demo import Story, context, creation
from persona_memory.app.jobs import no_statement


class WorkerShortcutsTest(unittest.TestCase):
    def test_unpunctuated_questions_and_reproaches_have_no_writable_evidence(self):
        from persona_memory.consolidation.grounding import direct_statement
        questions=("有一只可爱的小猫咪叫什么","我晚上吃的什么","你感觉怎么样","我今晚晚饭吃的什么你没说",
                   "我上次讲的那个你咋没提","今天下午和你说过话吗","快递在哪","那个人是谁")
        for i,text in enumerate(questions,1):
            self.assertTrue(no_statement(text),text)
            self.assertFalse(direct_statement(text,text[:3]),text)
            self.append(i,text)
        self.assertIsNone(self.prepare("extract"))
        self.assertFalse(self.story.service.store.records(self.story.worker,"memories"))
        for text in ("我什么都爱吃","我哪天有空都可以","不知道怎么回事，今天特别困","我吃什么都不挑"):
            self.assertFalse(no_statement(text),text)
            self.assertTrue(direct_statement(text,text),text)

    def test_empty_worker_result_recovers_verbatim_object_location_only(self):
        source="木桥课程的备用三脚架放在东侧蓝柜第二层。"
        self.append(1,source)
        self.story.complete(self.prepare("extract"),{"proposals":[]})
        row,=self.story.service.store.records(self.story.worker,"memories").values()
        self.assertEqual((row["kind"],row["body"],row["evidence_refs"]),("fact",source,["day/1"]))

    def test_one_off_story_request_has_no_fact_or_preference_but_mixed_declaration_remains_writable(self):
        from persona_memory.consolidation.grounding import verify_memory
        for i,text in enumerate(("先不聊项目了，给我出个小谜语吧。","请讲一个故事。","再编一则笑话吧"),1):
            self.assertTrue(no_statement(text))
            with self.assertRaisesRegex(ValueError,"one-off conversation request"):
                verify_memory("create",{"kind":"preference"},{"r":[text]},{"r":{"text":text}},None,[])
            self.append(i,text)
        self.assertIsNone(self.prepare("extract"))
        self.assertFalse(self.story.service.store.records(self.story.worker,"memories"))
        for text in ("我平时很喜欢猜谜语。","我昨天买了一本诗集，给我出个谜语吧。","以后开场都给我讲一个笑话。"):
            self.assertFalse(no_statement(text),text)
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.story = Story(Path(root.name))
        self.addCleanup(lambda: self.story.service.close())

    def append(self, n, text, session="day"):
        ref = f"{session}/{n}"
        self.story.append(context(session,n),ref,text,"我听到了。")
        return ref

    def prepare(self, purpose, **extra):
        return self.story.rpc("job.prepare",self.story.worker,{"purpose":purpose,"reason":"auto",**extra})["job"]

    def test_nonwritable_sources_finish_without_model_and_survive_restart(self):
        texts = ("周末好！","谢谢啦。","嗯。","你现在什么心情，为什么","你还好吗？")
        refs = [self.append(i,text) for i,text in enumerate(texts,1)]
        self.assertIsNone(self.prepare("extract"))
        self.story.restart()
        self.assertIsNone(self.prepare("extract"))
        status = self.story.rpc("job.status",self.story.worker,{})
        self.assertEqual((len(refs),0,0),(status["processed"],status["pending"],status["long_term"]))
        rows = list(self.story.service.store.records(self.story.worker,"batches").values())
        settled, = [r for r in rows if r.get("settlement") == "no_user_statement"]
        self.assertEqual(("complete",refs),(settled["status"],settled["source_refs"]))
        audit, = [r for r in rows if r.get("kind") == "proposal_audit"]
        self.assertEqual([],audit["validated"]["proposals"])

    def test_greetings_with_facts_mixed_questions_and_memory_operations_remain_writable(self):
        texts = ("你好，我住在松湾。","我种了一株蓝花。你喜欢吗？","我的车停在北门，你在哪？",
                 "我在想为什么会这样。","什么颜色都可以。","嗯，请记住我喜欢甜汤。","帮我置顶那个。")
        for text in texts:
            self.assertFalse(no_statement(text), text)
        self.append(1,"晚安！")
        self.append(2,texts[2])
        job = self.prepare("extract")
        self.assertEqual(["day/2"],job["source_refs"])

    def test_first_person_question_about_an_earlier_statement_without_a_new_claim(self):
        for text in ("我什么时候说过紫檀木？","我在哪一轮跟你提过备用灯？","我何时告诉过你开场时间？"):
            self.assertTrue(no_statement(text),text)
        for text in ("我什么时候说过？我上周改了门牌。","我在哪一轮说过木桥，现在已经换到西门了。",
                     "我何时说过“我已迁居”？","我什么时候说过木桥这事我已经想起来了。",
                     "我什么时候说过木桥我今天确定了新地址？","他想知道我什么时候说过木桥。"):
            self.assertFalse(no_statement(text),text)
        self.append(1,"我在哪一轮跟你提过备用灯？")
        self.assertIsNone(self.prepare("extract"))
        self.assertEqual(1,self.story.rpc("job.status",self.story.worker,{})["processed"])

    def test_habit_commits_a_shared_behavior_and_only_wakes_for_relevant_new_evidence(self):
        first = "刚才的图例让我理解了顺序。"
        ref = self.append(1,first)
        self.append(2,"嗨。")
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        self.append(3,"上次用颜色标注后我就能看懂图例了。")
        job = self.prepare("profile",profile_kind="habit")
        self.assertEqual({ref,"day/3"},set(job["source_refs"]))
        self.story.complete(job,{"fields":{"scope":"habit","text":"讲解时先标清图例。"},
                                 "evidence_refs":job["source_refs"]})
        entries=self.story.service.store.records(self.story.worker,"profiles")["current"]["entries"]
        self.assertTrue(any(e["text"]=="讲解时先标清图例。" for e in entries))
        self.story.restart()
        self.append(4,"谢谢啦。")
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        extraction = self.prepare("extract")
        self.story.complete(extraction,{"proposals":[creation(ref,first,"event",first,[])]})
        revisit = self.prepare("profile",profile_kind="habit")
        self.assertEqual(set(job["source_refs"]),set(revisit["source_refs"]))
        self.story.complete(revisit,{"fields":{},"evidence_refs":[]})
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        unrelated="车票在柜子的底层。"
        other=self.append(5,unrelated,"tickets")
        self.story.extract("tickets",[creation(other,unrelated,"fact",unrelated,[])])
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        another = self.append(6,"这次的图例比之前清楚多了。")
        self.assertIn(another,self.prepare("profile",profile_kind="habit")["source_refs"])

    def test_single_slot_question_is_independent_of_library_and_keeps_mixed_statements(self):
        questions=["上回木桥摄影课用哪个报名码？","隔壁画坊约在哪个门口见面？","排练用的纸灯收在哪儿？",
                   "西岸画坊的底色是什么颜色？","那个班定在几点集合？"]
        for i,text in enumerate(questions,1):
            self.assertTrue(no_statement(text),text)
            self.append(i,text)
        self.assertIsNone(self.prepare("extract"))
        self.assertEqual({},self.story.service.store.records(self.story.worker,"memories"))
        text="我今天搬家需要哪种箱子？"
        retained=[text,"山庄已经改地址请问在哪儿？","想问木桥摄影课是什么颜色？",
                  "我明天坐船去岛上你在几点出发？","车门已经换了颜色是什么颜色？",
                  "会议时间改成七点了手册放在哪儿？","三号画室在北侧，另一间在哪儿？",
                  "我喜欢蓝纸。备用纸放在哪儿？","“今晚八点”写在哪儿？","两台车各用哪个车位还是何时离开？",
                  "白车在北门卸货用哪个车位？","备用纸放在北门的架子上。"]
        for mixed in retained:
            self.assertFalse(no_statement(mixed),mixed)
        first=self.append(1,text,"transfer")
        self.assertEqual([first],self.prepare("extract")["source_refs"])

    def test_rejected_auto_habit_waits_for_new_evidence_after_restart_but_allows_manual_and_upgrade(self):
        phrase="上次分步说明让我理解了顺序。"
        ref=self.append(1,phrase)
        self.append(2,"图里的分步说明我一下就看懂了。")
        def rejected():
            job=self.prepare("profile",profile_kind="habit")
            self.assertIsNotNone(job)
            self.story.complete(job,{"fields":{},"evidence_refs":["outside"]},error="invalid_input")
            self.story.rpc("job.habit_failed",self.story.worker,{"op_id":"reject-"+job["job_id"],
                           "job_id":job["job_id"],"code":"invalid_input","diagnostic":"来源不符"})
        rejected()
        self.story.restart()
        self.append(3,"你现在什么心情，为什么")
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        self.assertIsNotNone(self.prepare("profile",profile_kind="habit",reason="manual"))
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        with patch("persona_memory.app.jobs.habit_validator_version",return_value="changed"):
            self.assertIsNotNone(self.prepare("profile",profile_kind="habit"))
        extraction=self.prepare("extract")
        self.story.complete(extraction,{"proposals":[creation(ref,phrase,"event",phrase,[])]})
        rejected()  # Newly filed memory, identical source user turns.
        self.append(4,"谢谢。")
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))
        self.append(5,"另一个章节用分步说明也很有帮助。")
        self.assertIsNotNone(self.prepare("profile",profile_kind="habit"))

    def test_auto_habit_requires_independent_unlimited_feedback_with_shared_behavior(self):
        for i,text in enumerate(("今天天气晴。","车票放在了抽屉里。","用图例很有帮助。",
                                 "用图例很有帮助！","别人说：用图例很好懂，喜欢。",
                                 "临时用图例也方便。","以后别用图例，我不喜欢。",
                                 "步行让我更轻松。"),1):
            self.append(i,text)
            self.assertIsNone(self.prepare("profile",profile_kind="habit"),text)
        selected=self.prepare("profile",profile_kind="habit",source_refs=["day/1","day/2"])
        self.assertEqual(selected["source_refs"],["day/1","day/2"])
        self.assertIsNotNone(self.prepare("profile",profile_kind="habit",reason="manual"))
        self.assertIsNone(self.prepare("profile",profile_kind="habit"))

    def test_matching_habit_remains_available_after_twenty_unrelated_turns(self):
        original=self.append(1,"标颜色后我一下就明白了。")
        for i in range(2,24):
            self.append(i,"车站门牌是"+str(i)+"。")
        new=self.append(24,"这次标颜色也很有帮助。")
        self.assertEqual(set(self.prepare("profile",profile_kind="habit")["source_refs"]),{original,new})

    def test_old_memory_newly_linked_to_a_reviewed_feedback_turn_wakes_only_for_new_feedback_links(self):
        fact="图例贴在教室墙上。"
        base=self.append(1,fact,"wall")
        self.story.extract("wall",[creation(base,fact,"event",fact,[])])
        first=self.append(1,"先讲图例让我明白了顺序。")
        second=self.append(2,"用图例解释我很容易跟上。")
        neutral=self.append(3,"明天九点集合。")
        def take():
            return self.prepare("profile",profile_kind="habit")
        job=take()
        self.story.complete(job,{"fields":{},"evidence_refs":[]})
        store=self.story.service.store
        c=self.story.worker
        def link(ref):
            mid,row=next(iter(store.records(c,"memories").items()))
            store.commit(c,{"op_id":"link-"+ref,"expected_epoch":store.current_epoch(c),"changes":[
                {"operation":"upsert","collection":"memories","key":mid,
                 "value":{**row,"evidence_refs":[*row["evidence_refs"],ref]}}]})
        link(first)
        job=take()
        self.assertIsNotNone(job)
        self.assertEqual(set(job["source_refs"]),{first,second})
        self.story.complete(job,{"fields":{},"evidence_refs":[]})
        link(neutral)
        self.assertIsNone(take())

    def test_subconscious_reviews_cache_method_set_and_protocol_across_restart(self):
        def note(n,kind):
            session=f"note{n}"
            text=f"纸盒上印着编号{n}。"
            ref=self.append(1,text,session)
            self.story.extract(session,[creation(ref,text,kind,text,[])])
        def take(**fields):
            return self.prepare("profile",profile_kind="subconscious",**fields)
        note(1,"fact")
        job=take()
        self.assertIn('"evidence_refs":["<来源ref>"]',job["messages"][0]["content"])
        self.story.complete(job,{"fields":{"text":"未引用整理记录。"},"evidence_refs":["outside"]},error="invalid_input")
        failure={"job_id":job["job_id"],"op_id":"sub-failure-"+job["job_id"],
                 "code":"invalid_input","diagnostic":"来源不符"}
        self.story.rpc("job.habit_failed",self.story.worker,failure,error="conflict")
        self.story.rpc("job.subconscious_failed",self.story.worker,failure)
        self.story.restart()
        note(2,"fact")
        self.assertIsNone(take())
        with patch("persona_memory.app.jobs.subconscious_protocol",return_value="upgraded"):
            self.assertIsNotNone(take())
        manual=take(reason="manual",retry_run="manual-1")
        self.story.complete(manual,{"fields":{"text":"整理时核对用户原话。"},"evidence_refs":manual["source_refs"]})
        self.assertIsNone(take(reason="manual",retry_run="manual-1"))
        self.assertIsNone(take())
        note(3,"event")
        new=take()
        self.assertIsNotNone(new)
        self.story.complete(new,{"fields":{},"evidence_refs":[]})
        for n in range(4,8):
            note(n,"fact")
        self.assertIsNone(take())
        with patch("persona_memory.app.jobs.subconscious_protocol",return_value="new-validator"):
            self.assertIsNotNone(take())
        self.assertIsNotNone(take(reason="manual",retry_run="manual-2"))
