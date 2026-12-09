import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from persona_memory.app.common import change
from persona_memory.app.demo import Story,context,creation


class LibraryTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s=Story(Path(folder.name))
        self.addCleanup(lambda:self.s.service.close())
        self.s.rpc("job.prepare",self.s.worker,{"purpose":"profile"})
        text="珊珊 · 售票员\n我叫珊珊，收集戏票。"
        (self.s.role_dir/"人设/初始设定/初始人设.md").write_text(text,encoding="utf8")
        job=self.s.job("profile")
        self.s.complete(job,{"fields":{"text":text,"directions":[]},"evidence_refs":job["source_refs"]})
        self.s.maintain()
        self.s.append(dict(context("west"),project_id="西街"),"west/1","我去车站买了蓝色戏票。","那一场有意思。")
        self.s.append(dict(context("east"),project_id="东街"),"east/1","花市的门票收好了。","过几天就能用上。")
        self.s.append(dict(context("neighbour"),project_id="地下室",user_id="guest"),"guest/1","访客密语丙。","访客回复。")
        self.s.append(dict(context("neighbour-role"),role_id="role-b"),"other/1","另一个角色的密语丁。","好。")
        self.parent=dict(context("lobby"),project_id="南街")
        self.egg=self.s.rpc("session.egg",self.parent,{"action":"enter","op_id":"enter"})["egg_session_id"]

    def ask(self,n,text,answer=None):
        ctx=dict(context(self.egg,n,"egg"),project_id="南街")
        ref="egg/"+str(n)
        response=self.s.prepare(ctx,ref,text)
        if answer: self.s.append(ctx,ref,text,answer)
        return ctx,ref,response

    def test_librarian_identity_published_character_and_fresh_main_across_workspaces(self):
        _,_,data=self.ask(1,"我该怎么称呼你？","叫我馆员就好。")
        self.assertIn("馆员",data["egg_verified_answer"])
        self.assertIn("最高意志",data["egg_job"]["messages"][0]["content"])
        _,_,data=self.ask(2,"说说珊珊的角色设定怎么样，谈谈你的感受。","珊珊喜欢收集戏票。")
        self.assertIn("收集戏票",next(m["content"] for m in data["egg_job"]["messages"] if m["source"]=="published_persona"))
        _,_,data=self.ask(3,"我刚刚和珊珊的对话你都知道什么？","你提到了车站。")
        turns=[m for m in data["egg_job"]["messages"] if m["source"].startswith("library_")]
        self.assertEqual({r["project"] for r in turns},{"东街","西街"})
        self.assertTrue(all(r["spoken_at"] and r["session"] for r in turns))
        self.assertEqual({r["source"] for r in turns},{"library_user","library_reply"})
        self.assertNotIn("密语",str(data))
        _,_,data=self.ask(4,"原话和具体时间呢？")
        self.assertIn("西街",str(data["egg_job"]["messages"]))
        self.assertNotIn("egg_verified_answer",data)

    def test_search_read_archive_documents_and_ownership(self):
        fact="我去车站买了蓝色戏票。"
        self.s.extract("west",[creation("west/1",fact,"event",fact,[("票","票色","蓝色")])])
        mid,row=next(iter(self.s.service.store.records(self.s.worker,"memories").items()))
        c=dict(self.s.worker,at=self.s.at.isoformat())
        self.s.service.store.commit(c,{"op_id":"store-old","expected_epoch":self.s.service.store.current_epoch(c),
                                    "changes":[change("memories",mid,{**row,"storage":"archived"})]})
        question="我对珊珊讲的「车站」那件事呢？"
        ctx,ref,prepared=self.ask(1,question)
        messages=prepared["egg_job"]["messages"]
        note,=[m["content"] for m in messages if m["source"]=="main_lookup_notice"]
        self.assertIn("车站",note)
        self.assertNotIn("蓝色",str(messages))
        self.assertNotIn("west/1",str(messages))
        self.assertEqual([m["source_ref"] for m in messages if m["source"]=="library_user"],["east/1"])
        def read(shelf,action="search",**fields):
            return self.s.rpc("egg.library",ctx,{"action":action,"shelf":shelf,"user_event_ref":ref,**fields})
        docs=read("archive",query="蓝色")["documents"]
        self.assertEqual(len(docs),1)
        self.assertIn("蓝色",read("archive","read",id=docs[0]["id"])["documents"][0]["text"])
        self.assertFalse(read("turns",query="密语")["documents"])
        rows=read("turns",query="花市")["documents"]
        self.assertEqual(read("turns","read",id=rows[0]["id"])["documents"][0]["assistant"],"过几天就能用上。")
        docs=read("documents",query="收集戏票")["documents"]
        published=next(d for d in docs if d["kind"]=="已发布角色设定")
        self.assertIn("收集戏票",read("documents","read",path=published["path"])["documents"][0]["text"])
        self.s.rpc("session.egg",dict(ctx,user_id="guest"),{"action":"locate"},error="denied")
        self.s.rpc("egg.library",dict(ctx,user_id="guest"),{"user_event_ref":ref,"action":"search","shelf":"turns"},error="denied")
        self.s.append(ctx,ref,question,"查到了。")
        self.s.rpc("egg.library",ctx,{"user_event_ref":ref,"action":"search","shelf":"turns"},error="denied")

    def test_withdrawn_grounding_and_private_answer_do_not_reappear(self):
        self.ask(1,"我刚刚和珊珊聊了什么？","你去车站买了蓝色戏票。")
        service=self.s.service
        c=dict(self.s.worker,at=self.s.at.isoformat())
        profile=service.store.records(c,"profiles")["current"]
        service.store.commit(c,{"op_id":"withdraw","expected_epoch":service.store.current_epoch(c),
                                "changes":[change("profiles","current",{**profile,"revoked_refs":["west/1"]})]})
        _,_,data=self.ask(2,"原话呢？","花市的门票收好了。")
        self.assertNotIn("蓝色戏票",json.dumps(data,ensure_ascii=False))
        main=self.s.prepare(context("normal"),"normal/1","你好。")
        self.assertNotIn("馆员",str(main["profile_text"]))
        self.assertNotIn("你去车站买了蓝色戏票。",str(main))
        _,_,data=self.ask(3,"我对珊珊说的“车站”那句话呢？")
        self.assertNotIn("蓝色戏票",str(data))
        self.assertNotIn("west/1",str(data))
        self.assertTrue(any(m["source"]=="main_lookup_notice" for m in data["egg_job"]["messages"]))

    def test_quote_prefetch_and_verification_keep_speaker_time_and_ref(self):
        self.s.at=self.s.at.replace(hour=19,minute=57)
        self.s.append(context("confession"),"confession/1","我喜欢你","我听见了。")
        for i in range(4):
            self.s.at+=timedelta(minutes=1)
            self.s.append(context("later",i+1),f"later/{i}","无关的较新对话。","嗯。")
        _,_,first=self.ask(1,"你觉得我对珊珊说的“我喜欢你”是真的吗","你说过这句话。")
        _,_,challenge=self.ask(2,"你说话幻觉很重","这句是你说的。")
        _,_,follow=self.ask(3,"请再核实一下是谁说的。","这句是你说的。")
        for data in (first,challenge,follow):
            self.assertEqual(data["egg_job"]["main_quote_check"],{"quote":"我喜欢你","source_ref":"confession/1",
                             "source":"library_user","asks_sincerity":True})
            messages=data["egg_job"]["messages"]
            self.assertEqual([m["content"] for m in messages if m["source"]=="library_user"],["我喜欢你"])
            self.assertEqual([m["content"] for m in messages if m["source"]=="library_reply"],["我听见了。"])
            self.assertIn("珊珊",next(m["content"] for m in messages if m["source"]=="published_persona"))
            self.assertIn("19:57",next(m["spoken_at"] for m in messages if m["source"]=="library_user"))
            self.assertFalse(any(m["source"]=="main_lookup_notice" for m in messages))
            self.assertNotIn("egg_verified_answer",data)
        receipts=self.s.service.store.records(self.s.worker,"egg_turns").values()
        self.assertEqual([(t["consulted_library"],t["library_refs"]) for t in receipts],
                         [(True,["confession/1"])]*3)
        _,_,data=self.ask(4,"她怎么回的？")
        self.assertNotIn("main_quote_check",data["egg_job"])
        self.assertIn("我听见了。",[m["content"] for m in data["egg_job"]["messages"] if m["source"]=="library_reply"])

    def test_quote_check_only_binds_an_unambiguous_attribution_question(self):
        self.s.append(context("same"),"same/1","晚安","晚安")
        _,_,data=self.ask(1,"「晚安」是谁说的？","两人都说了。")
        self.assertNotIn("main_quote_check",data["egg_job"])
        _,_,data=self.ask(2,"「过几天就能用上」是谁说的？","这句是角色说的。")
        self.assertEqual(data["egg_job"]["main_quote_check"],{"quote":"过几天就能用上","source_ref":"east/1",
                         "source":"library_reply","asks_sincerity":False})
        _,_,data=self.ask(3,"怎么理解「过几天就能用上」？")
        self.assertNotIn("main_quote_check",data["egg_job"])

    def test_challenge_rechecks_legacy_user_question_without_replaying_invention(self):
        self.s.append(context("confession"),"confession/1","我喜欢你","我听见了。")
        ctx=dict(context(self.egg,1,"egg"),project_id="南街")
        self.s.append(ctx,"legacy","你觉得我对珊珊说的“我喜欢你”是真的吗","笔记里圈出“虚构引文”。")
        self.assertFalse(next(iter(self.s.service.store.records(self.s.worker,"egg_turns").values())).get("consulted_library"))
        _,_,data=self.ask(2,"你说话幻觉很重")
        messages=data["egg_job"]["messages"]
        self.assertEqual(["confession/1"],[m["source_ref"] for m in messages if m["source"]=="library_user"])
        self.assertNotIn("虚构引文",str(messages))

    def test_transcript_answer_cannot_repeat_internal_shelf_names(self):
        self.ask(1,"你好。","我翻过（archive）的记录。")
        _,_,data=self.ask(2,"第1回你说了什么？")
        self.assertNotIn("archive",data["egg_verified_answer"])

    def test_role_name_only_and_addressing_without_quote(self):
        _,_,data=self.ask(1,"珊珊平时爱做什么？","她收集戏票。")
        sources={m["source"] for m in data["egg_job"]["messages"]}
        self.assertIn("published_persona",sources)
        self.assertNotIn("library_user",sources)
        _,_,data=self.ask(2,"我向她表白的时候呢？")
        sources={m["source"] for m in data["egg_job"]["messages"]}
        self.assertTrue({"published_persona","library_user","library_reply"}<=sources)

    def test_quoted_phrase_must_be_spoken_verbatim_and_inside_the_excerpt(self):
        self.s.append(dict(context("plain"),project_id="秋风 秋雨"),"words/1","秋风很凉，秋雨未至。","嗯。")
        _,_,data=self.ask(1,'那句"秋风 秋雨"呢？',"目前查不到那句。")
        sources={m["source"] for m in data["egg_job"]["messages"]}
        self.assertIn("main_lookup_notice",sources)
        self.assertNotIn("library_user",sources)
        self.assertNotIn("main_quote_check",data["egg_job"])
        self.s.append(context("long"),"words/2","开头。"*160+"灯火渐远。","嗯。")
        _,_,data=self.ask(2,'从"灯火渐远"能看出什么？')
        line,=[m for m in data["egg_job"]["messages"] if m["source"]=="library_user"]
        self.assertEqual(line["source_ref"],"words/2")
        self.assertIn("灯火渐远",line["content"])
        self.assertLessEqual(len(line["content"]),420)

    def test_quoted_project_limits_both_matches_and_recent_fallback(self):
        _,_,data=self.ask(1,"在「东街」项目我跟她说的“门票”那句话呢？","提到花市的门票。")
        messages=data["egg_job"]["messages"]
        self.assertEqual(["east/1"],[m["source_ref"] for m in messages if m["source"]=="library_user"])
        self.assertNotIn("main_lookup_notice",{m["source"] for m in messages})
        for n,question in enumerate(("在「东街」项目我跟她说的“蓝色”那句话呢？","你说话幻觉很重","再核实一下。"),2):
            _,_,data=self.ask(n,question,"没找到包含这个词的公开原话。")
            messages=data["egg_job"]["messages"]
            note,=[m["content"] for m in messages if m["source"]=="main_lookup_notice"]
            self.assertIn("蓝色",note)
            self.assertEqual(["east/1"],[m["source_ref"] for m in messages if m["source"]=="library_user"])
            self.assertNotIn("west/1",str(messages))
            self.assertNotIn("main_quote_check",data["egg_job"])

    def test_replay_is_seven_isolated_days_and_keeps_live_queue_unchanged(self):
        before=self.s.rpc("job.status",self.s.worker,{})
        report=self.s.rpc("lab.replay",self.s.worker,{})
        self.assertEqual({x["day"] for x in report["steps"]},set(range(1,8)))
        self.assertEqual(report["passed"],len(report["steps"]),report)
        self.assertEqual(self.s.rpc("job.status",self.s.worker,{}),before)

    def test_receipt_feedback_survives_restart_and_muted_fact_stays_out_of_lookup(self):
        owner="云鹤展厅插件验收"
        source="云鹤展厅插件验收的编号定为「0928」。"
        self.s.append(dict(context("source"),project_id="东街"),"dated-proof",source,"收到。")
        self.s.extract("source",[creation("dated-proof",source,"fact",source,[(owner,"acceptance_number","0928")],entities=[owner])])
        def lookup(sid):
            ctx=dict(context(sid),project_id="西街")
            payload={"user_text":"云鹤展厅的验收编号是什么？只报编号。","user_event_ref":sid+"-ref"}
            got=self.s.rpc("turn.prepare",ctx,{**payload,"allow_direct_answer":True,"recent_public":[]})
            self.assertEqual(got["exact_answer"],"0928")
            self.s.rpc("turn.append",ctx,{**payload,"assistant_event_ref":sid+"-a","assistant_text":got["exact_answer"],
                       "assistant_message_id":sid+"-message","op_id":sid+"-append","completed_at":self.s.at.isoformat()})
        lookup("new")
        p={"session":"new","message":"new-message"}
        data=self.s.rpc("reply.basis",self.s.worker,p)
        item,=data["items"]
        self.assertEqual((item["quote"],item["project"]),(source,"东街"))
        self.assertTrue(self.s.rpc("reply.basis",self.s.worker,{**p,"action":"mute","target":item["target"]})["items"][0]["muted"])
        self.assertTrue(self.s.rpc("reply.basis",self.s.worker,{**p,"action":"wrong"})["wrong"])
        self.s.restart()
        self.assertTrue(self.s.rpc("reply.basis",self.s.worker,p)["wrong"])
        ctx = dict(context("again"), project_id="西街")
        question = "云鹤展厅的验收编号是什么？"
        after = self.s.rpc("turn.prepare", ctx, {"user_event_ref":"again-ref","user_text":question,
                           "recent_public":[], "allow_direct_answer":True})
        self.assertNotIn("0928", str(after))
        lookup = self.s.rpc("memory.query", ctx, {"user_event_ref":"again-ref","query":{}})
        self.assertNotIn("0928", str(lookup))
        _,_,data=self.ask(1,"我对珊珊说的『插件验收』这句话呢？")
        self.assertNotIn("0928",str(data))
        self.assertNotIn("dated-proof",str(data))
        self.assertIn("main_lookup_notice",{m["source"] for m in data["egg_job"]["messages"]})
        self.assertFalse(self.s.rpc("reply.basis",dict(self.s.worker,role_id="role-b"),p)["tracked"])
        self.assertFalse(self.s.rpc("reply.basis",dict(self.s.worker,user_id="guest"),p)["tracked"])

    def test_only_explicit_outcomes_close_a_plan(self):
        def finish(n,text):
            ctx=context("plans",n)
            self.s.prepare(ctx,"plan-"+str(n),text)
            self.s.append(ctx,"plan-"+str(n),text,"听到了。")
        finish(1,"如果我明天去面试呢？")
        self.assertFalse(self.s.service.store.records(self.s.worker,"followups"))
        finish(2,"我明天去面试。")
        self.s.at+=timedelta(days=3)
        finish(3,"帮我写段代码。")
        finish(4,"我朋友面试通过了。")
        finish(5,"我的面试还没有通过，在等结果。")
        row,=self.s.service.store.records(self.s.worker,"followups").values()
        self.assertEqual(row["status"],"open")
        self.assertNotIn("result_ref",row)
        finish(6,"面试已经通过了。")
        row,=self.s.service.store.records(self.s.worker,"followups").values()
        self.assertEqual((row["status"],row["result_ref"]),("done","plan-6"))
