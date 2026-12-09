"""G01/G06. All inputs are synthetic and all reads use normal service entry points."""
from contextlib import closing
import io
import json
import sqlite3
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image
from persona_memory.app.common import change,stable_id
from persona_memory.app.demo import context,creation
from persona_memory.retrieval.material import serialize_public_item
from persona_memory.retrieval.local_embedding import DIM
import test_attachments as fixture


VERSION="0.4.2-rc.14"
TITLE=VERSION+" 合成评测"
HEADER="指标 | 基准 | 本次 | 单位"
TABLE="\n".join([TITLE,HEADER]+[f"海港第{i:02d}项 | {40+i}.10 | {60+i}.25 | 百分比" for i in range(1,17)])


class MediaFamilyTests(unittest.TestCase):
    setUp=fixture.AttachmentMemoryTests.setUp
    ref=fixture.AttachmentMemoryTests.ref
    prepare=fixture.AttachmentMemoryTests.prepare
    capture=fixture.AttachmentMemoryTests.capture

    def chart(self):
        image=io.BytesIO()
        Image.new("RGB",(48,40),"white").save(image,format="PNG")
        self.prepare([self.ref("海港评测.png",image.getvalue(),"image")])
        saved=self.capture()
        self.story.rpc("attachment.annotate",self.owner,{"user_event_ref":"chat/1","index":0,
                       "basis":"视觉模型识别","note":TABLE})
        self.story.append(self.owner,"chat/1","附件给你。","收到了。")
        self.mid=saved["memory_id"]
        return Path(saved["path"])

    def rows(self):
        return self.story.service.store.records(self.story.worker,"memories")

    def ask(self,session,text,n=1,user="local-user"):
        c=dict(context(session,n),user_id=user)
        return self.story.prepare(c,f"{session}/{n}",text)

    def test_chart_directory_budget_continuation_and_attribution(self):
        file=self.chart()
        self.story.restart()
        parent=self.rows()[self.mid]
        parts=[self.rows()[key] for key in parent["chunk_ids"]]
        self.assertGreaterEqual(len(parts),2)
        self.assertEqual(len(parts),len(parent["chunk_directory"]))
        graph=self.story.service.store.records(self.story.worker,"associations")
        self.assertEqual(next(iter(graph.values()))["attachment_families"][self.mid],parent["chunk_ids"])
        self.assertTrue((file.parent/"总览.md").is_file())
        for i,row in enumerate(parts):
            self.assertIn(HEADER,row["body"])
            self.assertIn(f"·{i+1}/{len(parts)}",row["body"])
            self.assertEqual(row["source_user"],"local-user")
            self.assertEqual((row["parent_id"],row["group_id"],row["sha256"],row["evidence_refs"]),
                             (self.mid,self.mid,parent["sha256"],["chat/1"]))
            self.assertEqual((row["prev_id"],row["next_id"]),(parts[i-1]["memory_id"] if i else None,
                             parts[i+1]["memory_id"] if i+1<len(parts) else None))
            self.assertTrue((file.parent/f"片段-{i+1:02d}.md").is_file())
            from persona_memory.retrieval.media import passage,size
            self.assertLessEqual(size(passage(row)),520)
        q=VERSION+"效果怎么样"
        c=context("fresh")
        answer=self.ask("fresh",q)
        first,=answer["public_items"]
        self.assertIn("视觉模型识别",first["text"])
        self.assertRegex(first["text"],r"\d+\.25")
        self.assertIn("接着看",first["text"])
        self.assertNotIn("speaker",first)
        self.assertLessEqual(len(serialize_public_item(first).encode()),600)
        self.story.append(c,"fresh/1",q,"我看到了这些数值。")
        found=first["text"]
        for i in range(2,len(parts)+2):
            q="请接着看其余指标。"
            got=self.ask("fresh",q,i)
            if not got["public_items"]: break
            found+="\n"+got["public_items"][0]["text"]
            self.assertLessEqual(got["budget"]["used_tokens"],600)
            self.story.append(context("fresh",i),f"fresh/{i}",q,"收到了。")
        for i in range(1,17):
            self.assertIn(f"海港第{i:02d}项 | {40+i}.10 | {60+i}.25 | 百分比",found)
        for text in ("随便聊聊吧。","你感觉怎么样？","我亲口说过「海港第01项」吗？","你还记得我说过什么吗？"):
            self.assertFalse(self.ask("empty"+str(len(text)),text)["public_items"])
        self.assertFalse(self.ask("guest",VERSION+"效果怎么样",user="other-user")["public_items"])

    def test_document_preserves_middle_tail_and_reserved_filename(self):
        fragments=[f"第{i}节\n"+"港口记录平潮与退潮时的水深。" * 6 for i in range(1,32)]
        fragments[14]+="\n紫杉观测站保温值为 73.41 摄氏度。"
        fragments[-1]+="\n银杏码头封箱代字为 TAIL-872。"
        body="\n\n".join(fragments)
        self.assertGreater(len(body),2000)
        self.prepare([self.ref("总览.md",body.encode())])
        saved=self.capture()
        self.story.append(self.owner,"chat/1","附件给你。","收到。")
        self.assertEqual(Path(saved["path"]).read_text(encoding="utf8"),body)
        self.assertEqual(self.rows()[saved["memory_id"]]["attachment"]["excerpt"],body)
        self.story.restart()
        for i,(q,expected) in enumerate((("紫杉观测站保温值是多少？","73.41"),("银杏码头封箱代字是什么？","TAIL-872"))):
            result=self.ask("look"+str(i),q)
            self.assertIn(expected,str(result["public_items"]),q)
            self.assertLessEqual(result["budget"]["used_tokens"],600)

    def test_lifecycle_both_ends_three_readers_and_atomic_rollback(self):
        file=self.chart()
        s=self.story.service
        c=dict(self.story.worker,at=self.story.at.isoformat(),user_id="local-user")
        keys=[self.mid,*self.rows()[self.mid]["chunk_ids"]]
        counter=0
        def commit(edits):
            nonlocal counter
            counter+=1
            return s.store.commit(c,{"op_id":"family"+str(counter),"expected_epoch":s.store.current_epoch(c),"changes":edits,
                         "export_keys":[{"object_kind":"memory","object_id":x["key"]} for x in edits if x["collection"]=="memories"]})
        def lifecycle(key,state):
            row=s.store.attachment_head(c,key)
            if state in ("mute","wrong","unmute","unwrong"):
                target=stable_id("feedback","local-user",key)
                prev=s.store.records(c,"feedback").get(target,{})
                return change("feedback",target,{**prev,"user_id":"local-user","target":key,
                              state.removeprefix("un"):not state.startswith("un")})
            if state=="retire":
                return {"collection":"memories","key":key,"operation":"retire"}
            return change("memories",key,{**row,"status":"current","storage":"archived" if state=="archive" else "active",
                                          "archived_at":c["at"]})
        epoch=s.store.current_epoch(c)
        with self.assertRaises(ValueError):
            commit([lifecycle(keys[-1],"archive"),change("memories","invalid",{"kind":"broken"})])
        self.assertEqual(s.store.current_epoch(c),epoch)
        self.assertTrue(all(self.rows()[k]["storage"]=="active" for k in keys))
        egg=self.story.rpc("session.egg",context("desk"),{"action":"enter","op_id":"enter"})["egg_session_id"]
        n=0
        def visible(expected,user="local-user"):
            nonlocal n
            n+=1
            q=VERSION+"效果怎么样"
            main=dict(context("q"+str(n)),user_id=user)
            ref="q"+str(n)
            prepared=self.story.prepare(main,ref,q)
            more=self.story.rpc("memory.query",main,{"user_event_ref":ref,"query":{}})
            self.assertEqual(bool(prepared["public_items"] or more["public_items"]),expected)
            shelf=egg
            if user!="local-user":
                lobby=dict(context("guest-lobby"),user_id=user)
                shelf=self.story.rpc("session.egg",lobby,{"action":"enter","op_id":"enter-guest"})["egg_session_id"]
            eggctx=dict(context(shelf,n,"egg"),user_id=user)
            er="e"+str(n)
            self.story.prepare(eggctx,er,VERSION+"在长期记忆里吗？")
            result=self.story.rpc("egg.library",eggctx,{"user_event_ref":er,"shelf":"documents","action":"search","query":VERSION})
            self.assertEqual(bool(result["documents"]),expected)
        visible(True)
        visible(False,"other-user")
        for end in (keys[0],keys[-1]):
            for hide,undo in (("mute","unmute"),("wrong","unwrong"),("archive","restore"),("retire","restore")):
                with self.subTest(target=end,action=hide):
                    commit([lifecycle(end,hide)])
                    visible(False)
                    self.assertEqual(s.store.active_attachments(c),[])
                    s.export(c["role_id"])
                    self.assertFalse(file.exists())
                    self.assertFalse(any(file.parent.glob("*.md")))
                    commit([lifecycle(keys[-1] if end==keys[0] else keys[0],undo)])
                    s.export(c["role_id"])
                    self.assertTrue(file.is_file())
                    visible(True)

    def test_real_legacy_single_without_family_metadata(self):
        self.prepare([self.ref("旧档.txt","薄荷仓库的压力是 714 千帕。".encode())])
        saved=self.capture()
        self.story.append(self.owner,"chat/1","附件给你。","好的。")
        key=saved["memory_id"]
        old=self.rows()[key]
        for field in ("group_id","part_index","part_total","media_layout","sha256","source_user"):
            old.pop(field,None)
        s=self.story.service
        c=dict(self.story.worker,at=self.story.at.isoformat())
        s.store.commit(c,{"op_id":"legacy","expected_epoch":s.store.current_epoch(c),"changes":[change("memories",key,old)]})
        self.story.restart()
        self.assertIn("714",str(self.ask("legacylookup","薄荷仓库压力是多少？")["public_items"]))
        context2=context("withdraw")
        self.story.prepare(context2,"withdraw/1","请忘掉旧档.txt。")
        self.assertEqual(self.story.rpc("memory.action",context2,{"op_id":"legacy-revoke","user_event_ref":"withdraw/1",
                         "action":"revoke","target_hint":"旧档.txt"})["state"],"ready")
        self.assertFalse(self.ask("post","薄荷仓库压力是多少？")["public_items"])

    def test_cold_vectors_maintenance_offline_recovery_and_cache(self):
        self.chart()
        ordinary="云台的钟楼需要黄铜钟摆。"
        self.story.append(context("clock"),"clock/1",ordinary,"收到")
        self.story.extract("clock",[creation("clock/1",ordinary,"event",ordinary,[])])
        engine=self.story.service.embedding
        dim=DIM
        def count():
            with closing(sqlite3.connect(self.story.database)) as db:
                return {r[0] for r in db.execute("SELECT memory_id FROM memory_vectors")}
        self.assertFalse(count())
        with patch.object(engine,"space",side_effect=OSError("offline")):
            self.story.maintain()
            self.assertFalse(count())
            self.assertIn("视觉模型识别",str(self.ask("no-model",VERSION+"效果怎么样")["public_items"]))
        engine.retry_at=0
        with patch.object(engine,"space",return_value=("ollama","fixture",dim,1)),patch.object(engine,"encode",
                side_effect=lambda texts,t:[[1.0]+[0.0]*(dim-1) for _ in texts]) as encode:
            self.story.maintain()
            self.assertEqual(count(),set(self.rows()))
            calls=encode.call_count
            self.story.maintain()
            self.assertEqual(encode.call_count,calls)

    def test_local_catalog_time_new_question_and_midnight(self):
        self.story.at=datetime.fromisoformat("2026-12-01T23:47:55+00:00")
        utterance="我给东港留了两把黄铜钥匙。"
        self.story.append(context("east"),"east/1",utterance,"收到。")
        self.story.extract("east",[creation("east/1",utterance,"event",utterance,[])])
        self.story.at=datetime.fromisoformat("2026-12-02T05:54:00+00:00")
        self.chart()
        self.story.at=datetime.fromisoformat("2026-12-03T13:50:00+08:00")
        answer=self.ask("yesterday","我昨天又和你说什么话吗")["verified_answer"]
        self.assertEqual((answer["day"],answer["records"][0]["time"]),("2026-12-02","07:47"))
        self.assertIn("黄铜钥匙",str(answer["records"]))
        egg=self.story.rpc("session.egg",context("lobby"),{"action":"enter","op_id":"enter"})["egg_session_id"]
        self.story.append(context(egg,1,"egg"),"egg/old","你怎么看珊珊？","她很喜欢旧唱片。")
        ec=context(egg,2,"egg")
        result=self.story.prepare(ec,"egg/now","查一下 "+VERSION+" 在哪个工作区里")
        self.assertIn("长期记忆",result["egg_verified_answer"])
        self.assertIn("虚构项目",result["egg_verified_answer"])
        self.assertNotIn("唱片",str(result))
        self.assertNotIn("怎么看珊珊",str(result))
        for shelf in ("turns","documents"):
            search=self.story.rpc("egg.library",ec,{"user_event_ref":"egg/now","shelf":shelf,"action":"search",
                                "query":"附件给你" if shelf=="turns" else VERSION})["documents"][0]
            key="id" if shelf=="turns" else "path"
            page=self.story.rpc("egg.library",ec,{"user_event_ref":"egg/now","shelf":shelf,"action":"read",key:search[key]})
            self.assertIn("13:54",str(page))
            self.assertNotIn("05:54",str(page))

    def test_native_feedback_withdraws_every_projection_and_user_undo_restores_it(self):
        file=self.chart()
        q=VERSION+"效果怎么样"
        c=context("reader")
        self.ask("reader",q)
        self.story.rpc("turn.append",c,{"op_id":"append-reader","user_event_ref":"reader/1","user_text":q,
                       "assistant_message_id":"display","assistant_event_ref":"reader/reply",
                       "assistant_text":"这些是附件上的结果。","completed_at":self.story.at.isoformat()})
        def panel(action,**extra):
            return self.story.rpc("reply.basis",self.story.worker,{"action":action,"session":"reader","message":"display",**extra})
        selected=next(r["target"] for r in panel("read")["items"] if r["kind"]=="附件")
        for hide,undo in (("wrong","unwrong"),("mute","unmute")):
            panel(hide,target=selected)
            self.assertFalse(file.exists())
            self.assertFalse(self.ask("reader-"+hide,q)["public_items"])
            panel(undo,target=selected)
            self.assertTrue(file.is_file())
        self.story.prepare(context("management"),"managed","请忘掉海港评测.png。")
        result=self.story.rpc("memory.action",context("management"),{"op_id":"withdraw-family","user_event_ref":"managed",
                       "action":"revoke","target_hint":"海港评测.png"})
        self.assertEqual(result["state"],"ready")
        self.assertFalse(file.exists())
        self.assertFalse(any(file.parent.glob("*.md")))

    def test_local_day_start_included_and_today_midnight_excluded_for_unfiled_speech(self):
        for i,ts in enumerate(("2026-12-01T15:59:59+00:00","2026-12-01T16:00:00+00:00",
                               "2026-12-01T23:47:55+00:00","2026-12-02T16:00:00+00:00")):
            self.story.at=datetime.fromisoformat(ts)
            self.story.append(context("note"+str(i)),f"n/{i}","今天有一条尚未整理的消息。","好的。")
        self.story.at=datetime.fromisoformat("2026-12-03T13:50:00+08:00")
        value=self.ask("date","我昨天又和你说什么话吗")["verified_answer"]
        self.assertEqual(value["status"],"activity_only")
        self.assertEqual(value["day"],"2026-12-02")
        self.assertEqual(sorted(value["activity_times"]),["00:00","07:47"])
        self.assertNotIn("尚未整理",str(value))

    def test_formatted_vision_preamble_preserves_actual_table_title_on_every_piece(self):
        from persona_memory.retrieval.media import split, size, label
        row={"source":{"project_name":"海湾"},"attachment":{"name":"截图.png","basis":"视觉模型识别"}}
        note="**图片内容描述：**\n这张截图的标题为“"+TITLE+"”。\n**表格数据转录：**\n| "+TITLE+" |\n| :--- |\n"+TABLE.split("\n",1)[1]
        parts=split(row,note)
        self.assertGreaterEqual(len(parts),2)
        for body,_ in parts:
            self.assertTrue(body.startswith("〔"+TITLE+"·"))
            self.assertIn(HEADER,body)
            self.assertLessEqual(size(label(row)+body),520)

    def test_tool_reads_adjacent_section_within_the_same_turn_allowance(self):
        doc="机房清册\n# 绝缘帽\n绝缘帽承重 17 牛。\n# 渡口钟\n渡口钟延迟 36 秒。\n# 其他设备\n"+"已抄录日常巡查情况。" * 30
        self.prepare([self.ref("巡视清册.md",doc.encode())])
        self.capture()
        self.story.append(self.owner,"chat/1","附件给你。","收好。")
        c=context("tool")
        first=self.story.prepare(c,"tool/1","请找一下绝缘帽的文件。")
        second=self.story.rpc("memory.query",c,{"user_event_ref":"tool/1","query":{}})
        self.assertIn("17 牛",str(first["public_items"]))
        self.assertIn("36 秒",str(second["public_items"]))
        self.assertEqual(second["budget"]["used_items"],2)
        cost=sum(len(serialize_public_item(x).encode()) for x in first["public_items"]+second["public_items"])
        self.assertEqual(cost,second["budget"]["used_tokens"])
        self.assertLessEqual(cost,600)
