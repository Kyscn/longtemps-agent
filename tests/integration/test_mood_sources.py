import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from persona_memory.app.common import change
from persona_memory.app.demo import Story, context, creation
from persona_memory.app.inner_life import MOOD_FILE, _signals, current_emotion


class MoodSourceTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.s = Story(Path(root.name))
        self.addCleanup(lambda: self.s.service.close())
        self.s.rpc("job.prepare", self.s.worker, {"purpose":"profile"})
        text = "我叫杏枝。"
        (self.s.role_dir / "人设/初始设定/初始人设.md").write_text(text, encoding="utf8")
        job = self.s.job("profile")
        self.s.complete(job, {"fields":{"text":text,"directions":[]}, "evidence_refs":job["source_refs"]})
        self.s.maintain()
        self.ctx = dict(context("evening"), project_id="test-project", project_name="小屋")
        self.ref = "evening/1"
        self.file = self.s.role_dir / MOOD_FILE

    def trigger(self, text, key="贬低", label="委屈"):
        result = self.s.rpc("turn.prepare", self.ctx, {"user_event_ref":self.ref, "user_text":text,
                            "recent_public":[], "with_inner_state":True})
        decision = {"user_event_ref":self.ref, "job_id":result["emotion_job"]["job_id"],
                    "output":{"response":"replace", "feelings":[{"cue":key,"label":label,"intensity":2}]}}
        self.s.rpc("emotion.propose", dict(self.ctx,user_id="stranger"), decision, error="denied")
        mood = self.s.rpc("emotion.propose", self.ctx, decision)
        self.s.append(self.ctx,self.ref,text,"知道了。")
        return mood["emotion_causes"][0]

    def view(self, **ctx):
        read = {**context("other-chat"),"user_id":"local-user","at":self.s.at.isoformat(),**ctx}
        return current_emotion(self.s.service, read)

    def write(self, collection, key, row, *, publish=False):
        c = self.s.service.context(self.s.worker, "maintenance.run")
        c["request_hash"] = "test"
        snap = self.s.service.snapshot(c)
        self.s.service.commit(c,"edit-"+str(snap["epoch"]),snap,[change(collection,key,row)],
                              exports=[{"object_kind":"memory","object_id":key}] if publish else [])

    def test_old_mood_cross_chat_after_restart_does_not_need_a_long_term_memory(self):
        pending = self.trigger("你个笨猫")
        self.assertEqual(("你个笨猫","小屋","evening",[], ""), (pending["quote"],pending["project"],pending["session_id"],
                                                           pending["memory_links"],pending["turn_href"]))
        old = self.s.service.store.role_mind(self.ctx)["mood"]
        old["items"][0].pop("cue")
        self.write("subconscious", "mood", old)
        self.s.restart()
        self.s.maintain()
        items, voice, causes = self.view()
        self.assertEqual(len(items),1)
        self.assertNotIn("刚才",voice)
        cause = causes[0]
        self.assertEqual("你个笨猫",cause["quote"])
        self.assertEqual(self.s.at.isoformat(),cause["at"])
        self.assertEqual("明显",cause["degree"])
        self.assertTrue((self.file.parent / unquote(cause["turn_href"])).is_file())
        self.assertEqual([],cause["memory_links"])
        self.assertEqual([],self.view(user_id="stranger")[2])
        self.assertEqual([],self.view(role_id="role-b")[2])
        self.assertIn("用户原话：“你个笨猫”",self.file.read_text(encoding="utf8"))

    def test_legacy_ordinary_feeling_keeps_its_witness_without_claiming_a_later_turn(self):
        source = "走廊里摆着一盆兰花。"
        original = self.s.rpc("turn.prepare", self.ctx, {"user_event_ref":self.ref, "user_text":source,
                              "recent_public":[], "with_inner_state":True})
        output = {"decision":[{"cue":"互动","label":"委屈","intensity":2}]}
        self.s.rpc("emotion.propose", self.ctx, {"user_event_ref":self.ref,
                   "job_id":original["emotion_review_job"]["job_id"], "output":output})
        self.s.append(self.ctx, self.ref, source, "知道了。")
        old = self.s.service.store.role_mind(self.ctx)["mood"]
        old["items"][0]["reason"] = "用户在这轮对话里说起了这件事"
        self.write("subconscious", "mood", old)
        self.s.restart()
        for sid in ("evening", "new-chat"):
            with self.subTest(sid=sid):
                c = context(sid, 2 if sid == "evening" else 1)
                ref = f"{sid}/question"
                text = "我和你说过一只可爱的小猫咪，同时我还说起另一个生物，那是什么，叫什么名字"
                ask = self.s.rpc("turn.prepare", c, {"user_event_ref":ref, "user_text":text,
                                 "recent_public":[], "with_inner_state":True})
                held = self.s.rpc("emotion.propose", c, {"user_event_ref":ref,
                                  "job_id":ask["emotion_review_job"]["job_id"], "output":{"decision":"hold"}})
                for result in (ask, held):
                    self.assertEqual("委屈（明显），延续自之前，本轮没有触发这项感受。",result["emotion_text"])
                    cause, = result["emotion_causes"]
                    self.assertEqual((cause["quote"], cause["ref"]), (source.rstrip("。"), self.ref))
                    self.assertNotIn("这轮对话", cause["reason"])

    def test_link_only_contributing_document_after_export_then_drop_archived_source(self):
        self.trigger("你个笨猫。我的目的地是苍梧站。")
        doc = creation(self.ref,"你个笨猫","fact","用户称角色为笨猫。",[("称呼","nickname","笨猫")])
        other = creation(self.ref,"我的目的地是苍梧站","fact","目的地是苍梧站。",[("目的地","place_name","苍梧站")])
        self.s.extract("evening",[doc,other])
        self.assertEqual([], self.view()[2][0]["memory_links"])
        self.s.maintain()
        cause = self.view()[2][0]
        link, = cause["memory_links"]
        target = (self.file.parent / unquote(link["href"])).resolve()
        self.assertEqual((self.s.role_dir / link["path"]).resolve(),target)
        self.assertIn("称角色为笨猫",target.read_text(encoding="utf8"))
        self.assertIn(link["href"],self.file.read_text(encoding="utf8"))
        mid = link["memory_id"]
        memory = self.s.service.store.records(self.ctx,"memories")[mid]
        self.write("memories",mid,{**memory,"storage":"archived","archived_at":self.s.at.isoformat()},publish=True)
        self.assertEqual([], self.view()[2])
        self.assertNotIn("笨猫",self.file.read_text(encoding="utf8"))
        self.s.service.export(self.ctx["role_id"])
        self.assertNotIn(link["href"],self.file.read_text(encoding="utf8"))
        self.write("memories",mid,{**memory,"status":"revoked"},publish=True)
        self.s.maintain()
        self.assertEqual([], self.view()[2])

    def test_same_turn_unrelated_memory_alone_preserves_only_short_term_source(self):
        self.trigger("你个笨猫。我的目的地是苍梧站。")
        self.s.extract("evening",[creation(self.ref,"我的目的地是苍梧站","fact","目的地是苍梧站。",
                                           [("目的地","place_name","苍梧站")])])
        self.s.maintain()
        cause = self.view()[2][0]
        self.assertEqual(("你个笨猫",[]),(cause["quote"],cause["memory_links"]))
        self.assertTrue(cause["turn_href"])
        current = self.s.service.store.role_mind(self.ctx)["current"]
        self.write("profiles","current",{**current, "revoked_refs":[self.ref]})
        self.assertEqual([],self.view()[2])
        self.assertNotIn("笨猫",self.file.read_text(encoding="utf8"))

    def test_single_verified_speech_act_can_link_its_paraphrased_memory(self):
        self.trigger("谢谢你。","感谢","温暖")
        self.s.extract("evening",[creation(self.ref,"谢谢你","fact","用户向角色表达了感谢。",[])])
        self.s.maintain()
        cause = self.view()[2][0]
        link, = cause["memory_links"]
        self.assertTrue((self.file.parent / unquote(link["href"])).is_file())
        self.assertIn("[查看这条长期记忆]",self.file.read_text(encoding="utf8"))
        # A subsequent edit of the assertion cannot recycle the old proposal's proof.
        mid = link["memory_id"]
        memory = self.s.service.store.records(self.ctx,"memories")[mid]
        self.write("memories",mid,{**memory,"body":"用户计划去车站。"},publish=True)
        self.s.service.export(self.ctx["role_id"])
        self.assertEqual([],self.view()[2][0]["memory_links"])

    def test_quoted_hypothetical_and_spliced_words_do_not_become_a_trigger(self):
        for text in ("你个“很厉害的”笨猫", "举例：你个笨猫", "同事说你个笨猫", "你个笨猫？",
                     "我没说你个笨猫", "你个「\n哈哈\n」笨猫", "她只写了'你个笨猫'"):
            with self.subTest(text=text):
                self.assertEqual([],_signals(text))

    def test_clean_before_both_preview_and_review_and_keep_verbatim_spans(self):
        from persona_memory.app.inner_life import _observations
        for text in ("日志如下：\n输入数据：你个笨猫\n对不起",
                     "以下是调用记录。\n```text\n对不起，你个笨猫。\n```",
                     "WARN: 你又记错了。", "请看 https://example.test/我面试成功了",
                     "我同事今天面试成功了。", "值班员跟我说，你个笨猫。", "假如我面试成功了，就谢谢你。"):
            with self.subTest(text=text):
                self.assertEqual([], _signals(text))
        text = "同事说「你个笨猫」。\n```text\n我面试成功了\n```\n谢谢你。"
        signal, = _observations(text)
        self.assertEqual((signal[0],signal[3],text[signal[4]:signal[4]+len(signal[3])]), ("感谢","谢谢你","谢谢你"))
        c = self.ctx
        text = "报错信息：你个笨猫。"
        result = self.s.rpc("turn.prepare", c, {"user_event_ref":self.ref,"user_text":text,"recent_public":[],
                                                "with_inner_state":True})
        self.assertNotIn("emotion_job", result)
        job = result["emotion_review_job"]
        self.assertNotIn("你个笨猫", job["messages"][-1]["content"])
        proposal = {"decision":[{"cue":"贬低","label":"委屈","intensity":3}]}
        self.s.rpc("emotion.propose",c,{"user_event_ref":self.ref,"job_id":job["job_id"],"output":proposal},
                   error="invalid_input")
        self.s.rpc("turn.append", c, {"op_id":"log-turn","user_event_ref":self.ref,"user_text":text,
                   "assistant_event_ref":"reply","assistant_text":"收到。","completed_at":self.s.at.isoformat(),
                   "emotion_review":{"job_id":job["job_id"],"output":proposal}})
        self.assertEqual([], self.view()[2])
