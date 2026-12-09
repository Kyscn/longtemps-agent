import json
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from persona_memory.app.common import instant
from persona_memory.app.demo import Story, context, creation
from persona_memory.app.inner_life import MOOD_FILE, WILL_FILE


def replace(*entries):
    return {"response":"replace", "feelings":[
        {"cue":cue,"label":label,"intensity":strength,"persona_pace":pace,"persona_quote":quote}
        for cue,label,strength,pace,quote in entries]}


class MoodDynamicsTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.s = Story(Path(root.name))
        self.addCleanup(lambda:self.s.service.close())
        self.start = self.s.at

    def publish(self, role, text):
        worker = dict(self.s.worker,role_id=role)
        self.s.rpc("job.prepare",worker,{"purpose":"profile"})
        directory = self.s.workspace / "角色资料" / role
        (directory/"人设/初始设定/初始人设.md").write_text(text,encoding="utf8")
        job = self.s.rpc("job.prepare",worker,{"purpose":"profile"})["job"]
        self.s.rpc("job.complete",worker,{"job_id":job["job_id"],"op_id":"publish-"+job["job_id"],
                   "output":{"fields":{"text":text,"directions":[]},"evidence_refs":job["source_refs"]}})
        self.s.rpc("maintenance.run",worker,{"reason":"manual"})
        return directory

    def start_round(self, role, sid, n, text):
        ctx = dict(context(sid,n),role_id=role)
        ref = f"{sid}/{n}"
        result = self.s.rpc("turn.prepare",ctx,{"user_event_ref":ref,"user_text":text,"recent_public":[],
                            "with_inner_state":True,"allow_direct_answer":True})
        return ctx,ref,text,result

    def finish(self, turn, review, preview=None):
        ctx,ref,text,result = turn
        job = result.get("emotion_job") or result["emotion_review_job"]
        if preview:
            self.s.rpc("emotion.propose",ctx,{"user_event_ref":ref,"job_id":job["job_id"],"output":preview})
        payload = {"op_id":"finish-"+ref,"user_event_ref":ref,"user_text":text,
                   "assistant_event_ref":ref+"-reply","assistant_text":"我听到了。","completed_at":self.s.at.isoformat()}
        if review is not None:
            payload["emotion_review"]={"job_id":job["job_id"],"output":review}
        self.s.rpc("turn.append",ctx,payload)
        return payload

    def lab(self, role, at=None):
        return self.s.rpc("lab.preview",dict(self.s.worker,role_id=role),
                          {"dataset":"current","at":(at or self.s.at).isoformat()})

    def test_same_trigger_across_roles_uses_published_profile_for_its_own_clock(self):
        for role,name,trait,pace,minutes in (
                ("role-a","杏枝","挨了批评通常很快就能释怀","较快",78),
                ("role-b","青槐","受了委屈会在心里反复回想","较慢",204)):
            path = self.publish(role,"我叫"+name+"。"+trait+"。")
            turn = self.start_round(role,role,1,"你个笨猫。")
            context_text = json.loads(turn[3]["emotion_job"]["messages"][1]["content"])["角色"]
            self.assertIn(trait,context_text)
            self.finish(turn,replace(("贬低","委屈",2,pace,trait)))
            cause, = self.lab(role)["emotion_causes"]
            self.assertEqual((cause["quote"], cause["decay"]["half_life_minutes"]),("你个笨猫",minutes))
            self.assertEqual(cause["decay"]["persona_quote"],trait)
            self.assertAlmostEqual((instant(cause["decay"]["fades_at"])-self.start).total_seconds()/60,
                                   minutes*2.15200309,places=4)
            file = path/MOOD_FILE
            before = file.read_bytes()
            self.assertIn(f"每 {minutes} 分钟减半",before.decode())
            self.assertEqual(self.lab(role,self.start+timedelta(minutes=minutes))["emotion_causes"][0]["decay"]["remaining_strength"],1)
            self.assertEqual(file.read_bytes(),before)
        self.s.restart()
        self.s.at += timedelta(hours=3)
        for role,label in (("role-a","平静"),("role-b","委屈")):
            answer = self.start_round(role,role+"-other",1,"你现在什么心情，为什么？")[3]
            self.assertIn(label,answer["verified_answer"]["content"])

    def test_review_gate_retains_quiet_active_ease_but_skips_calm_and_protected(self):
        self.publish("role-a","我叫杏枝。")
        calm = self.start_round("role-a","gate",1,"嗯。")
        self.assertIn("emotion_review_job",calm[3])
        self.assertIs(calm[3]["emotion_review_required"],False)
        self.finish(calm,None)
        cue = self.start_round("role-a","gate",2,"你个笨猫。")
        self.assertIs(cue[3]["emotion_review_required"],True)
        self.finish(cue,replace(("贬低","委屈",2,"常规","")))
        self.s.at += timedelta(minutes=10)
        protected = self.start_round("role-a","gate",3,"你现在什么心情，为什么？")
        self.assertIs(protected[3]["emotion_review_required"],False)
        self.finish(protected,None)
        cause, = self.lab("role-a")["emotion_causes"]
        self.assertEqual("gate/2",cause["ref"])
        self.assertLess(cause["decay"]["remaining_strength"],2)
        quiet = self.start_round("role-a","gate",4,"嗯。")
        self.assertIs(quiet[3]["emotion_review_required"],True)
        self.finish(quiet,{"decision":"ease"})
        self.assertEqual("缓和",self.lab("role-a")["emotion_review"]["action"])

    def test_declined_rejected_and_confirmed_feelings_are_distinguishable_across_chats(self):
        self.publish("role-a","我叫杏枝。")
        text = "这都记不住，你个笨猫"
        turn = self.start_round("role-a","direct",1,text)
        self.finish(turn,{"decision":"hold"})
        lab = self.lab("role-a")
        self.assertEqual(lab["emotion_causes"],[])
        self.assertIn("本轮提供了直接发言",lab["emotion_review"]["detail"])
        self.assertNotIn("贬低",lab["emotion_review"]["detail"])  # A hold did not classify the utterance.
        self.assertIn("复核选择维持",lab["emotion_review"]["detail"])
        self.s.at += timedelta(seconds=30)
        missed = self.start_round("role-a","direct",2,text)
        self.finish(missed,{"decision":"confirm"})
        self.assertIn("没有可确认的预判",self.lab("role-a")["emotion_review"]["detail"])
        self.s.at += timedelta(seconds=30)
        rejected = self.start_round("role-a","direct",3,text)
        self.finish(rejected,replace(("故事","委屈",2,"常规","")))
        self.assertIn("校验失败",self.lab("role-a")["emotion_review"]["detail"])
        self.s.at += timedelta(seconds=30)
        judged = self.start_round("role-a","direct",4,text)
        self.finish(judged,{"decision":"confirm"},{"decision":[{"cue":"贬低","label":"委屈","intensity":2}]})
        self.s.restart()
        self.s.at += timedelta(seconds=30)
        fresh = self.start_round("role-a","new-chat",1,"你现在什么心情？")[3]
        cause, = fresh["emotion_causes"]
        self.assertEqual((cause["ref"],cause["label"],cause["quote"]),("direct/4","委屈","你个笨猫"))

    def test_weaker_opposite_wins_immediately_preserves_independent_feeling_and_source(self):
        self.publish("role-a","我叫杏枝。")
        bad = self.start_round("role-a","one",1,"你个笨猫。")
        self.finish(bad,replace(("贬低","委屈",2,"常规",""),("贬低","不安",3,"常规","")))
        self.s.at += timedelta(minutes=10)
        good = self.start_round("role-a","two",1,"我相信你。")
        decision = replace(("安抚","安心",1,"较慢","别人的人设"))
        job = good[3]["emotion_job"]
        now = self.s.rpc("emotion.propose",good[0],{"job_id":job["job_id"],"user_event_ref":good[1],"output":decision})
        self.assertEqual({c["label"] for c in now["emotion_causes"]},{"安心","委屈"})
        self.assertIn("不安",self.lab("role-a")["emotion_text"])  # preview only
        payload = self.finish(good,{"response":"confirm"})
        self.s.rpc("turn.append",good[0],payload)
        self.s.restart()
        causes = {c["label"]:c for c in self.lab("role-a")["emotion_causes"]}
        self.assertEqual(set(causes),{"安心","委屈"})
        self.assertEqual((causes["安心"]["ref"],causes["委屈"]["ref"]),("two/1","one/1"))
        self.assertFalse(causes["安心"]["decay"]["persona_backed"])
        latest = self.start_round("role-a","three",1,"你个笨猫。对不起。")
        self.finish(latest,replace(("道歉","释然",1,"常规",""),("贬低","委屈",3,"常规","")))
        self.assertNotIn("委屈",self.lab("role-a")["emotion_text"])
        self.assertIn("释然",self.lab("role-a")["emotion_text"])
        latest = self.start_round("role-a","three",2,"我相信你。你个笨猫。不过，我相信你。")
        self.finish(latest,replace(("贬低","不安",3,"常规",""),("安抚","安心",1,"常规","")))
        self.assertNotIn("不安",self.lab("role-a")["emotion_text"])
        self.assertIn("安心",self.lab("role-a")["emotion_text"])

    def test_quiet_rounds_ease_or_hold_without_restarting_the_natural_clock(self):
        self.publish("role-a","我叫杏枝。")
        initial = replace(("贬低","委屈",3,"常规",""))
        self.finish(self.start_round("role-a","main",1,"你个笨猫。"),{"response":"hold"},preview=initial)
        original = self.lab("role-a")["emotion_causes"][0]["decay"]
        self.s.at += timedelta(minutes=30)
        idle = self.start_round("role-a","main",2,"接下来呢？")
        self.assertIn("emotion_review_job",idle[3])
        self.finish(idle,{"response":"ease"})
        lab = self.lab("role-a")
        eased = lab["emotion_causes"][0]["decay"]
        self.assertEqual(lab["emotion_review"]["action"],"缓和")
        self.assertEqual(instant(eased["fades_at"]),instant(original["fades_at"])-timedelta(minutes=120))
        self.assertEqual(self.lab("role-a",self.start)["emotion_causes"][0]["decay"]["remaining_strength"],3)
        self.s.at += timedelta(minutes=15)
        self.finish(self.start_round("role-a","main",3,"你现在什么心情，为什么？"),{"response":"hold"})
        self.assertEqual(eased["fades_at"],self.lab("role-a")["emotion_causes"][0]["decay"]["fades_at"])
        self.finish(self.start_round("role-a","main",4,"把淡去时间调整为一百天。"),initial)
        self.assertEqual(self.lab("role-a")["emotion_review"]["mode"],"自然衰减")
        self.s.at = instant(eased["fades_at"]) + timedelta(seconds=1)
        self.finish(self.start_round("role-a","main",5,"再聊一会儿吧。"),None)
        self.assertFalse(self.lab("role-a")["emotion_causes"])

    def test_news_can_resolve_a_worry_about_the_same_event_and_keep_another_feeling(self):
        self.publish("role-a","我叫杏枝。")
        self.finish(self.start_round("role-a","first",1,"你个笨猫。"),replace(("贬低","委屈",2,"常规","")))
        self.s.at += timedelta(minutes=1)
        self.finish(self.start_round("role-a","first",2,"我生病了。"),replace(("困难","担心",2,"常规","")))
        self.s.at += timedelta(minutes=1)
        recovered = self.start_round("role-a","second",1,"我康复了。")
        sources = json.loads(recovered[3]["emotion_job"]["messages"][1]["content"])["既有感受的来源"]
        self.assertEqual({row["情绪"]:row["原话摘录"] for row in sources},{"委屈":"你个笨猫","担心":"我生病"})
        news = replace(("好消息","欣慰",1,"常规",""))
        news["feelings"][0]["resolves"] = ["担心","不存在的情绪"]
        self.finish(recovered,news)
        causes = {cause["label"]:cause["ref"] for cause in self.lab("role-a")["emotion_causes"]}
        self.assertEqual(causes,{"委屈":"first/1","欣慰":"second/1"})

    def paired_event_replay(self):
        self.publish("role-a","我叫杏枝。")
        text = "关于阁楼钥匙，你又记错了。"
        turn = self.start_round("role-a","original",1,text)
        self.finish(turn, replace(("责备","委屈",2,"常规","")))
        self.s.extract("original",[creation(turn[1],text,"event",text,[])])
        self.s.maintain()
        original = self.s
        start, = self.lab("role-a")["emotion_causes"]
        self.assertEqual((start["event_ref"],start["ref"]),("original/1","original/1"))
        result = {"initial":start, "branches":{}}
        with tempfile.TemporaryDirectory() as tmp:
            original.service.close()
            try:
                for name in ("clarification", "independent_news"):
                    shutil.copytree(original.root,Path(tmp)/name)
            finally:
                original.service = original.open()
            for name,utterance,key,label in (
                    ("clarification","关于阁楼钥匙，是我误会你了。","澄清","释然"),
                    ("independent_news","我今天的面试成功了。","好消息","开心")):
                branch = Story(Path(tmp)/name)
                self.s = branch
                try:
                    branch.at = self.start + timedelta(minutes=25)
                    turn = self.start_round("role-a",name,1,utterance)
                    proposal = replace((key,label,2,"常规",""))
                    # Even a worker that requests the old ref on BOTH branches
                    # cannot erase it with unrelated good news.
                    proposal["feelings"][0]["resolves"]=[start["event_ref"]]
                    self.finish(turn,proposal)
                    branch.restart()
                    causes = self.lab("role-a")["emotion_causes"]
                    labels = {c["label"]:c for c in causes}
                    self.assertEqual(labels[label]["ref"], turn[1])
                    self.assertIn(labels[label]["quote"], utterance)
                    if name == "clarification":
                        self.assertEqual(set(labels), {"释然"})
                        self.assertEqual(labels[label]["event_ref"],start["event_ref"])
                    else:
                        self.assertEqual(set(labels), {"开心","委屈"})
                        self.assertEqual(labels[label]["event_ref"],turn[1])
                        old = labels["委屈"]
                        self.assertEqual((old["ref"],old["at"],old["decay"]["fades_at"]),
                                         (start["ref"],start["at"],start["decay"]["fades_at"]))
                        self.assertNotEqual(old["decay"]["fades_at"],labels[label]["decay"]["fades_at"])
                    branch.at += timedelta(days=1)
                    revisit = self.start_round("role-a","next-day",1,
                        "「关于阁楼钥匙，你又记错了」这句话最早是谁说的？")[3]
                    self.assertTrue(any("阁楼钥匙" in item["text"] for item in revisit["public_items"]))
                    self.assertEqual(revisit["emotion_causes"], [])
                    self.assertIn("平静",revisit["emotion_text"])
                    result["branches"][name] = {"utterance":utterance, "causes":causes,
                        "next_day_memory":revisit["public_items"], "next_day_mood":revisit["emotion_text"]}
                finally:
                    branch.service.close()
                    self.s = original
        return result

    def test_shared_snapshot_repair_and_independent_good_news_keep_event_sources_and_clocks(self):
        self.paired_event_replay()

    def test_repeated_labels_are_unique_and_opposites_merge_only_within_their_own_event(self):
        from persona_memory.app.mood_dynamics import combine
        for earlier in ("难过","开心"):
            old = {"label":earlier,"ref":"first-utterance"}
            new = {"label":"开心","ref":"second-utterance"}
            with self.subTest(earlier=earlier):
                self.assertEqual(combine([new],[old]), [new] if earlier==new["label"] else [new,old])
                linked = {**new, "event_ref":old["ref"]}
                self.assertEqual(combine([linked],[old]), [linked])

    def test_independently_published_highest_will_changes_duration_for_the_same_profile(self):
        path = self.publish("role-a","我叫杏枝。")
        choice = replace(("感谢","温暖",2,"常规",""))
        self.finish(self.start_round("role-a","before",1,"谢谢你。"),choice)
        self.assertEqual(self.lab("role-a")["emotion_causes"][0]["decay"]["half_life_minutes"],120)
        for i,text in enumerate(("你做得真好。","有你真好。","我为你骄傲。")):
            self.s.at += timedelta(days=1)
            sid = f"care-{i}"
            ref = sid+"/1"
            self.s.append(context(sid),ref,text,"我听到了。")
            self.s.extract(sid,[creation(ref,text,"event",text,[])])
        job = self.s.job("profile",profile_kind="subconscious")
        self.s.complete(job,{"fields":{"text":"区分经历。","method":"区分经历","recovery_policy":"及时回稳"},
                             "evidence_refs":job["source_refs"]})
        self.s.restart()
        turn = self.start_round("role-a","after",1,"谢谢你。")
        self.assertIn("及时回稳",turn[3]["emotion_job"]["messages"][0]["content"])
        self.assertIn("及时回稳",(path/WILL_FILE).read_text(encoding="utf8"))
        self.finish(turn,choice)
        decay = self.lab("role-a")["emotion_causes"][0]["decay"]
        self.assertEqual((decay["persona"],decay["will"],decay["half_life_minutes"]),("常规","较快",102))
        self.finish(self.start_round("role-a","after",2,"谢谢你。"),choice,preview=choice)
        decay = self.lab("role-a")["emotion_causes"][0]["decay"]
        self.assertEqual((decay["repeated"],decay["half_life_minutes"],decay["remaining_strength"]),(True,120,3))

    def test_idle_clock_updates_file_without_a_turn_and_keeps_legacy_expiry(self):
        directory = self.publish("role-a","我叫杏枝。")
        self.finish(self.start_round("role-a","main",1,"你个笨猫。"),replace(("贬低","委屈",3,"常规","")))
        store = self.s.service.store
        ctx = dict(self.s.worker,at=self.s.at.isoformat())
        old = store.role_mind(ctx)["mood"]
        old["items"][0].pop("decay")
        store.commit(ctx,{"op_id":"legacy","expected_epoch":store.current_epoch(ctx),"changes":[
            {"collection":"subconscious","key":"mood","operation":"upsert","value":old}]})
        self.s.restart()
        store = self.s.service.store
        epoch = store.current_epoch(ctx)
        cause, = self.lab("role-a")["emotion_causes"]
        self.assertTrue(cause["decay"]["legacy"])
        next_change = instant(self.s.rpc("emotion.refresh",self.s.worker,{})["next_change_at"])
        self.assertLess(next_change,instant(cause["decay"]["fades_at"]))
        self.s.at=next_change+timedelta(seconds=1)
        self.s.rpc("emotion.refresh",self.s.worker,{})
        self.assertIn("委屈（明显）",(directory/MOOD_FILE).read_text(encoding="utf8"))
        self.s.at=instant(cause["decay"]["fades_at"])+timedelta(seconds=1)
        self.assertIsNone(self.s.rpc("emotion.refresh",self.s.worker,{})["next_change_at"])
        self.assertIn("平静",(directory/MOOD_FILE).read_text(encoding="utf8"))
        self.assertEqual(store.current_epoch(ctx),epoch)
        self.assertEqual(len(store.records(ctx,"turns")),1)
        self.s.rpc("emotion.refresh",context("main"),{},error="denied")

    def test_late_review_from_an_older_chat_does_not_resurrect_an_opposite(self):
        self.publish("role-a","我叫杏枝。")
        earlier = self.start_round("role-a","slow-chat",1,"你个笨猫。")
        bad = replace(("贬低","不安",3,"常规",""))
        self.s.at += timedelta(seconds=2)
        self.finish(self.start_round("role-a","other-chat",1,"我相信你。"),replace(("安抚","安心",1,"常规","")))
        self.s.at += timedelta(seconds=2)
        self.finish(earlier,bad)
        cause, = self.lab("role-a")["emotion_causes"]
        self.assertEqual((cause["label"],cause["ref"]),("安心","other-chat/1"))

    def test_concurrent_quiet_chat_does_not_erase_a_pending_grounded_feeling(self):
        self.publish("role-a","我叫杏枝。")
        earlier = self.start_round("role-a","slow-chat",1,"你个笨猫。")
        self.s.at += timedelta(seconds=2)
        self.finish(self.start_round("role-a","quiet-chat",1,"接下来呢？"),{"response":"confirm"})
        self.assertEqual(self.lab("role-a")["emotion_review"]["mode"],"回合复核")
        self.s.at += timedelta(seconds=2)
        self.finish(earlier,replace(("贬低","委屈",2,"常规","")))
        cause, = self.lab("role-a")["emotion_causes"]
        self.assertEqual((cause["label"],cause["ref"],instant(cause["at"])),("委屈","slow-chat/1",self.start))
