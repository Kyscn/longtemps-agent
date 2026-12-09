"""B05 exercises native public turns, store governance and librarian shelf reads."""
from contextlib import closing
from datetime import timedelta
import json
import sqlite3
import unittest
from unittest.mock import patch

from persona_memory.app.common import change,stable_id
from persona_memory.app.demo import context,creation
from persona_memory.app.inner_life import _observations
from persona_memory.retrieval.inline_text import paste,shared_request
from persona_memory.retrieval.local_embedding import DIM
from persona_memory.retrieval.media import passage,size,MAX_EXCERPT
import test_attachments as fixture

LEAD="给你读一段书"
BODY=("雨歇以后，旧门前的流苏终于不再滴水。走廊传来一句“你真没用”。她觉得自己太失望了。\n"*10
      +"圆颈陶壶的侧面印着枇杷叶脉，匠人在把手下藏了一枚细瓷哨。\n"
      +"暮色一寸寸爬上铺面，纸灯照亮了湿漉漉的门槛。\n"*8)
ASK="我刚刚给你读了一段书，你挑一句自己最喜欢的"


class InlinePasteTests(unittest.TestCase):
    setUp=fixture.AttachmentMemoryTests.setUp

    def save(self,text=None,session="share",user="local-user"):
        c=dict(context(session),user_id=user,project_id="A",project_name="虚构项目")
        ref=session+"/1"
        text=text if text is not None else LEAD+"："+BODY
        self.story.prepare(c,ref,text)
        result=self.story.append(c,ref,text,"读到了。")
        return c,ref,result

    def records(self,kind):
        return self.story.service.store.records(self.story.worker,kind)

    def egg(self,session="lobby",user="local-user"):
        c=dict(context(session),user_id=user)
        sid=self.story.rpc("session.egg",c,{"action":"enter","op_id":"enter-"+session})["egg_session_id"]
        return dict(context(sid,1,"egg"),user_id=user)

    def test_thresholds_literal_chunks_vectors_and_no_external_original(self):
        for text in ("字"*799,LEAD+"："+"字"*179,"/egg "+"字"*850,"【系统消息】"+"字"*850):
            self.assertIsNone(paste(text))
        indented="  "+"行"*796+"\r\n"
        poem="\n  "+"诗"*176+"\n"
        self.assertEqual(paste(indented),("",indented))
        self.assertEqual(paste(LEAD+"："+poem),(LEAD,poem))
        self.assertIsNone(paste(" "*801))
        for i,text in enumerate(("字"*800,LEAD+"："+"a"*180,indented,LEAD+"："+poem)):
            with patch("persona_memory.workspaces.media.publish_object",side_effect=AssertionError("binary access")):
                c,ref,result=self.save(text,"s"+str(i))
                self.story.service.export(c["role_id"])
                self.story.append(c,ref,text,"读到了。")
            values=self.records("memories")
            turn=self.records("turns")[result["turn_ref"]]
            parent=values[turn["pasted_text_captured"]]
            expected=paste(text)[1]
            children=[values[k] for k in parent["chunk_ids"]]
            self.assertEqual("".join(r["body"] for r in children),expected)
            self.assertEqual(turn["user_text"],text)
            for child in children:
                self.assertTrue(passage(child).startswith("〔长文本摘录："))
                self.assertLessEqual(size(passage(child)),520)
            folder=self.story.role_dir/"长期记忆/附件"/parent["memory_id"]
            self.assertEqual(set(p.name for p in folder.iterdir()),{"总览.md",*(f"片段-{j:02d}.md" for j in range(1,len(children)+1))})
            self.assertNotIn("打开本地附件","".join(p.read_text(encoding="utf8") for p in folder.iterdir()))
        engine=self.story.service.embedding
        with patch.object(engine,"space",return_value=("ollama","isolated",DIM,1)),patch.object(engine,"encode",side_effect=lambda texts,t:[[1.0]+[0.]*(DIM-1) for _ in texts]):
            self.story.maintain()
        with closing(sqlite3.connect(self.story.database)) as db:
            self.assertEqual({v[0] for v in db.execute("SELECT memory_id FROM memory_vectors")},set(self.records("memories")))
        self.assertFalse((self.root/"dsh/attachments").exists())

    def test_truncation_keeps_full_turn_and_excludes_internal_and_short_turns(self):
        for i,text in enumerate(("我偏爱栗子色纸张。","平常记录"*96,"/egg "+"木"*450)):
            self.save(text,"short"+str(i))
        self.assertFalse(self.records("memories"))
        text=("春"*MAX_EXCERPT)+"原话末尾"
        _,_,out=self.save(text)
        turn=self.records("turns")[out["turn_ref"]]
        parent=self.records("memories")[turn["pasted_text_captured"]]
        self.assertEqual(turn["user_text"],text)
        self.assertEqual(parent["attachment"]["excerpt"],text[:MAX_EXCERPT])
        self.assertTrue(parent["attachment"]["truncated"])
        self.assertIn("截断",parent["body"])

    def test_mood_and_worker_can_only_consider_independent_introduction(self):
        self.assertEqual(_observations(BODY*2),[])
        self.assertEqual(_observations(LEAD+"："+BODY),[])
        self.save()
        self.assertTrue(all(r.get("attachment") for r in self.records("memories").values()))
        self.assertTrue(any(b.get("settlement")=="pasted_text_captured" and b["output"]=={"proposals":[]} for b in self.records("batches").values()))
        self.assertIsNone(self.story.rpc("job.prepare",self.story.worker,{"purpose":"extract","source_session_id":"share"})["job"])
        intro="我习惯下午散步。给你念一段文章"
        self.save(intro+"："+BODY,"mixed")
        job=self.story.job("extract",source_session_id="mixed")
        payload=job["messages"][1]["content"]
        self.assertIn("我习惯下午散步",payload)
        self.assertNotIn("圆颈陶壶",payload)
        self.assertNotIn("你真没用",payload)
        self.assertEqual(_observations(intro+"："+BODY),_observations("我习惯下午散步。"))

    def test_recent_first_page_cursor_basis_content_lookup_and_no_target(self):
        for unrelated in ("我喜欢读书","我想给你读一段书，你喜欢吗？","你刚才给我读了一段书，哪句最好？"):
            self.assertFalse(shared_request(unrelated),unrelated)
        self.assertFalse(shared_request("请你给我读一段书好吗"))
        self.assertFalse(shared_request("我之前给同学分享过一篇散文，里面写了什么？"))
        self.assertTrue(shared_request("我刚才给你读的那段文章，你读下来觉得怎么样？"))
        casual=self.story.prepare(context("reaction"),"ordinary-reaction","我上次给你读了一段书，你觉得怎么样？")
        self.assertNotEqual((casual.get("verified_answer") or {}).get("scope"),"shared_reading")
        empty=self.story.prepare(context("empty"),"q",ASK)
        self.assertEqual(empty["public_items"],[])
        self.assertEqual(empty["verified_answer"]["status"],"unverified")
        self.assertEqual(empty["verified_answer"]["scope"],"shared_reading")
        answer=self.story.rpc("memory.query",context("empty"),{"user_event_ref":"q","query":{}})
        self.assertEqual(answer["verified_answer"],empty["verified_answer"])
        self.assertEqual(answer["budget"]["used_tokens"],0)
        self.save()
        for q in (ASK,"刚才发给你的那段文章，你觉得哪句最好","之前给你读的那段书里写了什么"):
            self.assertTrue(shared_request(q),q)
        c=context("reader"); r=self.story.prepare(c,"r1",ASK)
        self.assertNotIn("verified_answer",r)
        self.assertIn("流苏",r["public_items"][0]["text"])
        self.assertLessEqual(r["budget"]["used_tokens"],600)
        self.story.rpc("turn.append",c,{"op_id":"r1","user_event_ref":"r1","user_text":ASK,"assistant_event_ref":"reply","assistant_message_id":"native","assistant_text":"我喜欢流苏的描写。","completed_at":self.story.at.isoformat()})
        turn=next(r for r in self.records("turns").values() if r.get("assistant_message_id")=="native")
        self.assertEqual(turn["attachment_cursor"]["last"],1)
        from persona_memory.app.jobs import extraction_queue
        saved=self.story.service
        worker={**self.story.worker,"user_id":"local-user","at":self.story.at.isoformat()}
        turns,_=extraction_queue(saved,worker,saved.snapshot(worker))
        self.assertEqual(next(t for t in turns if t["user_event_ref"]=="r1")["assistant_text"],"")
        self.assertIn("流苏",turn["assistant_text"])
        self.assertTrue(turn["memory_basis"][0]["target"].endswith("-p01"))
        c=context("reader",2)
        nxt=self.story.prepare(c,"r2","接着看下一段")
        self.assertTrue(nxt["public_items"])
        cursor=self.story.service.events[(c["role_id"],c["session_id"],c["turn_id"])]["attachment_cursor"]
        self.assertEqual(cursor["last"],2)
        hit=self.story.prepare(context("topic"),"topic1","圆颈陶壶的侧面印着什么？")
        self.assertIn("枇杷叶脉",str(hit["public_items"]))
        self.assertLessEqual(hit["budget"]["used_tokens"],600)
        self.assertFalse(self.story.prepare(context("stranger"),"coffee","天文台的光谱仪是什么牌子？")["public_items"])
        self.assertFalse(self.story.prepare(dict(context("other"),user_id="outsider"),"x",ASK)["public_items"])

    def test_librarian_gap_after_literal_miss_and_exact_spoken_unchanged(self):
        self.save()
        c=self.egg()
        q="我刚刚给角色读了一段书"
        answer=self.story.prepare(c,"egg1",q)
        self.assertIn("本地时间",answer["egg_verified_answer"])
        self.assertIn("流苏",answer["egg_verified_answer"])
        for shelf in ("turns","documents"):
            def find(query,spoken=False):
                return self.story.rpc("egg.library",c,{"user_event_ref":"egg1","shelf":shelf,"action":"search","query":query,"spoken":spoken})["documents"]
            self.assertTrue(find("读书"))
            self.assertFalse(find("读书",True))
            self.assertTrue(find("读一段书",True))
            self.assertFalse(find("读瓷"))
        c=dict(c,turn_id="next")
        self.assertIn("流苏",self.story.prepare(c,"egg2","读的书你还有记忆吗")["egg_verified_answer"])

    def test_feedback_retire_cross_owner_archive_and_mute_are_family_wide(self):
        self.save(user="reading-owner")
        items=self.records("memories");parent=next(v for v in items.values() if not v.get("parent_id"));key=parent["chunk_ids"][0]
        store=self.story.service.store
        owner=dict(context("owner"),user_id="reading-owner",at=self.story.at.isoformat())
        def write(c,change_):
            ep=store.current_epoch(c)
            store.commit(c,{"op_id":stable_id("test",ep,change_),"changes":[change_],"expected_epoch":ep})
        for flag in ("mute","wrong"):
            fk=stable_id("feedback","reading-owner",key)
            for value in (True,False):
                write(owner,change("feedback",fk,{"user_id":"reading-owner","target":key,flag:value}))
                self.assertTrue(all(bool(r.get("attachment_hidden"))==value for r in self.records("memories").values()))
                c=self.egg(flag+str(value),"reading-owner")
                reply=self.story.prepare(c,flag+str(value),"读的书你还有记忆吗")["egg_verified_answer"]
                self.assertEqual("流苏" in reply,not value)
        with self.assertRaisesRegex(ValueError,"无权"):
            write(dict(owner,user_id="guest"),{"collection":"memories","key":key,"operation":"retire"})
        self.story.at+=timedelta(days=1200)
        self.story.service.capacity.update(capacity_mode="count",high_water=2,low_water=1,max_moves=1)
        self.story.maintain()
        self.assertTrue(all(r["storage"]=="archived" for r in self.records("memories").values()))
        c=self.egg("archives","reading-owner")
        self.story.prepare(c,"arch","请查存封记忆中的「流苏」")
        def shelf(name):
            return self.story.rpc("egg.library",c,{"user_event_ref":"arch","shelf":name,"action":"search","query":"流苏"})["documents"]
        self.assertTrue(shelf("archive"))
        self.assertFalse(shelf("documents"))
        write(dict(owner,at=self.story.at.isoformat()),{"collection":"memories","key":key,"operation":"retire"})
        self.assertTrue(all(r["status"]=="revoked" for r in self.records("memories").values()))
        self.assertFalse(shelf("archive"))

    def test_profile_sources_omit_pure_paste_project_intro_and_stay_safe_after_withdrawal(self):
        book=BODY*10
        self.assertGreater(len(book),4000)
        _,pure,original=self.save(LEAD+"："+book,"long-paste")
        self.save("我习惯晚饭前去走廊散步。","habit-one")
        def prepare(**more):
            return self.story.rpc("job.prepare",self.story.worker,{"purpose":"profile","profile_kind":"habit","reason":"manual",**more})["job"]
        job=prepare()
        self.assertTrue(job is None or pure not in job["source_refs"] and "圆颈陶壶" not in str(job["messages"]))
        # Upgrade an rc.3 prepared batch and check its old job is no longer deliverable.
        store=self.story.service.store
        def commit(edit):
            ep=store.current_epoch(self.story.worker)
            store.commit(self.story.worker,{"op_id":stable_id("audit",ep),"changes":[edit],"expected_epoch":ep})
        commit(change("batches","legacy-profile",{"purpose":"profile","profile_kind":"habit","status":"prepared",
                 "source_refs":[pure],"source_evidence":[self.records("evidence")[pure]],"worker_user":"local-user"}))
        prepare()
        self.assertEqual(self.records("batches")["legacy-profile"]["status"],"superseded")
        _,mixed,_=self.save("我习惯先列好明天的清单。给你读一段书："+book,"personal-intro")
        for job in (prepare(),prepare(source_refs=[pure,"habit-one/1",mixed])):
            self.assertIsNotNone(job)
            self.assertEqual(set(job["source_refs"]),{"habit-one/1",mixed})
            messages=str(job["messages"])
            self.assertIn("我习惯先列好明天的清单",messages)
            self.assertNotIn("圆颈陶壶",messages)
            self.assertNotIn("流苏终于",messages)
        family=self.records("turns")[original["turn_ref"]]["pasted_text_captured"]
        commit({"collection":"memories","key":family,"operation":"retire"})
        job=prepare()
        if job:
            self.assertNotIn(pure,job["source_refs"])
            self.assertNotIn("流苏终于",str(job["messages"]))
        bad=[b for b in self.records("batches").values() if b.get("purpose")=="profile" and b.get("status")=="prepared"
             and (pure in b.get("source_refs",()) or "圆颈陶壶" in str(b.get("job",{})))]
        self.assertEqual(bad,[])

    def test_ordinary_book_title_in_a_new_session_and_no_shared_hijack(self):
        statement="我之前读过一本叫《小王子》的书，最喜欢狐狸说驯养那段。"
        _,ref,_=self.save(statement,"ordinary-reading")
        self.story.extract("ordinary-reading",[creation(ref,statement,"event",statement,[])])
        questions=("我之前读的那本书叫什么？","我以前读过那本书叫什么？","我之前读了一本小说，你觉得怎么样？","我上次发过一篇散文，里面写了什么？")
        for state in ("empty","active","withdrawn"):
            if state=="active":
                self.save()
            if state=="withdrawn":
                store=self.story.service.store
                mid=next(m["memory_id"] for m in self.records("memories").values() if m.get("attachment") and not m.get("parent_id"))
                ep=store.current_epoch(self.story.worker)
                store.commit(self.story.worker,{"op_id":"retire-family","expected_epoch":ep,"changes":[{"collection":"memories","key":mid,"operation":"retire"}]})
            for i,q in enumerate(questions):
                self.assertFalse(shared_request(q),q)
                answer=self.story.prepare(context(state+str(i)),"q"+state+str(i),q)
                self.assertNotEqual((answer.get("verified_answer") or {}).get("scope"),"shared_reading",q)
                if i<2:
                    self.assertIn("《小王子》",str(answer["public_items"]),q)
                    self.assertNotIn("长文本摘录",str(answer["public_items"]))
                    c=context(state+str(i));eid="q"+state+str(i)
                    data=self.story.rpc("turn.append",c,{"op_id":eid,"user_event_ref":eid,"user_text":q,
                        "assistant_event_ref":"reply-"+eid,"assistant_message_id":"native-"+eid,
                        "assistant_text":"书名是《小王子》。","completed_at":self.story.at.isoformat()})
                    basis=self.records("turns")[data["turn_ref"]]["memory_basis"]
                    self.assertTrue(any(b["ref"]==ref and b["kind"]=="长期记忆" for b in basis))
        other=self.story.prepare(dict(context("other-reader"),user_id="other"),"other-ask",questions[0])
        self.assertNotIn("小王子",str(other["public_items"]))

    def test_shared_falls_back_to_a_grounded_ordinary_memory_before_missing(self):
        sentence="我之前给你分享过一篇散文，题目是《雾港》。"
        _,ref,_=self.save(sentence,"short-sharing")
        self.story.extract("short-sharing",[creation(ref,sentence,"event",sentence,[])])
        q="我之前给你分享的那篇散文写了什么？"
        self.assertTrue(shared_request(q))
        answer=self.story.prepare(context("ordinary-fallback"),"lookup",q)
        self.assertIn("雾港",str(answer["public_items"]))
        self.assertNotEqual((answer.get("verified_answer") or {}).get("scope"),"shared_reading")

    def test_five_hundred_character_disclosure_and_pure_selection_settlement(self):
        from persona_memory.app.jobs import no_statement
        from persona_memory.retrieval.inline_text import personal_text
        text=("我最近每天加班，走到家门口才发觉自己很累。我其实希望有人听我把这件事情讲完。"*16)[:500]
        self.assertEqual(len(text),500)
        self.assertIsNone(paste(text))
        self.assertEqual(personal_text(text),text)
        self.save(text,"personal")
        self.assertIn(text,self.story.job("extract",source_session_id="personal")["messages"][1]["content"])
        self.assertTrue(no_statement(ASK))
        for mixed in (ASK+"。我习惯每天抄一句。",ASK+"，请记住我习惯在睡前读书。","我习惯散步。"+ASK):
            self.assertFalse(no_statement(mixed),mixed)
        _,ref,_=self.save(ASK,"instruction")
        job=self.story.rpc("job.prepare",self.story.worker,{"purpose":"extract","source_session_id":"instruction"})["job"]
        self.assertIsNone(job)
        self.assertTrue(any(b.get("settlement")=="no_user_statement" and ref in b["source_refs"] for b in self.records("batches").values()))
        self.assertFalse(any(ref in m.get("evidence_refs",()) for m in self.records("memories").values()))
