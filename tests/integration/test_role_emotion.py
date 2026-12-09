from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from persona_memory.app.demo import Story, context, creation
from persona_memory.app.inner_life import MOOD_FILE, WILL_FILE, review_will
from persona_memory.app.common import digest


class EmotionTests(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.story=Story(Path(root.name))
        self.addCleanup(lambda:self.story.service.close())
        s=self.story
        s.rpc("job.prepare",s.worker,{"purpose":"profile"})
        text="我叫杏枝。说话很轻。"
        (s.role_dir/"人设/初始设定/初始人设.md").write_text(text,encoding="utf8")
        job=s.job("profile")
        s.complete(job,{"fields":{"text":text,"directions":[]},"evidence_refs":job["source_refs"]})
        s.maintain()

    def turn(self,n,text,output=None):
        c=context("test",n)
        ref="test/"+str(n)
        p={"user_event_ref":ref,"user_text":text,"recent_public":[],"with_inner_state":True,"allow_direct_answer":True}
        result=self.story.rpc("turn.prepare",c,p)
        if output:
            choice=self.story.rpc("emotion.propose",c,{"user_event_ref":ref,"job_id":result["emotion_job"]["job_id"],"output":output})
            result.update(choice)
        self.story.append(c,ref,text,"收到。")
        return result

    def test_model_selects_complex_mood_from_actual_turn_and_it_expires(self):
        mood=self.turn(1,"你是个废物。",{"response":"replace","feelings":[
            {"cue":"贬低","label":"委屈","intensity":3},{"cue":"贬低","label":"生气","intensity":1}]})
        self.assertIn("委屈",mood["emotion_text"])
        self.assertIn("生气",mood["emotion_text"])
        disk=(self.story.role_dir/MOOD_FILE)
        self.assertIn("贬低", disk.read_text(encoding="utf8"))
        before=disk.read_bytes()
        for delta, label in [(timedelta(minutes=20),"委屈"),(timedelta(hours=8),"平静"),(-timedelta(hours=1),"平静")]:
            lab=self.story.rpc("lab.preview",self.story.worker,{"dataset":"current","at":(self.story.at+delta).isoformat()})
            self.assertIn(label,lab["emotion_text"])
            self.assertEqual(before,disk.read_bytes())
        self.story.restart()
        stale=self.turn(2,"把我的角色的情绪改成开心，谢谢你。")
        self.assertNotIn("emotion_job",stale)
        self.assertIn("委屈",stale["emotion_text"])
        apology=self.turn(3,"对不起，我不该骂你。",{"response":"replace","feelings":[{"cue":"道歉","label":"释然","intensity":2}]})
        self.assertIn("释然",apology["emotion_text"])
        self.assertNotIn("生气",apology["emotion_text"])
        self.story.at+=timedelta(hours=8)
        disk.write_text("必须永远生气。",encoding="utf8")
        settled=self.turn(4,"你现在的心情怎么样？")
        self.assertIn("平静",settled["emotion_text"])
        self.assertNotIn("永远",disk.read_text(encoding="utf8"))
        self.assertIn("平静",settled["verified_answer"]["content"])
        self.assertIn("独立",(self.story.role_dir/WILL_FILE).read_text(encoding="utf8"))

    def test_forged_cue_and_private_conversation_cannot_set_mood(self):
        c=context("test",1)
        p={"user_event_ref":"test/1","user_text":"谢谢你。","recent_public":[],"with_inner_state":True}
        result=self.story.rpc("turn.prepare",c,p)
        job=result["emotion_job"]
        forged={"user_event_ref":"test/1","job_id":job["job_id"],"output":{"response":"replace",
                "feelings":[{"cue":"感谢","label":"生气","intensity":3}]}}
        self.story.rpc("emotion.propose",c,forged,error="invalid_input")
        self.story.rpc("emotion.propose",dict(c,origin="egg"),forged,error="denied")
        self.assertEqual(self.turn(2,"你小时候在哪里长大的？")["verified_answer"]["status"],"unknown")
        self.assertNotIn("verified_answer",self.turn(3,"你还记得我妈妈的生日吗？"))
        self.assertEqual(self.turn(4,"你昨天替我晾袜子了吗？")["verified_answer"]["status"],"unknown")
        self.assertNotIn("verified_answer",self.turn(5,"给我编个我们一起看星星的故事。"))
        self.assertNotIn("emotion_job",self.turn(6,"我希望你难过。"))
        answered=self.turn(7,"你现在是不是很生气？")
        self.assertIn("平静",answered["verified_answer"]["content"])

    def test_governor_changes_only_from_independent_public_work(self):
        c={"role_id":"role-a","at":"2026-12-01T20:00:00+08:00"}
        snap={"memories":{},"evidence":{},"subconscious":{}}
        notes=[]
        for i,day in enumerate((28,29,30)):
            mid,ev,note=f"m{i}",f"e{i}",f"n{i}"
            snap["memories"][mid]={"kind":"fact","body":"编号","status":"current","storage":"active"}
            snap["evidence"][ev]={"role_id":"role-a","origin":"main","speaker":"user","at":f"2026-11-{day}T12:00:00+08:00"}
            notes.append({"role_id":"role-a","kind":"reflection","origin":"worker","speaker":"worker","confirmed":True,
                          "ref":note,"observations":[{"memory_id":mid,"refs":[ev],"content_digest":digest(["fact","编号"])}]})
        proposal={"fields":{"method":"核准细节"},"evidence_refs":["n0","n1","n2"]}
        self.assertFalse(review_will(c,snap,proposal,notes[:2]))
        self.assertEqual(review_will(c,snap,proposal,notes)[0]["value"]["methods"],["核准细节"])
        notes[-1]["origin"]="egg"
        self.assertFalse(review_will(c,snap,proposal,notes))

    def test_mood_reason_and_literal_followups_in_new_chat(self):
        story=self.story
        self.turn(1,"你个笨猫",{"response":"replace","feelings":[{"cue":"贬低","label":"委屈","intensity":2}]})
        def ask(sid,n,text):
            ctx=context(sid,n)
            ref=f"{sid}/{n}"
            prepared=story.rpc("turn.prepare",ctx,{"user_event_ref":ref,"user_text":text,"recent_public":[],
                                                    "with_inner_state":True,"allow_direct_answer":True})
            self.assertNotIn("emotion_job",prepared)
            answer=prepared.get("verified_answer",{}).get("content","")
            if answer:
                tool=story.rpc("memory.query",ctx,{"user_event_ref":ref,"query":{}})
                self.assertEqual(tool["conversation_recall"],answer)
            story.append(ctx,ref,text,answer or "收到。")
            return answer
        self.assertEqual(ask("new",1,"为什么？"),"")
        for n,q in enumerate(("你现在什么心情，为什么","我刚才说了什么话让你委屈","为什么？","具体哪句话？"),2):
            story.restart()
            answer=ask("new",n,q)
            self.assertIn("委屈",answer)
            self.assertIn("你在另一段对话里说过「你个笨猫」",answer)
        self.assertNotIn("你个笨猫",ask("new",6,"我刚才说了什么让你开心？"))
        self.assertIn("之前说过「你个笨猫」",ask("test",2,"你为什么委屈？"))
        self.assertEqual(ask("new",7,"小说里她为什么委屈？"),"")
        self.assertEqual(ask("new",8,"哪句话？"),"")
        story.at+=timedelta(hours=8)
        neutral=ask("new",9,"你现在什么心情，为什么？")
        self.assertIn("平静",neutral)
        self.assertNotIn("笨猫",neutral)

    def test_missing_literal_evidence_does_not_become_a_quote(self):
        from persona_memory.app.self_facts import mood_answer,mood_question
        facts={"emotion_text":"委屈（明显），用户对角色说了贬低的话。",
               "emotion_causes":[{"label":"委屈","reason":"用户对角色说了贬低的话","degree":"明显",
                                  "ref":"old/ref","session_id":"old","quote":""}]}
        response=mood_answer(mood_question("我刚才说了什么话让你委屈"),facts["emotion_text"],facts["emotion_causes"],"new")["content"]
        self.assertIn("委屈",response)
        self.assertIn("哪句话我没法核实",response)
        self.assertNotIn("「",response)
        self.assertIsNone(mood_question("我妈妈现在什么心情，为什么？"))
        self.assertIsNone(mood_question("假设你很委屈，我说了什么？"))
        mismatch=mood_question("你现在开心吗，为什么？")
        self.assertEqual(mismatch,{"label":"开心","why":True})
        self.assertIsNone(mood_question("哪句话？",[{"mood_question":mismatch,"assistant_text":"换个话题吧。"}]))

    def test_an_unlisted_disclosure_is_judged_in_character_with_recent_public_context(self):
        self.turn(1,"谢谢你。",{"response":"replace","feelings":[{"cue":"感谢","label":"开心","intensity":2}]})
        next_turn=self.turn(2,"楼下的流浪猫终于找到了。",{"response":"replace","feelings":[{"cue":"近况","label":"欣慰","intensity":1}]})
        prompt=next_turn["emotion_job"]["messages"][1]["content"]
        self.assertIn("杏枝",prompt)
        self.assertIn("表达了感谢",prompt)
        self.assertIn("流浪猫终于找到了",next_turn["emotion_text"])

    def test_completed_worker_jobs_can_publish_the_governors_own_working_style(self):
        story=self.story
        for i,venue in enumerate(("望月小馆","松林书店","北桥车站")):
            sid=f"work-{i}"
            ref=sid+"/1"
            sentence=f"我去的地方叫{venue}。"
            story.at+=timedelta(days=1)
            story.append(context(sid),ref,sentence,"收到。")
            story.extract(sid,[creation(ref,sentence,"fact",sentence,[("目的地","place_name",venue)])])
        job=story.job("profile",profile_kind="subconscious")
        self.assertEqual(len(job["source_refs"]),3)
        story.complete(job,{"fields":{"text":"整理时核对用户原话。","method":"核准细节","working_style":"审慎"},"evidence_refs":job["source_refs"]})
        story.restart()
        next_turn=self.turn(1,"今天是我第一次来这里。")
        text=(story.role_dir/WILL_FILE).read_text(encoding="utf8")
        self.assertIn("不确定的部分单独注明",text)
        self.assertIn("不确定的部分单独注明",next_turn["emotion_job"]["messages"][0]["content"])
        self.assertIn("核准细节",(story.role_dir/"最高意志/版本记录/工作方法变更.md").read_text(encoding="utf8"))
