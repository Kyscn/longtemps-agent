import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from persona_memory.app.demo import HABIT, Story, context, creation


class WorkerDocumentsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.s = Story(Path(temp.name))
        self.addCleanup(lambda:self.s.service.close())
        self.path = "工作资料/回访记录.md"
        self.quote = "松桥面馆新加了榛子。"

    def open_job(self, sid, text):
        self.s.append(context(sid),sid+"/1",text,"收到。")
        return self.s.job("extract",source_session_id=sid)

    def docs(self,job,**query):
        return self.s.rpc("job.files",self.s.worker,{"job_id":job["job_id"],**query})["documents"]

    def test_read_governed_files_by_content_and_hide_superseded_profile(self):
        self.s.rpc("job.prepare",self.s.worker,{"purpose":"profile"})
        manuscript = self.s.role_dir/"人设/初始设定/初始人设.md"
        for text in ("我叫向晚。收集老画片。","我叫青山。记录鸢尾花期。"):
            manuscript.write_text(text,encoding="utf8")
            job = self.s.job("profile")
            self.s.complete(job,{"fields":{"text":text,"directions":[]},"evidence_refs":job["source_refs"]})
            self.s.maintain()
        job = self.open_job("scope","再查查。")
        matches = self.docs(job,action="search",query="鸢尾花期")
        self.assertTrue({"初始手稿","已发布角色设定","人设历史版本"} <= {r["kind"] for r in matches})
        self.assertFalse(self.docs(job,action="search",query="老画片"))
        self.assertTrue(self.docs(job,action="search",query="half_lives"))
        self.assertTrue(self.docs(job,action="search",query="负责保管材料"))
        long_text = "白纸。" * 900 + "远处的铃兰。"
        manuscript.write_text(long_text,encoding="utf8")
        hit = self.docs(job,action="search",query="铃兰")[0]
        passage = self.docs(job,action="read",path=hit["path"],offset=hit["match_offset"])[0]["text"]
        self.assertIn("远处的铃兰。",passage)

    def test_mood_search_and_read_use_same_user_time_and_withdrawals(self):
        store = self.s.service.store
        ctx = {**self.s.worker,"at":self.s.at.isoformat()}
        def mood(sid,user,blocked=(),hours=0):
            row = {"kind":"emotion","user_id":user,"items":[{"label":"担心","strength":3,"reason":"紫杉暗号",
                   "at":(self.s.at+timedelta(hours=hours)).isoformat(),"ref":"mood-fact"}]}
            changes = [{"collection":"subconscious","key":"mood","operation":"upsert","value":row},
                       {"collection":"profiles","key":"current","operation":"upsert","value":{"revoked_refs":list(blocked)}}]
            store.commit(ctx,{"op_id":sid,"expected_epoch":store.current_epoch(ctx),"changes":changes})
            job = self.open_job(sid,"查一下。")
            actual = self.docs(job,action="read",path="情绪/当前情绪.md")[0]
            hits = self.docs(job,action="search",query="紫杉暗号")
            self.assertEqual(bool(hits),"紫杉暗号" in actual["text"])
            return actual
        self.assertEqual(mood("mine","local-user")["sources"],[{"ref":"mood-fact"}])
        for sid,owner,withdrawn,hours in (("other","guest",(),0),("revoke","local-user",["mood-fact"],0),
                                        ("expired","local-user",(),-9),("future","local-user",(),1)):
            self.assertEqual(mood(sid,owner,withdrawn,hours)["sources"],[])

    def test_habit_file_and_worker_proposals_do_not_disclose_another_users_feedback(self):
        result = self.s.learn()
        job = self.open_job("habit-reader","请看记录。")
        path = "人设/动态印象/相处习惯.md"
        own = self.docs(job,action="read",path=path)[0]
        self.assertIn(HABIT,own["text"])
        self.assertEqual({s["ref"] for s in own["sources"]},set(result["source_refs"]))
        guest = dict(context("guest-habit"),user_id="guest")
        self.s.append(guest,"guest-habit/1","今天路过山茶。","收到。")
        self.s.worker = dict(self.s.worker,user_id="guest")
        other = self.s.job("extract",source_session_id="guest-habit")
        self.assertFalse(self.docs(other,action="read",path=path)[0]["sources"])
        self.assertNotIn(HABIT,self.docs(other,action="read",path="人设/当前版本/短人设.md")[0]["text"])
        self.s.rpc("job.prepare",self.s.worker,{"purpose":"profile","profile_kind":"habit","source_refs":result["source_refs"]},
                   error="invalid_input")

    def test_job_reads_scoped_documents_and_writes_versioned_revocable_note(self):
        job = self.open_job("first",self.quote)
        self.assertTrue(job["work_files"])
        change = {"path":self.path,"expected_revision":None,"action":"replace","entries":[{"ref":"first/1","text":self.quote}]}
        proposal = creation("first/1",self.quote,"event",self.quote,[("meal","venue_name","松桥面馆")])
        # The same transaction may reference a newly validated structural memory.
        out = {"proposals":[proposal],"document_changes":[change]}
        saved = self.s.complete(job,out)
        self.assertEqual(self.s.complete(job,out),saved)
        self.s.service.export("role-a")
        self.assertIn(self.quote,(self.s.role_dir/self.path).read_text(encoding="utf8"))
        job2 = self.open_job("second","现在再看一下。")
        def browse(**query):
            return self.s.rpc("job.files",self.s.worker,{"job_id":job2["job_id"],**query})["documents"]
        listing = browse(action="search",query="榛子")
        self.assertTrue(any(d["kind"]=="活跃记忆" for d in listing))
        note = next(d for d in listing if d["path"]==self.path)
        observed = browse(action="read",path=note["path"])[0]
        self.assertEqual(observed["text"],self.quote)
        self.assertEqual(observed["sources"][0]["ref"],"first/1")
        for who in (context("a"),context("a",origin="egg"),dict(self.s.worker,user_id="another")):
            self.s.rpc("job.files",who,{"job_id":job2["job_id"],"action":"read","path":self.path},error="denied")
        for path,err in (("工作资料/../别的角色.md","invalid_input"),("C:/outside.md","invalid_input"),
                         ("潜意识/彩蛋会话/secret.md","not_found"),("附件/片段.wav","not_found")):
            self.s.rpc("job.files",self.s.worker,{"job_id":job2["job_id"],"action":"read","path":path},error=err)
        self.s.complete(job2,{"proposals":[],"document_changes":[change]},error="conflict")
        secret = {**change,"expected_revision":note["revision"],"entries":[{"ref":"first/1","text":"凭空生成的内容"}]}
        store = self.s.service.store
        original = store.records(self.s.worker,"worknotes")
        disk = self.s.role_dir/self.path
        before = disk.read_bytes()
        result = self.s.complete(job2,{"proposals":[],"document_changes":[secret]})
        self.assertEqual((result["state"],result["rejected_notes"]),("complete",1))
        self.s.service.export(self.s.worker["role_id"])
        self.assertEqual(original,store.records(self.s.worker,"worknotes"))
        self.assertEqual(before,disk.read_bytes())
        self.assertNotIn("凭空生成的内容",str(original)+disk.read_text(encoding="utf8"))
        job2 = self.open_job("continue","把桌面收拾好了。")
        for target in ("人设/当前版本/短人设.md","最高意志/记忆模型人设.md"):
            self.s.complete(job2,{"proposals":[],"document_changes":[{**change,"path":target}]},error="denied")
        self.s.complete(job2,{"proposals":[],"document_changes":[{**change,"expected_revision":note["revision"]}]})
        store = self.s.service.store
        k,m = next(iter(store.records(self.s.worker,"memories").items()))
        with_time = {**self.s.worker,"at":self.s.at.isoformat()}
        store.commit(with_time,{"op_id":"revoke-note-source","expected_epoch":store.role_snapshot(with_time)["epoch"],"changes":[
                     {"collection":"memories","key":k,"operation":"upsert","value":{**m,"status":"revoked"}}]})
        self.s.service.export("role-a")
        self.assertFalse((self.s.role_dir/self.path).exists())
        j3 = self.open_job("third","再查一次。")
        contents = self.s.rpc("job.files",self.s.worker,{"job_id":j3["job_id"],"action":"read","path":self.path})["documents"]
        self.assertEqual(contents[0]["text"],"")
