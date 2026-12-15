"""C2 contracts exercised through the production worker, foreground and SQLite transaction."""
import json
import math
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from persona_memory.app.common import change, stable_id
from persona_memory.app.demo import Story, context, creation
from persona_memory.app.hot_memory import read_snapshot, refresh_snapshot
from persona_memory.consolidation import graylist as gray
from persona_memory.retrieval.selection import _effective
from persona_memory.store.network import CONFLICTS

REPORT = {}


class C2Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s = Story(Path(folder.name))
        self.addCleanup(self.s.service.close)
        self.s.at = datetime.fromisoformat("2026-12-08T09:00:00+08:00")
        self.s.service.retrieval_arm = "lexical"
        self.store = self.s.service.store
        self.n = 0

    def ctx(self):
        return self.s.service.context(self.s.worker, "regression.list")

    def speak(self, words, answer="收到。", *, session="origin", hot=(), flags=None):
        self.n += 1
        self.s.at += timedelta(minutes=1)
        ref = "event-" + str(self.n)
        c = context(session,self.n)
        p = dict(user_event_ref=ref,user_text=words,recent_public=[],with_inner_state=True,defer_emotion=True)
        prepared = self.s.rpc("turn.prepare",c,p)
        self.s.rpc("turn.append",c,dict(op_id="save-"+ref,user_event_ref=ref,user_text=words,
                   assistant_event_ref="reply-"+ref,assistant_message_id="msg-"+ref,assistant_text=answer,
                   completed_at=self.s.at.isoformat(),public=True,injected_hot_ids=list(hot),**(flags or {})))
        return ref, prepared

    def create(self, words, kind="fact", attrs=(), session="origin", **fields):
        ref,_ = self.speak(words,session=session)
        proposal = creation(ref,words,kind,words,attrs,**fields)
        self.s.extract(session,[proposal])
        return next(m for m in self.store.records(self.ctx(),"memories").values()
                    if m.get("body")==words and m["memory_id"].startswith("m-"))

    def save(self, card):
        c = self.ctx()
        epoch = self.store.current_epoch(c)
        self.store.commit(c,dict(op_id="seed-"+str(epoch),expected_epoch=epoch,
                          changes=[change("memories",card["memory_id"],card)]))

    def fetch(self, mid):
        return self.store._current(self.store._db,self.ctx()["role_id"],"memories",mid)

    def basis(self, ref, action, **kw):
        return self.s.rpc("reply.basis",self.s.worker,dict(session="query",message="msg-"+ref,action=action,**kw))

    def reg(self, method, **args):
        return self.s.rpc("regression."+method,self.s.worker,args)

    def hot(self):
        return [m["memory_id"] for m in read_snapshot(self.s.service,self.ctx())["top_memories"]]

    def metric(self, key):
        row = self.store._db.execute("SELECT count FROM runtime_telemetry WHERE role=? AND metric_key=?",
                                     (self.ctx()["role_id"],key)).fetchone()
        return row[0] if row else 0

    def test_g1_downgrade_hot_and_trace(self):
        green = self.create("我把织针收在纸筒里", topics=["未归类"], entities=["织针"])
        words = "我不喜欢金属织针"
        yellow = self.create(words, "fact", [("user","preference","金属织针")],
                             topics=["未归类"], entities=["织针"])
        self.assertEqual(gray.state(yellow),"yellow")
        self.assertEqual(yellow["graylist"]["reason"],"validator_downgrade:attributes")
        self.assertNotIn(yellow["memory_id"],self.hot())
        self.assertIn(green["memory_id"],self.hot())
        c = context("lookup",1)
        self.s.prepare(c,"ask","我以前提过织针的什么事？")
        self.s.rpc("memory.query",c,{"user_event_ref":"ask","query":{"intent":"exact","topics":["未归类"]}})
        logs = self.s.service.last_trace["candidates"]
        mids = [l["memory_id"] for l in logs]
        trace = next(l for l in logs if l["memory_id"] == yellow["memory_id"])
        self.assertEqual(trace["graylist_state"],"yellow")
        self.assertEqual(trace["graylist_reason"],yellow["graylist"]["reason"])
        self.assertLess(mids.index(green["memory_id"]), mids.index(yellow["memory_id"]))
        self.assertFalse(trace["selected"])
        slices = {m["memory_id"] for m in self.store.records(c,"memories").values()
                  if m.get("user_record") and m["evidence_refs"] == yellow["evidence_refs"]}
        self.assertTrue(slices)
        self.assertFalse(slices & self.store.hidden_targets(c))
        REPORT["G-1"] = dict(state=gray.state(yellow), reason=trace["graylist_reason"], green_before_yellow=True,
                             hot_excludes_yellow=True, literal_slices=len(slices))

    def test_g2_conflicts_and_high_risk_green(self):
        first = self.create("我偏好使用青色封皮", "preference",[("user","cover_preference","青色")])
        second = self.create("我偏好使用白色封皮", "preference",[("user","cover_preference","白色")])
        self.assertEqual(gray.state(second),"yellow")
        self.assertEqual(second["graylist"]["conflict_targets"],[first["memory_id"]])
        sql = """SELECT a.memory_id,b.memory_id,l.edge_code FROM memory_links l JOIN memory_nodes a ON a.node_id=l.src_id
                 JOIN memory_nodes b ON b.node_id=l.dst_id WHERE (l.edge_code & 15)=?"""
        self.assertEqual([tuple(v)[:2] for v in self.store._db.execute(sql,(CONFLICTS,))],
                         [(second["memory_id"], first["memory_id"])])
        self.assertEqual(self.metric("graylist_conflict_detected"),1)
        self.assertEqual(gray.state(self.fetch(first["memory_id"])),"green")
        coexist = self.create("我收藏一枚木章","fact",[("user","collection","木章")])
        other = self.create("我收藏一枚石章","fact",[("user","collection","石章")])
        self.assertTrue(all(gray.state(v)=="green" for v in (coexist,other)))
        high = self.create("我对芒果严重过敏，连果汁也不能碰","fact",importance=1)
        self.assertEqual((gray.consequence(high),gray.state(high)),("high","green"))
        self.assertNotIn("graylist",high)
        standing = self.create("以后每次聊天都请叫我小舟","agreement",agreement_mode="standing",
                               applicable_topics=[],rule_action="叫我小舟")
        self.assertEqual((gray.state(standing),gray.consequence(standing)),("green","high"))
        REPORT["G-2"] = dict(conflict_edges=1, old_state="green", new_state="yellow", independent_values_green=2,
                             allergy_green=True, standing_green=True)

    def test_g3_independent_math_hysteresis_and_actual_merges(self):
        card = self.create("我把量尺放在木匣里",kind_status="provisional",kind_candidates=["fact","event"])
        mid = card["memory_id"]
        value = card["graylist"]
        initial = dict(value)
        for _ in range(5):
            value = gray.update(value,"merge",value["evidence_sources"],self.s.at)
        self.assertEqual(initial,value)
        trajectory = [value["log_odds"]]
        for i in range(3):
            session = "witness-"+str(i)
            words = "我把量尺放在木匣里"
            ref,_ = self.speak(words,session=session)
            row = creation(ref,words,"fact",words,[],kind_status="resolved")
            row.update(action="merge",target_id=mid,expected_revision=self.fetch(mid)["revision"])
            job = self.s.job("extract", source_session_id=session)
            payload = {"proposals":[row]}
            receipt = self.s.complete(job,payload)
            value = self.fetch(mid)["graylist"]
            if i == 0:
                for _ in range(5):
                    self.assertEqual(receipt,self.s.complete(job,payload))
                    self.assertEqual(value,self.fetch(mid)["graylist"])
            trajectory.append(value["log_odds"])
            self.assertAlmostEqual(value["log_odds"], math.log((2.2+i)/1),places=4)
        self.assertEqual(value["state"],"green")
        self.assertIn(mid,self.hot())
        value = gray.update(value,"negative",["other::negative"],self.s.at)
        self.assertGreaterEqual(value["log_odds"],.4055)
        self.assertLess(value["log_odds"],1.3863)
        self.assertEqual(value["state"],"green")
        for i in range(14):
            value = gray.update(value,"negative",[str(i)],self.s.at)
        self.assertEqual(value["state"],"red")
        self.assertEqual(self.metric("graylist_promoted_green"),1)
        REPORT["G-3"] = dict(repeats=5, independent_rpc_merges=3, log_odds=trajectory,
                             promoted_hot=True, hysteresis=True, independent_negative_final="red")

    def test_g3_high_confirm_and_finite_inputs(self):
        g = gray.initial({"importance":.8}, self.s.at, reason="provisional",conflicts=["m-older"])
        merged = gray.update(g,"merge",["a","b","c","d","e","f","g","h"],self.s.at)
        self.assertEqual(merged["state"],"yellow")
        confirmed = gray.update(g,"confirm",["fresh"],self.s.at)
        self.assertEqual((confirmed["state"],confirmed["conflict_targets"]),("green",[]))
        for invalid in [float("nan"),float("inf"),0,-1,1e-301,10**500]:
            with self.assertRaises(ValueError):
                gray.update({**g,"alpha":invalid},"negative",["fresh"],self.s.at)

    def test_g3_witnessed_confirm_and_revoke(self):
        row = self.create("我把量尺放在木匣里",importance=.8,entities=["量尺"],kind_status="provisional",
                          kind_candidates=["fact","event"])
        mid = row["memory_id"]
        for action,words,state in (("confirm","我确认量尺还是放在木匣里","green"),("revoke","请撤回量尺这条记录","red")):
            ref,_ = self.speak(words)
            proposal = dict(action=action,target_id=mid,expected_revision=self.fetch(mid)["revision"],fields={},
                            evidence_refs=[ref],quotes=[{"ref":ref,"quote":words}],reason="用户明确指定该条记录")
            self.s.extract("origin",[proposal])
            self.assertEqual(gray.state(self.fetch(mid)),state)
        self.assertEqual(self.fetch(mid)["status"],"revoked")
        REPORT["G-3 actions"] = dict(high_confirm="green",worker_revoke="red")

    def test_g4_ttl_boundaries_and_maintenance(self):
        cases = [("我把毛毡铺在桌上","fact",.4,"low",7),("我习惯用方格纸","preference",.4,"medium",14),
                 ("我把门牌留在木箱里","fact",.8,"high",30)]
        results = []
        queued = []
        for words, kind, importance, tier, days in cases:
            row = self.create(words,kind,importance=importance,kind_status="provisional",kind_candidates=[kind,"event"])
            self.assertEqual(row["graylist"]["consequence_tier"],tier)
            end = datetime.fromisoformat(row["graylist"]["ttl_expires_at"])
            self.assertTrue(_effective(row,end-timedelta(microseconds=1)))
            self.assertFalse(_effective(row,end))
            queued.append((row,days,end))
        for row,days,end in queued:
            self.s.at = end + timedelta(days=1)
            self.assertFalse(_effective(row,self.s.at))
            self.s.rpc("maintenance.run",self.s.worker,{"reason":"manual"})
            self.assertEqual(gray.state(self.fetch(row["memory_id"])),"expired")
            self.s.rpc("maintenance.run",self.s.worker,{"reason":"manual"})
            results.append(dict(tier=row["graylist"]["consequence_tier"], advanced_days=days+1))
        self.assertEqual(self.metric("graylist_ttl_expired"),3)
        REPORT["G-4"] = dict(cases=results, expired_events=3)

    def answered(self, flags=None):
        card = self.create("我把织针放在灰色布套里")
        mid = card["memory_id"]
        ref,_ = self.speak("我把织针放在哪里了？","你把织针放在灰色布套里。",session="query",hot=[mid],flags=flags)
        self.assertIn(mid,[i["target"] for i in self.basis(ref,"read")["items"]])
        return ref,card

    def test_r1_feedback_case_and_replay_with_positive_control(self):
        ref,card = self.answered()
        mid = card["memory_id"]
        ctx = {**self.ctx(),"origin":"main"}
        slices = {m["memory_id"] for m in self.store.records(ctx,"memories").values()
                  if m.get("user_record") and m["evidence_refs"] == card["evidence_refs"]}
        self.assertTrue(slices)
        for _ in range(2):
            self.basis(ref,"wrong")
        self.assertTrue(slices <= self.store.hidden_targets(ctx))
        g = self.fetch(mid)["graylist"]
        self.assertEqual((g["state"],g["beta"]),("red",max(1+3,g["alpha"]*4)))
        self.assertTrue(self.store._current(self.store._db,"role-a","feedback",stable_id("feedback","local-user",mid))["wrong"])
        cases = self.reg("list")
        self.assertEqual(cases["total"],1)
        frozen = cases["cases"][0]
        self.assertEqual(frozen["attribution"],"memory_fault")
        self.assertIn(mid,frozen["expected"]["forbidden_card_ids"])
        snap = next(v["card"] for v in frozen["memory_basis_snapshot"] if v["basis"]["target"]==mid)
        self.assertEqual((snap["body"],snap["revision"]),(card["body"],card["revision"]))
        self.assertNotIn(mid,self.hot())
        writes = self.store._db.total_changes
        with patch.object(self.store,"begin_event",side_effect=AssertionError("a replay registered a live turn")):
            result = self.reg("replay")
        self.assertEqual((result["passed"],result["failed"],result["skipped_redacted"]),(1,0,0))
        self.assertEqual(writes,self.store._db.total_changes)
        self.basis(ref,"unwrong")
        self.assertNotIn("graylist",self.fetch(mid))
        self.assertFalse(slices & self.store.hidden_targets(ctx))
        self.assertEqual(self.reg("list",status="all")["cases"][0]["status"],"retracted")
        self.assertEqual(self.reg("replay")["total"],0)
        # With the feedback genuinely removed, deliberately reactivate only the fixture oracle.
        self.store._db.execute("UPDATE private_regression_cases SET status='active'")
        failed = self.reg("replay")
        self.assertEqual(failed["failed"],1)
        self.assertIn(mid,failed["failures"][0]["delivered_forbidden_ids"])
        REPORT["R-1"] = dict(real_reply=True, active=cases["total"], replay=result, replay_db_writes=0,
                             retracted=True, positive_control_failures=failed["failed"])

    def test_r1_concurrent_revision_and_transaction_rollback(self):
        ref,card = self.answered()
        mid = card["memory_id"]
        with self.assertLogs(level="ERROR"), patch("persona_memory.app.regression_capture.persist",side_effect=sqlite3.IntegrityError("fixture")):
            with self.assertRaises(RuntimeError):
                self.basis(ref,"wrong",target=mid)
        self.assertEqual(self.metric("graylist_demoted_red"),0)
        self.assertNotIn("graylist",self.fetch(mid))
        self.assertEqual(self.reg("list")["total"],0)
        self.basis(ref,"wrong",target=mid)
        self.basis(ref,"wrong",target=mid)
        later = self.fetch(mid)
        self.save({**later,"pinned":True})
        self.basis(ref,"unwrong",target=mid)
        self.assertEqual(gray.state(self.fetch(mid)),"red")
        self.assertTrue(self.fetch(mid)["pinned"])
        self.assertEqual(self.reg("replay")["total"],0)

    def test_r1_tool_delivery_and_exact_yellow_undo(self):
        card = self.create("我习惯把素描本收进灰布包", "preference", [("素描本","收纳位置","灰布包")], entities=["素描本"],
                           kind_status="provisional",kind_candidates=["preference","fact"])
        mid, original = card["memory_id"], card["graylist"]
        c = context("query",77)
        ref, words = "tool-event", "素描本的收纳位置是什么？"
        self.assertEqual(self.s.prepare(c,ref,words)["public_items"],[])
        selection = self.s.rpc("memory.query",c,{"user_event_ref":ref,"query":{
            "intent":"exact","entities":["素描本"],"asked_key":"收纳位置"}})
        self.assertTrue(selection["public_items"])
        self.s.rpc("turn.append",c,dict(op_id="finish-tool",user_event_ref=ref,user_text=words,
                   assistant_event_ref="tool-reply",assistant_message_id="msg-"+ref,
                   assistant_text="你习惯把素描本收进灰布包。",completed_at=self.s.at.isoformat()))
        self.assertNotIn(mid,self.hot())
        self.basis(ref,"wrong",target=mid)
        case, = self.reg("list")["cases"]
        self.assertTrue(case["context"]["tool_queries"])
        self.assertEqual(case["target_id"],mid)
        self.assertEqual(self.reg("replay")["passed"],1)
        self.basis(ref,"unwrong",target=mid)
        self.assertEqual(self.fetch(mid)["graylist"],original)
        self.store._db.execute("UPDATE private_regression_cases SET status='active'")
        failure, = self.reg("replay")["failures"]
        self.assertIn(mid,failure["delivered_forbidden_ids"])
        REPORT["R-1 tool"] = dict(delivery="memory.query", previous_yellow_restored_exactly=True,
                                  absent_from_hot=True, tool_only_positive_control_failed=True)

    def test_r2_source_card_credentials_are_redacted(self):
        ref,card = self.answered()
        turn = self.store.turn_by_assistant_message(self.ctx(),"query","msg-"+ref)
        old_rev = turn["basis_revisions"][card["memory_id"]]
        # Inject only into the historical version, preserving a clean question and answer.
        db = self.store._db
        db.execute("UPDATE versions SET value=json_set(value,'$.body',?) WHERE collection='memories' "
                   "AND role=? AND key=? AND revision=?", ("ghp_"+"x"*30, "role-a",card["memory_id"],old_rev))
        self.basis(ref,"wrong",target=card["memory_id"])
        raw, = db.execute("SELECT payload_json FROM private_regression_cases").fetchone()
        self.assertEqual(json.loads(raw),{"redacted":True})
        self.assertEqual(self.reg("replay")["skipped_redacted"],1)

    def test_r2_private_flags_and_secret_after_excerpt(self):
        for name in ("sensitive","private","local_only","long"):
            words = "我是不是说过这件事？"
            token = "sk-" + "a"*25
            ans = ("答"*401 + token) if name=="long" else "私有答复片段"
            ref,_ = self.speak(words,ans,session="query",flags={name:True} if name!="long" else {})
            self.basis(ref,"wrong")
        rows = self.store._db.execute("SELECT payload_json FROM private_regression_cases").fetchall()
        self.assertEqual([json.loads(r[0]) for r in rows],[{"redacted":True}]*4)
        self.assertEqual(self.reg("replay")["skipped_redacted"],4)

    def test_r2_role_delete_fence_and_scope(self):
        ref,_ = self.answered()
        self.basis(ref,"wrong")
        self.s.rpc("regression.list",context("main"),{},error="denied")
        self.assertEqual(self.s.rpc("regression.list",{**self.s.worker,"user_id":"other"},{})["total"],0)
        listing=self.s.rpc("role.manage",self.s.worker,{"action":"list"})
        role=self.ctx()["role_id"]
        warning=self.s.rpc("role.manage",self.s.worker,dict(action="warn",id=role,revision=listing["revision"]))
        self.s.rpc("role.manage",self.s.worker,dict(action="delete",id=role,name=warning["name"],token=warning["token"]))
        db=self.store._db
        self.assertEqual(db.execute("SELECT count(*) FROM private_regression_cases WHERE role=?",(role,)).fetchone()[0],0)
        with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
            db.execute("INSERT INTO private_regression_cases VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (role,"z","u","s","t","m","active","unknown","x","x","{}"))
        REPORT["R-2"] = dict(redaction_cases=4, deleted_remaining=0, retired_insert_blocked=True, worker_user_scope=True)

    def test_r2_upgrade_with_existing_role_catalog(self):
        from persona_memory.store.api import open_store
        self.s.rpc("role.manage",self.s.worker,{"action":"list"})
        path = self.s.root/"migration-copy.sqlite"
        from contextlib import closing
        with closing(sqlite3.connect(path)) as old:
            self.store._db.backup(old)
            old.execute("DROP TABLE private_regression_cases")
            old.execute("PRAGMA user_version=10")
            old.execute("UPDATE pm_characters SET state='deleted' WHERE id='role-a'")
            old.commit()
        for _ in range(2):
            with open_store(path) as migrated:
                db = migrated._db
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],13)
                with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                    db.execute("INSERT INTO private_regression_cases VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               ("role-a","z","u","s","t","m","active","unknown","x","x","{}"))
        REPORT["R-2 migration"] = dict(source_version=10,target_version=13,reopen_count=2,fence=True)

    def test_t1_general_tag_retrieves_specific_card(self):
        words = "我平时喜欢用陶埙"
        row = self.create(words,"preference",tags=["乐器"])
        self.assertNotIn("乐器",row["body"])
        c = context("later",1)
        self.s.prepare(c,"ask","我喜欢什么乐器？")
        result = self.s.rpc("memory.query",c,{"user_event_ref":"ask","query":{"intent":"open"}})
        state = self.s.service.events[(c["role_id"],c["session_id"],c["turn_id"])]
        self.assertIn(row["memory_id"],[r["memory_id"] for r in state["seen"]])
        self.assertIn("陶埙", json.dumps([state["prepared"]["public_items"],result["public_items"]],ensure_ascii=False))
        REPORT["T-1"] = dict(upper_tag="乐器", body_contains_upper=False, delivered=True)
