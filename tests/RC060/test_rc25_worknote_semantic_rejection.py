"""Optional notes are atomic per file; path, protocol and revision failures remain hard."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import persona_memory
from persona_memory.app.demo import Story, context, creation


class WorknoteRejection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Story(Path(tmp.name))
        self.addCleanup(self.s.service.close)
        self.words = "我把软木垫放在抽屉里。"
        self.path = "工作资料/回访记录.md"

    def prepare(self, sid):
        self.s.append(context(sid), sid, self.words, "知道了。")
        return self.s.job("extract", source_session_id=sid)

    def note(self, ref, *, path=None, **overrides):
        return {"path":path or self.path, "expected_revision":None, "action":"replace",
                "entries":[{"ref":ref,"text":self.words}], **overrides}

    def commit(self, job, notes):
        ref, = job["source_refs"]
        row = creation(ref, self.words, "fact", self.words, [])
        return self.s.complete(job, {"proposals":[row], "document_changes":notes})

    def records(self, kind):
        return self.s.service.store.records(self.s.worker, kind)

    def check_refusal(self, job, result, index, path, reason):
        self.assertEqual((result["state"], result["rejected_notes"]), ("complete",1))
        batches = self.records("batches")
        self.assertEqual(batches[job["job_id"]]["status"], "complete")
        self.assertEqual(batches["audit-"+job["job_id"]]["rejected_notes"],
                         [{"index":index,"path":path,"reason":reason}])

    def export(self):
        self.s.service.export(self.s.worker["role_id"])

    def test_bad_entry_spares_green_memory(self):
        job = self.prepare("visit")
        result = self.commit(job, [self.note("真实来源引用")])
        self.check_refusal(job,result,0,self.path,"ungrounded_entry")
        card, = self.records("memories").values()
        self.assertEqual((card["body"],card["status"],card.get("graylist",{}).get("state","green")),
                         (self.words,"current","green"))
        self.assertFalse(self.records("worknotes"))
        self.export()
        self.assertFalse((self.s.role_dir/self.path).exists())

    def test_ungrounded_filename(self):
        job = self.prepare("visit")
        path = "工作资料/星光剧场.md"
        result = self.commit(job, [self.note("visit",path=path)])
        self.check_refusal(job,result,0,path,"ungrounded_path")
        self.assertEqual(len(self.records("memories")),1)
        self.assertFalse(self.records("worknotes"))
        self.export()
        self.assertFalse((self.s.role_dir/path).exists())

    def test_bad_sibling_does_not_suppress_later_valid_note(self):
        job = self.prepare("visit")
        bad = "工作资料/备忘.md"
        result = self.commit(job,[self.note("absent",path=bad),self.note("visit")])
        self.check_refusal(job,result,0,bad,"ungrounded_entry")
        self.export()
        self.assertFalse((self.s.role_dir/bad).exists())
        self.assertTrue((self.s.role_dir/self.path).is_file())
        next_job = self.prepare("later")
        doc, = self.s.rpc("job.files", self.s.worker, {"job_id":next_job["job_id"],"action":"read","path":self.path})["documents"]
        self.assertEqual((doc["text"],doc["sources"][0]["ref"]),(self.words,"visit"))

    def test_bad_second_entry_preserves_existing_note_and_revision(self):
        job = self.prepare("first")
        self.commit(job,[self.note("first")])
        self.export()
        file = self.s.role_dir/self.path
        before = file.read_bytes()
        notes = self.records("worknotes")
        old, = notes.values()
        next_job = self.prepare("later")
        entries = [{"ref":"first","text":self.words},{"ref":"first","text":"另造的句子。"}]
        out = self.s.complete(next_job,{"proposals":[],"document_changes":[self.note("first",expected_revision=old["revision"],entries=entries)]})
        self.check_refusal(next_job,out,0,self.path,"ungrounded_entry")
        self.export()
        self.assertEqual(self.records("worknotes"),notes)
        self.assertEqual(file.read_bytes(),before)

    def test_invalid_entries_reject_whole_request(self):
        good = {"ref":"r","text":self.words}
        cases = [("replace",[]),("retire",[]),("retire",[good]),("replace",[good]*13),
                 ("replace",[{"ref":"r"}]),("replace",[{"ref":"r","text":"乙"*181}])]
        for i,(action,entries) in enumerate(cases):
            with self.subTest(i=i):
                job = self.prepare(f"case{i}")
                note = self.note("r",action=action,entries=entries)
                result = self.s.complete(job,{"proposals":[],"document_changes":[note]})
                self.check_refusal(job,result,0,self.path,"invalid_note_entries")
        self.assertFalse(self.records("worknotes"))

    def test_authority_and_concurrency_are_hard_errors(self):
        job = self.prepare("first")
        self.commit(job,[self.note("first")])
        self.export()
        job = self.prepare("second")
        badfile = "工作资料/备忘.md"
        location = self.s.role_dir/badfile
        location.write_text("独立文件",encoding="utf8")
        for path,error in [("人设/说明.md","denied"),("最高意志/说明.md","denied"),
                           ("工作资料/../别的角色.md","invalid_input"),("C:/outside.md","invalid_input"),
                           ("工作资料/user-"+"1"*24+"/记录.md","denied"),("工作资料/记录.exe","denied"),
                           (self.path,"conflict"),(badfile,"conflict")]:
            with self.subTest(path=path):
                self.s.complete(job,{"proposals":[],"document_changes":[self.note("bad",path=path,entries=[])]},error=error)
                self.assertEqual(self.records("batches")[job["job_id"]]["status"],"prepared")
        self.assertEqual(location.read_text(encoding="utf8"),"独立文件")

    def test_envelope_errors_remain_atomic(self):
        job = self.prepare("visit")
        note = self.note("bad")
        for docs in ({},[note]*4,[note,note],[{"path":self.path}],[{**note,"action":"unknown"}]):
            self.s.complete(job,{"proposals":[],"document_changes":docs},error="invalid_input")
            self.assertFalse(self.records("worknotes"))
            self.assertNotIn("audit-"+job["job_id"],self.records("batches"))

    def test_native_worker_processes_next_batch(self):
        pkg = Path(persona_memory.__file__).resolve().parent.parent
        model = next(p for p in (pkg/"dist/host/models.js",pkg/"dsh/dist/host/models.js") if p.is_file())
        self.assertNotIn("真实来源引用",model.read_text(encoding="utf8"))
        for sid in ("first","next"):
            self.s.append(context(sid),sid,self.words,"知道了。")
        # Use the frozen host loop, with a synthetic sender and real Python RPCs.
        script = """
        import {createInterface} from 'node:readline';
        const {runWorker}=await import(process.argv[1]);
        const input=createInterface({input:process.stdin})[Symbol.asyncIterator]();
        const read=async()=>JSON.parse((await input.next()).value);
        const emit=value=>process.stdout.write(JSON.stringify(value)+'\\n');
        const {ctx}=await read();
        const receipts=[];
        const client={async call(method,context,payload){
          if(method==='job.prepare') {
            if(payload.purpose!=='extract' || receipts.length===2)return {job:null};
            payload={...payload,source_session_id:['first','next'][receipts.length]};
          }
          emit({method,context,payload});
          const result=await read();
          if(method==='job.complete')receipts.push(result);
          return result;
        }};
        const sender=async job=>{
          if(!job.messages[0].content.includes('默认省略'))throw Error('missing note rule');
          const [w]=JSON.parse(job.messages[1].content).writable;
          const proposal={action:'create',target_id:null,expected_revision:null,
            fields:{owner_role:'user',owner_name:null,kind:'fact',body:w.text,event_date:null,entities:[],topics:[],attributes:[],importance:0.4,trait_matches:{}},
            evidence_refs:[w.ref],quotes:[{ref:w.ref,quote:w.text}],reason:'用户陈述'};
          const notes=receipts.length?[]:[{path:'工作资料/备忘.md',expected_revision:null,action:'replace',entries:[{ref:'absent',text:'未获证实。'}]}];
          return JSON.stringify({proposals:[proposal],document_changes:notes});
        };
        await runWorker(client,ctx,sender,'auto',{});
        emit({receipts});process.stdin.destroy();
        """
        proc = subprocess.Popen(["node","--input-type=module","-e",script,model.as_uri()],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding="utf8")
        def send(obj):
            proc.stdin.write(json.dumps(obj,ensure_ascii=False)+"\n")
            proc.stdin.flush()
        receipts = []
        try:
            send({"ctx":self.s.worker})
            for line in proc.stdout:
                req = json.loads(line)
                if "receipts" in req:
                    receipts = req["receipts"]
                    break
                send(self.s.rpc(req["method"],req["context"],req["payload"]))
            self.assertEqual(proc.wait(timeout=10),0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdin.close()
            proc.stdout.close()
        self.assertEqual([r["state"] for r in receipts],["complete","complete"])
        self.assertEqual(receipts[0]["rejected_notes"],1)
        self.assertFalse(self.records("worknotes"))
