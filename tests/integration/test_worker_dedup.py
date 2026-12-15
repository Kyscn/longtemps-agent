from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from persona_memory.app import Service
from persona_memory.app.common import Problem
from persona_memory.app.dedup import lookup, lookup_registered
from persona_memory.consolidation.api import keys_for_lookup


OLD = "2026-11-10T10:00:00+08:00"
NOW = "2026-12-01T11:00:00+08:00"


def change(kind,key,value):
    return {"collection":kind,"key":key,"operation":"upsert","value":value}


def turn(ref, text, at, session):
    return dict(role_id="r",origin="main",completed=True,speaker="user",user_text=text,text=text,
                session_id=session,turn_id=session+"/r1",turn=1,user_event_ref=ref,ref=ref,
                user_id="u",at=at,completed_at=at,assistant_event_ref=ref+"-out",assistant_text="收到。")


class WorkerDedupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service = Service(Path(self.tmp.name)/"state.db",Path(self.tmp.name)/"ws",clock=lambda: NOW)
        self.addCleanup(self.service.close)
        self.ctx = {"role_id":"r","session_id":"worker-s2","turn_id":"worker-r2","origin":"worker",
                    "instance_id":self.service.instance,"user_id":"u","at":NOW}

    def start(self, utterance="我今天又在松桥面馆吃饭，汤还是太咸。", multiple=False):
        old = turn("old-ref","我上次在松桥面馆吃面，汤太咸。",OLD,"s1")
        new = turn("new-ref",utterance,NOW,"s2")
        historical = {"kind":"event","role_id":"r","storage":"archived","status":"current",
                      "source":{"session_id":"s1","user_event_ref":"old-ref"},
                      "body":"松桥面馆的汤太咸。存封专属词。","importance":0.4,
                      "entities":["松桥面馆"],"topics":["饮食"],"first_user_evidence_at":OLD}
        changes = [change("turns","t-old",old),change("turns","t-new",new),
                   change("memories","m-matched",historical),
                   change("memories","m-unrelated",{**historical,"entities":["书店"],"body":"书店有一套漫画。" }),
                   change("memories","m-other-source",{**historical,"source":{"ref":"another"}})]
        if multiple:
            changes.append(change("turns","t-other",turn("old-2","昨天也在松桥面馆买面。",OLD,"s3")))
        self.service.store.commit(self.ctx,{"op_id":"seed","expected_epoch":0,"changes":changes})
        self.batch = {"batch_id":"b1","role_id":"r","session_id":"s2","purpose":"extract","expected_epoch":1,
                      "overlap_turns":[],"writable_turns":[new]}
        self.specs = keys_for_lookup(self.batch)
        self.snap = self.service.snapshot(self.ctx)

    def test_targeted_lookup_registers_once_then_rechecks(self):
        self.start()
        snap, found = lookup(self.service,self.ctx,self.snap,self.batch,self.specs)
        self.assertEqual(["m-matched"],[r["memory"]["memory_id"] for r in found])
        self.assertEqual(2,snap["epoch"])
        self.assertEqual(1,len(snap["grants"]))
        self.assertEqual(found,lookup(self.service,self.ctx,snap,self.batch,self.specs)[1])
        ids = [r["worker_grant_id"] for r in found]
        self.assertEqual(found,lookup_registered(self.service,self.ctx,snap,ids))
        self.assertEqual(2,self.service.store.role_snapshot(self.ctx)["epoch"])
        self.assertEqual([],self.service.store.get_records(self.ctx,["m-matched"]))
        for stale in [{"origin":"main"},{"session_id":"other-worker"},{"instance_id":"old-runtime"},
                      {"at":"2026-12-01T11:11:00+08:00"}]:
            with self.assertRaises(Problem):
                lookup_registered(self.service,{**self.ctx,**stale},snap,ids)

    def test_no_object_in_actual_new_message_means_zero_archive_access(self):
        self.start("我今天吃饭，汤有点咸。")
        # A clue inherited from overlap, or supplied in a malformed spec, cannot grant permission.
        self.specs = [{"entities":["松桥面馆"],"topics":["饮食"],"user_evidence_ref":"new-ref"}]
        sql = []
        self.service.store._db.set_trace_callback(sql.append)
        snap, found = lookup(self.service,self.ctx,self.snap,self.batch,self.specs)
        self.assertEqual((1,{},[]),(snap["epoch"],snap["grants"],found))
        self.assertFalse(any("archive_" in statement for statement in sql))

    def test_two_older_events_with_same_name_do_not_grant(self):
        self.start(multiple=True)
        snap,found = lookup(self.service,self.ctx,self.snap,self.batch,self.specs)
        self.assertEqual({},snap["grants"])
        self.assertEqual([],found)

    def test_worker_rpc_prepare_complete_and_replay(self):
        self.start()
        def rpc(method,payload):
            reply = self.service.handle({"type":"request","contract":"1.0","request_id":"test-rpc",
                                         "context":self.ctx,"method":method,"payload":payload})
            self.assertTrue(reply["ok"],reply)
            return reply["result"]
        args = {"purpose":"extract","source_session_id":"s2"}
        denied=self.service.handle({"type":"request","contract":"1.0","request_id":"unauthorized",
                                    "context":self.ctx,"method":"job.prepare","payload":args})
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error"]["code"],"denied")
        self.ctx.update(audience_context="private",local_judgment="ok")
        job = rpc("job.prepare",args)["job"]
        previous = json.loads(job["messages"][-1]["content"])["candidates"]
        self.assertEqual(["m-matched"],[r["memory_id"] for r in previous])
        self.assertIn("存封专属词",previous[0]["body"])
        self.assertEqual(job,rpc("job.prepare",args)["job"])
        self.assertEqual(3,self.service.store.role_snapshot(self.ctx)["epoch"])
        data = {"op_id":"finish","job_id":job["job_id"],"output":{"proposals":[]}}
        result = rpc("job.complete",data)
        self.assertEqual("complete",result["state"])
        self.assertEqual(result,rpc("job.complete",data))
        self.assertEqual(4,self.service.store.role_snapshot(self.ctx)["epoch"])
        self.assertEqual([],self.service.store.scan_active(self.ctx)["rows"])


if __name__ == "__main__":
    unittest.main()
