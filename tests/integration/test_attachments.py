import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from persona_memory.app.demo import Story, context
from persona_memory.retrieval.api import serialize_public_item


class AttachmentMemoryTests(unittest.TestCase):
    def test_attachment_uses_serialized_bytes_even_for_quoted_multibyte_content(self):
        text = '账册写着“壹”，另一栏是 "分隔"。\n' * 45
        self.prepare([self.ref("账册.txt", text.encode("utf-8"))])
        self.capture()
        self.story.append(self.owner, "chat/1", "附件给你。", "收到。")
        prepared = self.story.prepare(context("read"), "read/1", "能找一下账册的文件吗？")
        item, = prepared["public_items"]
        self.assertIn("账册", item["text"])
        cost = len(serialize_public_item(item).encode("utf-8"))
        self.assertEqual(cost, prepared["budget"]["used_tokens"])
        self.assertLessEqual(cost, 600)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ,DSH_HOME=str(self.root/"dsh"))
        env.start()
        self.addCleanup(env.stop)
        self.story = Story(self.root/"out")
        self.addCleanup(lambda:self.story.service.close())
        self.owner = {**context("chat"),"project_id":"A","project_name":"虚构项目"}

    def ref(self,name,raw,kind="file"):
        digest = hashlib.sha256(raw).hexdigest()
        directory = self.root/"dsh/attachments/v1"
        address = (directory/"objects"/digest[:2]/digest if kind=="image"
                   else directory/"files"/digest[:2]/digest/name)
        address.parent.mkdir(parents=True,exist_ok=True)
        address.write_bytes(raw)
        return {"type":kind,"attachment":{"attachmentId":"sha256:"+digest,"bytes":len(raw),"name":name,
                                        **({"mediaType":"image/png"} if kind=="image" else {})}}

    def prepare(self,refs):
        return self.story.rpc("turn.prepare",self.owner,{"user_event_ref":"chat/1","user_text":"附件给你。",
                              "recent_public":[],"attachment_refs":refs})

    def capture(self,index=0):
        return self.story.rpc("attachment.capture",self.owner,{"user_event_ref":"chat/1","index":index})

    def test_copy_annotation_retrieve_revoke_without_touching_dsh_original(self):
        a = self.ref("清单.md","清晨的集市摆着红伞。".encode())
        self.prepare([a])
        saved = self.capture()
        self.assertEqual(self.capture()["memory_id"],saved["memory_id"])
        self.assertEqual(Path(saved["path"]).read_text(encoding="utf8"),"清晨的集市摆着红伞。")
        report = {"user_event_ref":"chat/1","index":0,"basis":"文件文字摘录","note":"集市摆着红伞"}
        self.story.rpc("attachment.annotate",self.owner,{**report,"note":"作者是国王。"},error="invalid_input")
        self.story.rpc("attachment.annotate",self.owner,report)
        self.story.append(self.owner,"chat/1","附件给你。","收到。")
        self.story.maintain()
        mid = saved["memory_id"]
        note = next((self.story.role_dir/"长期记忆").rglob(mid+".md"))
        self.assertIn("集市摆着红伞",note.read_text(encoding="utf8"))
        self.assertIn("[打开本地附件]",note.read_text(encoding="utf8"))
        self.story.restart()
        self.assertTrue(any("集市摆着红伞" in i["text"] and "虚构项目" in i["text"]
                 for i in self.story.prepare(context("other"),"other/1","能找一下红伞的文件吗？")["public_items"]))
        self.assertFalse(self.story.prepare(dict(context("guest"),user_id="guest"),"guest/1","我发过哪些文件？")["public_items"])
        outsider=dict(context("other-user"),user_id="guest")
        self.story.prepare(outsider,"guest/2","请忘掉清单.md。")
        res=self.story.rpc("memory.action",outsider,{"op_id":"guest-withdraw","user_event_ref":"guest/2",
            "action":"revoke","target_hint":"清单.md"})
        self.assertNotEqual(res["state"],"ready")
        owner=context("original-owner")
        self.story.prepare(owner,"owner/3","请忘掉清单.md。")
        res=self.story.rpc("memory.action",owner,{"op_id":"withdraw-attachment","user_event_ref":"owner/3",
            "action":"revoke","target_hint":"清单.md"})
        self.assertEqual(res["state"],"ready")
        self.story.service.export("role-a")
        self.assertFalse(Path(saved["path"]).exists())
        self.assertFalse(note.exists())
        self.assertFalse(self.story.prepare(context("post"),"post/1","能找一下红伞的文件吗？")["public_items"])
        self.assertEqual(len(list((self.root/"dsh").rglob("清单.md"))),1)

    def test_invalid_text_path_bytes_and_unrelated_event_are_never_ingested(self):
        a=self.ref("雨棚.txt",b"fiction")
        arbitrary=self.root/"sensitive.txt"
        arbitrary.write_text("other file")
        self.prepare([{**a,"attachment":{**a["attachment"],"path":str(arbitrary)}}])
        self.story.rpc("attachment.capture",self.owner,{"user_event_ref":"different","index":0},error="denied")
        self.story.rpc("attachment.capture",self.owner,{"user_event_ref":"chat/1","index":2},error="denied")
        self.assertEqual(Path(self.capture()["path"]).read_text(),"fiction")
        ctx=context("no-file")
        self.story.prepare(ctx,"no-file/1",str(arbitrary))
        self.story.rpc("attachment.capture",ctx,{"user_event_ref":"no-file/1","index":0},error="denied")

    def test_worker_document_reads_only_the_owners_live_annotation_and_source(self):
        self.prepare([self.ref("行程.txt","飞机抵达蓝桥。".encode())])
        saved = self.capture()
        self.story.rpc("attachment.annotate",self.owner,{"user_event_ref":"chat/1","index":0,
                       "basis":"文件文字摘录","note":"抵达蓝桥"})
        self.story.append(self.owner,"chat/1","附件给你。","收到。")
        owner_job = self.story.job("extract",source_session_id="chat")
        def browse(job,**kw):
            return self.story.rpc("job.files",self.story.worker,{"job_id":job["job_id"],**kw})["documents"]
        matches = browse(owner_job,action="search",query="蓝桥")
        annotation = next(r for r in matches if r["kind"]=="附件批注")
        source = next(r for r in matches if r["kind"]=="用户发言来源")
        self.story.service.export("role-a")
        self.assertTrue((self.story.role_dir/source["path"]).is_file())
        content = browse(owner_job,action="read",path=annotation["path"])[0]
        self.assertIn("抵达蓝桥",content["text"])
        self.assertEqual(content["sources"][0]["project_name"],"虚构项目")
        self.assertNotIn(saved["path"],str(content))
        self.assertNotIn("sha256",str(content))
        self.story.append(dict(context("guest-job"),user_id="guest"),"guest-job/1","稍后再查。","好的。")
        self.story.worker = dict(self.story.worker,user_id="guest")
        guest_job = self.story.job("extract",source_session_id="guest-job")
        self.assertFalse(browse(guest_job,action="search",query="蓝桥"))
        self.story.rpc("job.files",self.story.worker,{"job_id":guest_job["job_id"],"action":"read","path":annotation["path"]},
                       error="not_found")

    def test_image_keywords_and_subtitles_are_bound_to_the_actual_media(self):
        from PIL import Image
        image=io.BytesIO()
        Image.new("RGB",(24,16),"red").save(image,format="PNG")
        audio=io.BytesIO()
        with wave.open(audio,"wb") as w:
            w.setparams((1,2,16000,0,"NONE","not compressed"))
            w.writeframes(bytes(3200))
        self.prepare([self.ref("虚构:素材.png",image.getvalue(),"image"),
                      self.ref("市场.wav",audio.getvalue()),
                      self.ref("市场.srt","1\n00:00:00,000 --> 00:00:00,100\n小贩穿着一件蓝雨衣。".encode()),
                      self.ref("别的.vtt","WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n另一个节目。".encode())])
        for i in range(4):
            self.capture(i)
        def report(index,basis,**data):
            return {"user_event_ref":"chat/1","index":index,"basis":basis,**data}
        self.story.rpc("attachment.annotate",self.owner,report(1,"同次上传字幕",subtitle_index=3,note=""),error="denied")
        self.story.rpc("attachment.annotate",self.owner,report(1,"同次上传字幕",subtitle_index=2,note=""))
        self.story.rpc("attachment.annotate",self.owner,report(0,"视觉模型识别",note="白底上有红色半圆形伞面。"))
        self.story.restart()
        for i,(q,expected) in enumerate([
            ("帮我找上次的红伞图片。","红色半圆形伞面"),
            ("我上传的语音里提到蓝雨衣了吗？","同次上传字幕"),
            ("上次白猫的图片是哪张？",None),
        ]):
            rows=self.story.prepare(context("search-"+str(i)),"search-"+str(i),q)["public_items"]
            if expected:
                self.assertTrue(any(expected in entry["text"] for entry in rows),q)
            else:
                self.assertFalse(rows,q)
