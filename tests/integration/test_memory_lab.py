import tempfile
import unittest
from pathlib import Path

from persona_memory.app import Service


class MemoryLabTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.svc=Service(":memory:",Path(tmp.name))
        self.addCleanup(self.svc.close)
        self.ctx={"audience_context":"private","local_judgment":"ok","role_id":"role-a","session_id":"settings-panel","turn_id":"test","origin":"worker"}

    def call(self,p,**context):
        return self.svc.handle({"type":"request","contract":"1.0","request_id":"lab","method":"lab.preview",
                                "context":{**self.ctx,**context},"payload":p})

    def test_scope_clock_and_selection_share_the_real_ranker(self):
        before=self.svc.store.role_snapshot(self.ctx)
        first=self.call({})["result"]
        self.assertEqual([r["scope"] for r in first["rows"] if r["selected"]],["same_session","same_project","other_project"])
        changed=self.call({"session":"harbor-b","max_items":1})["result"]
        self.assertEqual([r["id"] for r in changed["rows"] if r["selected"]],["hours"])
        future=self.call({"at":"2027-04-01T12:00:00+08:00"})["result"]
        self.assertLess(future["rows"][0]["score"], first["rows"][0]["score"])
        past=self.call({"at":"2025-01-01T12:00:00+08:00"})["result"]
        self.assertFalse(any(row["selected"] for row in past["rows"]))
        other=self.call({"project":"hill","session":"harbor-b"})["result"]
        self.assertEqual(other["session"],"hill-a")
        self.assertEqual(self.call({"dataset":"current"})["result"]["rows"],[])
        self.assertEqual(before,self.svc.store.role_snapshot(self.ctx))

    def test_panel_endpoint_rejects_chat_calls_and_invalid_inputs(self):
        self.assertEqual(self.call({},origin="main")["error"]["code"],"denied")
        for payload in ({"dataset":"archived"},{"at":"tomorrow"},{"max_items":8},{"max_items":False}):
            self.assertEqual(self.call(payload)["error"]["code"],"invalid_input")

    def test_current_project_preview_matches_real_queries_at_two_dates_without_writes(self):
        role = self.ctx["role_id"]
        self.assertEqual(self.call({"dataset":"current"})["result"]["rows"],[])
        rows = []
        for key,proj,sid,status,storage,strength in [
            ("own","harbor","harbor-a","current","active",.2), ("sibling","harbor","harbor-b","current","active",.4),
            ("outside","hill","hill-a","current","active",1), ("buried","hill","hill-b","current","archived",1),
            ("withdrawn","hill","hill-c","revoked","active",1)]:
            ref = sid+"/1"
            m = {"role_id":role,"kind":"fact","status":status,"storage":storage,
                 "source":{"session_id":sid,"project_id":proj,"project_name":proj,"ref":ref},
                 "first_user_evidence_at":"2026-11-01T10:00:00+08:00","importance":strength,
                 "body":"松桥面馆-"+key,"topics":["饮食"],"entities":["松桥面馆"],"trait_matches":{},
                 "attributes":[{"subject":"meal","key":"venue_name","value":"松桥面馆","polarity":"affirmed","evidence":ref}]}
            rows.append({"collection":"memories","key":key,"operation":"upsert","value":m})
        self.svc.store.commit(self.ctx,{"op_id":"setup-current","expected_epoch":0,"changes":rows})
        query = "松桥面馆的店名是什么？"
        times = ["2026-12-01T12:00:00+08:00","2027-04-01T12:00:00+08:00"]
        observed_scores = []
        for i,at in enumerate(times):
            self.svc.clock = lambda: at
            for project,sid,expected in [
                ("harbor","harbor-a",["own","sibling","outside"]),
                ("hill","hill-a",["outside","sibling","own"])]:
                before = (self.svc.store.role_snapshot(self.ctx),self.svc.store.records(self.ctx,"memories"))
                changes = self.svc.store._db.total_changes
                preview = self.call({"dataset":"current","project":project,"session":sid,"query":query,
                                     "max_items":4,"at":at})["result"]
                self.assertEqual(changes,self.svc.store._db.total_changes)
                self.assertEqual(before,(self.svc.store.role_snapshot(self.ctx),self.svc.store.records(self.ctx,"memories")))
                chosen = [r["id"] for r in preview["rows"] if r["selected"]]
                self.assertEqual(chosen,expected)
                self.assertEqual({r["id"] for r in preview["rows"]},{"own","sibling","outside"})
                turn = {**self.ctx,"origin":"main","session_id":sid,"project_id":project,"turn_id":sid+f"/probe{i}"}
                ref = turn["turn_id"]
                def rpc(method,payload):
                    response = self.svc.handle({"contract":"1.0","type":"request","request_id":"compare",
                                                "method":method,"context":turn,"payload":payload})
                    self.assertTrue(response["ok"],response)
                    return response["result"]
                rpc("turn.prepare",{"user_event_ref":ref,"user_text":query,"recent_public":[]})
                real = rpc("memory.query",{"user_event_ref":ref,"query":{}})
                trace = sorted((r for r in self.svc.last_trace["candidates"] if r["selected"]),
                               key=lambda r:r["selection_order"])
                self.assertEqual(chosen,[r["memory_id"] for r in trace])
                self.assertEqual([r["source_project"] for r in real["public_items"]],
                                 [r["project"] for r in preview["rows"] if r["selected"]])
                if project == "harbor":
                    observed_scores.append(preview["rows"][0]["score"])
        self.assertLess(observed_scores[1],observed_scores[0])
