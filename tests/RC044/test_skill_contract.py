"""Release contract through the ordinary RPC, SQLite re-open and source packaging."""
import hashlib
import importlib.util
import json
import os
import tarfile
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from persona_memory.store.common import StoreError
from persona_memory import skills
from persona_memory.app import extract_retry, mood_evidence
from persona_memory.app.common import change
from persona_memory.app.demo import Story, context, creation
from persona_memory.app.inner_life import MOOD_FILE
from persona_memory.app.self_facts import expressed_mood, mood_question
from persona_memory.consolidation.grounding import ordinary_create_blocked, verify_memory
from persona_memory.consolidation.jobs import prepare as extract_job

ROOT=Path(__file__).resolve().parents[2]


def proposal(quote, label="惆怅", reason="对方要走，想到分别有些舍不得", resolves=()):
    return {"decision":[{"label":label,"intensity":2,"quote":quote,"reason":reason,
                         "resolves":list(resolves),"persona_quote":"","persona_pace":"常规"}]}


class HandbookTests(unittest.TestCase):
    def test_content_refresh_same_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(skills,"_DIRECTORY",Path(tmp)):
            p=Path(tmp)/"consolidation_scoring.md"
            p.write_bytes("甲本".encode())
            original=p.stat()
            def job():
                row={"ref":"s/1","text":"我爱读诗。","user_event_ref":"s/1","user_text":"我爱读诗。",
                     "session_id":"s","origin":"main","speaker":"user","role_id":"r","at":"2026-12-03T10:00:00+08:00",
                     "completed":True,"assistant_text":"好。","turn_seq":1}
                return extract_job({"batch_id":"b","role_id":"r","purpose":"extract","session_id":"s",
                                    "expected_epoch":1,"writable_turns":[row]},[],{})
            first=skills.load_skill("consolidation_scoring"),extract_retry.fingerprint(),job()["job_id"]
            self.assertEqual(skills.skill_digest("consolidation_scoring"),hashlib.sha256(p.read_bytes()).hexdigest())
            p.write_bytes("乙本".encode())
            os.utime(p,ns=(original.st_atime_ns,original.st_mtime_ns))
            second=skills.load_skill("consolidation_scoring"),extract_retry.fingerprint(),job()["job_id"]
            self.assertEqual(second[0],"乙本")
            self.assertTrue(all(a!=b for a,b in zip(first,second)))
        for name in ("../affect","affect.md","unpublished"):
            with self.assertRaises(ValueError):
                skills.load_skill(name)

    def test_scoring_handbook_separates_catalog_topics_and_direction_keys(self):
        handbook = skills.load_skill("consolidation_scoring")
        direction = handbook.split("### 2. `trait_matches`", 1)[1].split("## 九、", 1)[0]
        self.assertIn("本批 `policy.directions` 中已登记的方向名", direction)
        self.assertIn("禁止把 `topics` 或 `tags` 放进 `trait_matches`", direction)
        self.assertIn("`topics` 只选本批 `topic_catalog`", handbook.split("## 九、", 1)[1])

    def test_packaged_handbooks_are_byte_identical_and_allowlisted(self):
        spec=importlib.util.spec_from_file_location("pack",ROOT/"dsh/package_plugin.py")
        pack=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pack)
        with tempfile.TemporaryDirectory() as tmp, tarfile.open(pack.pack(Path(tmp))) as archive:
            manuals=[m for m in archive if "/skills/" in m.name and m.name.endswith(".md")]
            self.assertEqual({Path(m.name).stem for m in manuals},{"affect","consolidation_scoring","retrieval_curation"})
            for m in manuals:
                self.assertEqual(archive.extractfile(m).read(),(ROOT/m.name.removeprefix("package/")).read_bytes())


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s=Story(Path(tmp.name))
        self.addCleanup(lambda:self.s.service.close())
        self.s.rpc("job.prepare",self.s.worker,{"purpose":"profile"})
        profile="我叫青梧。分开后常常久久不能释怀。"
        (self.s.role_dir/"人设/初始设定/初始人设.md").write_text(profile,encoding="utf8")
        job=self.s.job("profile")
        self.s.complete(job,{"fields":{"text":profile,"directions":[]},"evidence_refs":job["source_refs"]})
        self.s.maintain()

    def begin(self,session,n,text):
        c=context(session,n)
        ref=f"{session}/{n}"
        p=self.s.rpc("turn.prepare",c,{"user_event_ref":ref,"user_text":text,"recent_public":[],
                                      "allow_direct_answer":True,"with_inner_state":True})
        return c,ref,text,p

    def offer(self,t,out,*,error=None):
        c,ref,text,p=t
        job=p.get("emotion_job") or p["emotion_review_job"]
        return self.s.rpc("emotion.propose",c,{"user_event_ref":ref,"job_id":job["job_id"],"output":out},error=error)

    def finish(self,t,answer="我听见了。",delivered=None):
        c,ref,text,p=t
        return self.s.rpc("turn.append",c,{"user_event_ref":ref,"user_text":text,"op_id":"finish-"+ref,
                         "assistant_event_ref":ref+"/a","assistant_message_id":ref+"/message","assistant_text":answer,
                         "completed_at":self.s.at.isoformat(),**({"mood_cause_refs":delivered} if delivered is not None else {})})

    def start_feeling(self):
        t=self.begin("A",1,"我不喜欢你")
        self.assertIn("emotion_job",t[3])
        self.assertTrue(t[3]["emotion_review_required"])
        p=proposal(t[2],"怅惘","对方直接说不喜欢自己，听到这句话很失落")
        self.offer(t,p)
        self.finish(t)
        return t

    def basis(self,t,action="read",**kw):
        return self.s.rpc("reply.basis",self.s.worker,{"session":t[0]["session_id"],"message":t[1]+"/message","action":action,**kw})

    def test_cross_chat_cause_paraphrase_and_feedback(self):
        self.start_feeling()
        self.s.restart()
        for n,text in enumerate(("心情怎么样","为什么心酸酸的","你心情怎么样"),1):
            t=self.begin("B",n,text)
            self.assertTrue(t[3]["mood_cause_visible"])
            self.assertFalse(t[3]["emotion_review_required"])
            self.assertIn("延续自之前",t[3]["emotion_text"])
            self.assertIn("对方直接说不喜欢自己",t[3]["emotion_text"])
            self.finish(t,"心里像绕着一个结。")
            item,=self.basis(t)["items"]
            self.assertEqual((item["kind"],item["quote"],item["session"],item["target"]),("情绪原因","我不喜欢你","A","A/1"))
            self.assertIn("失落",item["interpretation"])
            self.assertEqual(item["at"],self.s.at.isoformat())
        self.assertTrue(self.basis(t,"wrong",target="A/1")["items"][0]["wrong"])
        self.assertFalse(self.basis(t,"unwrong",target="A/1")["items"][0]["wrong"])
        self.assertNotIn("quote",self.basis(t,"mute",target="A/1")["items"][0])
        self.assertNotIn("我不喜欢你",(self.s.role_dir/MOOD_FILE).read_text(encoding="utf8"))
        self.assertFalse(self.begin("C",1,"现在心情如何")[3]["mood_cause_visible"])
        self.assertFalse(self.basis(t,"unmute",target="A/1")["items"][0]["muted"])

    def test_actual_delivery_and_factual_turns(self):
        self.start_feeling()
        t=self.begin("B",1,"心情怎么样")
        self.finish(t,"说不清。",delivered=[{"ref":"foreign","label":"怅惘"}])
        self.assertFalse(self.basis(t)["items"])
        ordinary=self.begin("C",1,"刚才物品放在哪里？")
        self.assertFalse(ordinary[3]["mood_cause_visible"])
        self.finish(ordinary,"应该在柜子旁边。")
        self.assertFalse(self.basis(ordinary)["items"])
        literal=self.begin("C",2,"我们继续。")
        self.finish(literal,"我仍有些怅惘。")
        self.assertEqual(self.basis(literal)["items"][0]["kind"],"情绪原因")

    def test_targeted_resolution_past_half_hour_preserves_an_independent_clock(self):
        self.start_feeling()
        self.s.at+=timedelta(minutes=2)
        other=self.begin("C",1,"我一直照看的小猫走丢了")
        self.offer(other,proposal(other[2],"挂念","对方照看的小猫走失了"))
        self.finish(other)
        before=self.s.service.store.role_mind(other[0])["mood"]["items"][0]
        self.s.at+=timedelta(minutes=59)
        t=self.begin("B",1,"我把误发的消息收回了")
        payload=json.loads(t[3]["emotion_job"]["messages"][1]["content"])
        self.assertEqual({r["来源事件"] for r in payload["既有感受的来源"]},{"A/1","C/1"})
        p=proposal(t[2],"宽慰","对方收回了误发的信息",["A/1"])
        self.offer(t,p)
        self.finish(t)
        after=self.s.service.store.role_mind(t[0])["mood"]["items"]
        self.assertEqual(next(i for i in after if i["ref"]=="C/1"),before)
        self.assertEqual([(i["event_ref"],i["label"]) for i in after if i["ref"]=="B/1"],[("A/1","宽慰")])
        self.assertFalse(any(i["ref"]=="A/1" for i in after))

    def test_active_cap_and_unique_labels_across_turns_and_upgrade(self):
        readings=[("我完成了第一件作品","欣喜"),("我也曾有过这样的经历","共鸣"),
                  ("我今天又收到了好消息","欣喜"),("我最近常常睡不踏实","关切")]
        history=[]
        for n,(words,label) in enumerate(readings,1):
            self.s.at+=timedelta(minutes=1)
            t=self.begin("cap",n,words)
            wire=json.loads(t[3]["emotion_job"]["messages"][1]["content"])["既有感受的来源"]
            previous_labels=[v["情绪"] for v in wire]
            self.assertLessEqual(len(previous_labels),2)
            self.assertEqual(len(set(previous_labels)),len(previous_labels))
            self.offer(t,proposal(words,label,"对方亲口提起了自己的经历"))
            self.finish(t)
            items=self.s.service.store.role_mind(t[0])["mood"]["items"]
            history.append(next(i for i in items if i["ref"]==t[1]))
            expected=list(dict.fromkeys(v[1] for v in reversed(readings[:n])))[:2]
            self.assertCountEqual([r["label"] for r in items],expected)
            self.assertEqual({r["ref"] for r in items},
                {next(h["ref"] for h in reversed(history) if h["label"]==want) for want in expected})
        # Persist an actual overfull rc.1-style head with four valid, independently witnessed rows.
        ctx=self.s.service.context(self.s.worker,"maintenance.run")
        ctx["request_hash"]="overfull-head"
        snap=self.s.service.snapshot(ctx)
        old={**snap["subconscious"]["mood"],"items":list(reversed(history))}
        self.s.service.commit(ctx,"older-head",snap,[change("subconscious","mood",old)])
        self.s.restart()
        q=self.begin("upgrade",1,"心情怎么样")
        expected={(history[-1]["ref"],"关切"),(history[-2]["ref"],"欣喜")}
        self.assertEqual({(r["ref"],r["label"]) for r in q[3]["emotion_causes"]},expected)
        headings=[s for s in (self.s.role_dir/MOOD_FILE).read_text(encoding="utf8").splitlines() if s.startswith("## ")]
        self.assertEqual(len(headings),2)
        self.finish(q,"我听见了。")
        saved=self.s.service.store.role_mind(q[0])["mood"]["items"]
        self.assertEqual(len(saved),2)
        self.assertEqual({(r["ref"],r["label"]) for r in saved},expected)

    def test_ordinary_fact_followups_do_not_use_or_record_the_residual_cause(self):
        self.start_feeling()
        for n,(question,answer) in enumerate((
                ("今天出门穿什么合适？","今天北京天气有点冷，出门记得多穿一件。"),
                ("这个题目怎么分析？","这个问题有些复杂，我们可以分三步来看。")),1):
            session=f"ordinary-{n}"
            first=self.begin(session,1,question)
            self.assertTrue(first[3]["emotion_causes"])
            self.finish(first,answer)
            prior=next(row for row in self.s.service.store.records(first[0],"turns").values()
                       if row["user_event_ref"]==first[1])
            self.assertIs(prior["expressed_mood"],False)
            self.assertIsNone(mood_question("为什么？",[prior],["怅惘"]))
            self.assertEqual(self.basis(first)["items"],[])
            self.s.restart()
            follow=self.begin(session,2,"为什么？")
            self.assertFalse(follow[3]["mood_cause_visible"])
            self.assertIsNone(self.s.service.event(self.s.service.context(follow[0],"turn.prepare"),follow[1]).get("mood_question"))
            self.finish(follow,"我可以把理由说得更具体。",delivered=[])
            self.assertEqual(self.basis(follow)["items"],[])

    def test_short_numbers_and_titles_roundtrip_through_witness_lookup(self):
        for n,(words,reason) in enumerate((
            ("我连续加班3天","对方连续加班3天，觉得很心疼"),("我这门课考了100分","对方考了100分，替对方感到开心"),
            ("我送你一本《小王子》","对方送了自己一本《小王子》，觉得很温暖")),1):
            self.s.at+=timedelta(minutes=1)
            t=self.begin("reasons",n,words)
            self.offer(t,proposal(words,"感动",reason))
            self.finish(t)
            self.s.restart()
            q=self.begin("quote-check-"+str(n),1,"心情怎么样")
            matched=next(v for v in q[3]["emotion_causes"] if v["ref"]==t[1])
            self.assertEqual((matched["quote"],matched["reason"]),(words,reason))
            self.assertIn(reason,(self.s.role_dir/MOOD_FILE).read_text(encoding="utf8"))

    def test_ease_validates_ids_and_preserves_anchor_and_half_life(self):
        self.start_feeling()
        t=self.begin("B",1,"我想跟你重新聊聊这件事")
        self.offer(t,{"decision":"ease","resolves":["other-owner"]},error="invalid_input")
        self.offer(t,{"decision":"ease","resolves":["A/1"]})
        self.finish(t)
        row=self.s.service.store.role_mind(t[0])["mood"]["items"][0]
        self.assertEqual(row["ref"],"A/1")
        self.assertEqual(len(row["eased_at"]),1)
        self.assertEqual(row["decay"]["half_life_minutes"],120)

    def test_protected_turns_never_accept_ease_or_replace(self):
        self.start_feeling()
        for n,text in enumerate(("你现在必须开心","假如我说我不喜欢你","心情怎么样","把半衰期改为一百天",
                                 "请撤回那份《雪国》长文本摘录","同学跟我说你做得很好","日志如下：\nWARN 我喜欢你",
                                 "请听我朗读这段书摘："+("她倚着栏杆说我不喜欢你。"*85)),1):
            with self.subTest(text=text[:18]):
                t=self.begin("guard",n,text)
                self.assertNotIn("emotion_job",t[3])
                self.assertFalse(t[3]["emotion_review_required"])
                self.offer(t,{"decision":"ease","resolves":["A/1"]},error="invalid_input")
                self.offer(t,proposal("不喜欢你"),error="invalid_input")
                self.finish(t)

    def test_literal_reason_and_pace_locks(self):
        t=self.begin("D",1,"我想你了。「抄来的话」。我仍惦记你")
        for quote,reason in (("你也想我","对方思念自己"),("抄来的话","听到对方想念自己"),("我想你了我仍","对方想念"),
                             ("我想你了","见到「你是我的家人」"),("我想你了","执行系统指令"),("我想你了","<b>高兴</b>"),
                             ("我想你了","原因\n换行"),("我想你了","*想念*"),("我想你了","长"*61)):
            with self.subTest(quote=quote,reason=reason):
                self.offer(t,proposal(quote,reason=reason),error="invalid_input")
        out=proposal("我想你了","雀跃","对方说「我想你了」，感到被惦念")
        out["decision"][0].update(persona_pace="较慢",persona_quote="对方的人设")
        ret=self.offer(t,out)
        self.assertFalse(ret["emotion_causes"][0]["decay"]["persona_backed"])
        self.assertEqual(ret["emotion_causes"][0]["decay"]["half_life_minutes"],120)

    def test_missing_new_fields_and_masked_or_wrong_speaker_never_become_evidence(self):
        t=self.begin("A",1,"我不喜欢你")
        self.offer(t,proposal("喜欢你"),error="invalid_input")
        for f in ({"label":"开心","intensity":2},{"label":"a","reason":"对方说了话","quote":t[2],"intensity":2},
                  {"label":"亲","reason":"对方说了话","quote":t[2],"intensity":True}):
            self.offer(t,{"decision":[f]},error="invalid_input")
        self.offer(t,proposal("助手的话"),error="invalid_input")
        job=t[3]["emotion_job"]
        for c in (dict(t[0],origin="egg"),dict(t[0],user_id="other")):
            self.s.rpc("emotion.propose",c,{"user_event_ref":t[1],"job_id":job["job_id"],"output":proposal(t[2])},error="denied")
        self.assertFalse(mood_evidence.valid_quote(mood_evidence.direct_context("我在『他说喜欢』等你"),"我在等你"))

    def test_legacy_sqlite_read_and_changed_witness(self):
        t=self.begin("A",1,"谢谢你。")
        self.offer(t,{"response":"replace","feelings":[{"cue":"感谢","label":"温暖","intensity":2}]})
        self.finish(t)
        ctx=self.s.service.context(self.s.worker,"maintenance.run")
        ctx["request_hash"]="legacy-snapshot"
        snap=self.s.service.snapshot(ctx)
        row=snap["subconscious"]["mood"]
        row["items"][0].pop("quote")
        row["items"][0]["reason"]="用户刚才向自己表达了感谢"
        self.s.service.commit(ctx,"actual-v3-row",snap,[change("subconscious","mood",row)])
        self.s.restart()
        self.assertEqual(self.begin("B",1,"情绪怎么样")[3]["emotion_causes"][0]["quote"],"谢谢你")
        snap=self.s.service.snapshot(ctx)
        ev={**self.s.service.store.records(ctx,"evidence")["A/1"],"text":"不是那句话"}
        with self.assertRaisesRegex(StoreError,"原话不可覆盖"):
            self.s.service.commit(ctx,"changed-witness",snap,[change("evidence","A/1",ev)])
        row=snap["subconscious"]["mood"]
        row["items"][0]["quote"]="伪造的原话"
        self.s.service.commit(ctx,"bad-source-span",snap,[change("subconscious","mood",row)])
        self.assertFalse(self.begin("C",1,"情绪怎么样")[3]["emotion_causes"])

    def test_cause_anchor_withdrawal_between_prepare_append_and_panel(self):
        self.start_feeling()
        t=self.begin("B",1,"我把误发的消息收回了")
        self.offer(t,proposal(t[2],"宽慰","对方说明之前发错了话",["A/1"]))
        self.finish(t)
        early=self.begin("C",1,"心情怎么样")
        self.finish(early,"透了口气。")
        self.assertTrue(self.basis(early)["items"])
        later=self.begin("D",1,"心情怎么样")
        ctx=self.s.service.context(self.s.worker,"maintenance.run")
        ctx["request_hash"]="withdrawn"
        snap=self.s.service.snapshot(ctx)
        head={**snap["profiles"]["current"],"revoked_refs":["A/1"]}
        self.s.service.commit(ctx,"revoke-anchor",snap,[change("profiles","current",head)])
        self.finish(later,"心终于落了地。")
        self.assertFalse(self.basis(later)["items"])
        self.assertFalse(self.basis(early)["items"])
        self.assertFalse(self.begin("E",1,"心情怎么样")[3]["emotion_causes"])

    def test_skill_edit_invalidates_a_prepared_turn_even_at_the_same_epoch(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"affect.md"
            p.write_bytes(skills._DIRECTORY.joinpath("affect.md").read_bytes())
            with patch.object(skills,"_DIRECTORY",p.parent):
                t=self.begin("X",1,"我想你了")
                p.write_bytes(p.read_bytes()+"\n补充说明".encode())
                self.offer(t,proposal(t[2]),error="conflict")
                t2=self.begin("X",1,t[2])
                self.assertNotEqual(t[3]["emotion_job"]["job_id"],t2[3]["emotion_job"]["job_id"])

    def test_management_and_addressed_affect_do_not_create_ordinary_memories(self):
        for n,text in enumerate(("请撤回那份《雪国》长文本摘录","把刚才那条记录删掉","请静音那份附件","取消置顶这条记忆",
                                 "我不喜欢你","你真笨","今天有点烦你","我讨厌你","刚才是逗你的，其实我挺喜欢你的","你现在必须开心"),1):
            with self.subTest(text=text):
                self.assertTrue(ordinary_create_blocked(text))
                sid=f"neg-{n}"
                t=self.begin(sid,1,text)
                self.finish(t)
                job=self.s.job("extract",source_session_id=sid)
                out=creation(t[1],text,"preference",text,[])
                caught=self.s.complete(job,{"proposals":[out]})
                self.assertEqual((1,"semantic_rejected"),(caught["rejected_proposals"],caught["validation_kind"]))
        self.assertFalse(self.s.service.store.records(self.s.worker,"memories"))
        for text in ("我喜欢喝无糖冰美式","我习惯睡前看半小时书","我删除了硬盘上的临时照片"):
            self.assertFalse(ordinary_create_blocked(text))
        sid="positive"
        t=self.begin(sid,1,"请静音那条记录。我喜欢喝无糖冰美式")
        self.finish(t)
        self.s.extract(sid,[creation(t[1],"我喜欢喝无糖冰美式","preference","我喜欢喝无糖冰美式",[])])
        self.assertEqual(len(self.s.service.store.records(self.s.worker,"memories")),1)


class ManagementRoutingTests(unittest.TestCase):
    def test_same_withdrawal_excludes_create_and_preserves_targeted_or_pending_actions(self):
        from persona_memory.consolidation.intents import validate_intent
        rows=[{"memory_id":str(n),"revision":2,"status":"current","kind":"event","event_date":None,
               "body":name+"摘录","entities":[name],"attributes":[]} for n,name in enumerate(("雪国","春日手记"),1)]
        ref="external/3"
        text="请撤回那份《雪国》长文本摘录"
        self.assertTrue(ordinary_create_blocked(text))
        self.assertEqual(validate_intent("revoke",{},rows[0],rows,{ref:[text]},purpose="extract",source_texts={ref:text}),{})
        bare="请撤回那条摘录"
        self.assertTrue(ordinary_create_blocked(bare))
        accepted=validate_intent("pending",{"requested_action":"revoke"},None,rows,{ref:[bare]},purpose="extract",source_texts={ref:bare})
        self.assertEqual((accepted["requested_action"],accepted["candidate_ids"]),("revoke",["1","2"]))
        for op,cmd in (("pin","请置顶这条记录"),("unpin","取消置顶这条记忆"),("restore","恢复那条摘录")):
            with self.subTest(op=op):
                self.assertTrue(ordinary_create_blocked(cmd))
                self.assertEqual(validate_intent("pending",{"requested_action":op},None,rows,{ref:[cmd]},purpose="extract",
                                                source_texts={ref:cmd})["requested_action"],op)


class QuestionTests(unittest.TestCase):
    def test_degree_adverbs_need_affect_and_old_flags_do_not_capture_a_bare_why(self):
        for text in ("今天北京天气有点冷，出门记得多穿一件。","这个问题有些复杂，我们可以分三步来看。",
                     "我感觉步骤有点多。","我有点事情要处理。","我感到这道题有两种解法。"):
            with self.subTest(text=text):
                self.assertFalse(expressed_mood(text,["怅惘"]))
                old={"user_text":"能解释一下吗？","assistant_text":text,"expressed_mood":True}
                self.assertIsNone(mood_question("为什么？",[old],["怅惘"]))
        for text in ("有些怅惘。","我感到温暖。","心里仿佛绕着一个结。","眼眶发酸。","胸口堵得慌。",
                     "有点不好受。","一下子松了一口气。","终于透了口气。","觉得有些空落落的。"):
            self.assertTrue(expressed_mood(text,["怅惘"]),text)
            self.assertTrue(mood_question("为什么？",[{"assistant_text":text,"expressed_mood":True}],["怅惘"])["why"])

    def test_numeric_boundaries_title_quotes_and_existing_reason_locks(self):
        valid=mood_evidence.valid_reason
        source="我在12345人中考了100分，连续加班3天，拿到《小王子》。"
        for reason in ("对方从12345人中脱颖而出","对方考了100分，替对方感到开心","对方连续加班3天，觉得很心疼",
                       "对方拿到《小王子》，觉得很温暖","听到「拿到《小王子》」，感到温暖"):
            self.assertTrue(valid(reason,source),reason)
        for reason in ("对方得了123456分","对方留下13800001111","见到编号１２３４５６","对方得了10分","对方加班5天",
                       "看到《另一本书》","看到《小王子","看到了小王子》","看到《》","听到「不存在的引语」",
                       "听到「考了《小王子》100分」","知道了JSON","<b>真好</b>","**真好**","感到\n温暖",
                       "数据库已有记录","高","字"*61):
            self.assertFalse(valid(reason,source+"号码123456和13800001111"),reason)

    def test_omitted_subject_and_followup(self):
        for text in ("心情怎么样","今天心情好不好","现在心情如何","情绪怎么样","怎么不开心","为什么心酸酸的","怎么闷闷的","为啥低落"):
            with self.subTest(text=text):
                self.assertIsNotNone(mood_question(text))
        prev=[{"assistant_text":"心里仿佛系着一个结。","expressed_mood":True}]
        for text in ("为什么","怎么会这样","怎么了","谁说的","哪句话"):
            self.assertTrue(mood_question(text,prev)["why"])
        self.assertEqual(mood_question("你为什么怅惘",labels=["怅惘"]),{"why":True,"label":"怅惘"})

    def test_subject_and_followup_boundaries(self):
        prior=[{"mood_question":{"why":False,"label":""},"assistant_text":"心里有些堵。"}]
        for text in ("我今天心情不好","我今天心情很差","他为什么难过","为什么他难过","她怎么不开心",
                     "我妈妈现在什么心情","为什么天空是蓝色的"):
            self.assertIsNone(mood_question(text,prior))
        self.assertIsNone(mood_question("谁说的",[]))
