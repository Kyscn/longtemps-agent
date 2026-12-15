"""M3a acceptance on synthetic role-local databases only."""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path

from persona_memory.ledger import ClaimInput, Cue, Evidence, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.disclosure import ReadFrame


def evidence(key, data):
    folder = os.environ.get("LONGTEMPS_M3A_EVIDENCE")
    if folder:
        (Path(folder) / ("evidence_" + key + ".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")


def fact(text, value, **fields):
    defaults = dict(quote=text, value_key=value, value_text=value, entity_key=value,
                    predicate_class="travel_trip", value_type="place", modality="occurred",
                    claim_kind="user_assertion", polarity="affirm", epistemic="asserted", stance="literal")
    return ClaimInput(**{**defaults, **fields})


class Boundaries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "fixture.sqlite3"
        self.ledger = LedgerStore(self.path)
        self.addCleanup(self.ledger.close)
        self.tick = 100

    def put(self, role, turn, *claims, speaker="user"):
        self.tick += 1
        span = RawSpanInput(turn, "session", "。".join(e.quote for e in claims), self.tick, "op-" + turn, speaker)
        return self.ledger.ingest_span(role, span, claims,audience_context="private",local_judgment="ok")

    def surfaces(self, role, recorded=9000):
        ledger = self.ledger
        with ledger._transaction() as db:
            frame = ReadFrame(db, role, 9000, recorded,audience_context="private",local_judgment="ok").current()
        return (frame, ledger.query_state_timeline(role, "trip.visit", valid_at=9000, recorded_at=recorded,audience_context="private",local_judgment="ok"),
                ledger.query_distinct_count(role, "trip.visit", 9000, recorded,audience_context="private",local_judgment="ok"),
                ledger.project_star_graph(role, 9000, recorded,audience_context="private",local_judgment="ok"), ledger.read_snapshot(role, 9000, recorded,audience_context="private",local_judgment="ok"),
                StageManager(ledger).prepare(role, "我去过哪里？", 9000, recorded, session_id="session", slot_key="trip.visit",audience_context="private",local_judgment="ok"))

    def test_C09_unidirectional_web_and_tool(self):
        l = self.ledger
        for action in ("DISABLE", "TOMBSTONE_DELETE"):
            for i in range(10):
                raw = RawSpanInput("web"+str(i), "s", f"我到大阪游览了网页景点{i}号", 1, "w"+str(i), "external", "external_web")
                l.ingest_external_span(action, raw,audience_context="private",local_judgment="ok")
                l.ingest_external_span(action, raw,audience_context="private",local_judgment="ok")
            with self.assertRaises(ValueError):
                l.ingest_external_span(action, replace(raw, speaker="user"),audience_context="private",local_judgment="ok")
            with self.assertRaises(ValueError):
                l.ingest_external_span(action, replace(raw, source_domain="personal"),audience_context="private",local_judgment="ok")
            with self.assertRaises(ValueError):
                l.ingest_span(action, raw, [fact(raw.full_text, "大阪")],audience_context="private",local_judgment="ok")
            self.put(action, "user", fact("我去过海洋馆", "海洋馆", external_ref_span_id="web3", count_unit="visit"))
            frame, _, count, graph, snap, cue = self.surfaces(action)
            self.assertEqual([e.turn_id for e in frame], ["user"])
            self.assertEqual(count.max_count, 1)
            self.assertEqual(len(snap.facts), 1)
            self.assertNotIn("网页景点", repr((frame, count, graph, snap, cue)))
            self.assertEqual(l.read_external_ref(action, "user.0", 9000, 9000,audience_context="private",local_judgment="ok").text, "我到大阪游览了网页景点3号")
            l.record_decision(action, action, "web3", 2000, op_id="stop")
            self.assertIsNone(l.read_external_ref(action, "user.0", 9000, 9000,audience_context="private",local_judgment="ok"))
            self.assertEqual(self.surfaces(action)[0][0].turn_id, "user")
        evidence("C09", dict(web=10, personal_leaks=0, personal_experiences=1, reference_closed_by=["DISABLE","TOMBSTONE_DELETE"]))

    def test_C25_subjects_partner_and_reports(self):
        l = self.ledger
        members = [("person:朋友:豆豆","朋友豆豆"), ("pet:猫:豆豆","宠物猫豆豆"),
                   ("person:同事:小李","同事小李"), ("kin:表哥:小李","表哥小李")]
        for i,(owner,name) in enumerate(members):
            self.put("r",str(i),fact(name+"去过松林","松林",subject=owner,slot_owner=owner,count_unit=str(i)))
        for i,(owner,_) in enumerate(members):
            self.assertEqual([e.turn_id for e in l.read_snapshot("r",9000,9000,subject=owner,audience_context="private",local_judgment="ok").facts],[str(i)])
            self.assertEqual(l.query_distinct_count("r","trip.visit",9000,9000,subject=owner,audience_context="private",local_judgment="ok").max_count,1)
        for i,(owner,label) in enumerate(members):
            place=f"山园{i}号"
            self.put("r","house"+str(i),fact(label+"住在"+place,place,subject=owner,slot_owner=owner,
                                             predicate_class="residence",modality="state"))
        for i,(owner,_) in enumerate(members):
            history=l.query_state_timeline("r","residence.primary",valid_at=9000,recorded_at=9000,subject=owner,audience_context="private",local_judgment="ok")
            self.assertEqual([e.turn_id for e in history.current],["house"+str(i)])
        partner = dict(predicate_class="relationship",value_type="person",modality="state")
        self.put("r","first",fact("我的伴侣是甲","甲",**partner))
        self.put("r","history",fact("伴侣甲去过山谷","山谷",subject="person:甲",slot_owner="person:甲"))
        self.put("r","next",fact("我现在的伴侣是乙","乙",**partner))
        tl=l.query_state_timeline("r","rel.partner",valid_at=9000,recorded_at=9000,audience_context="private",local_judgment="ok")
        self.assertEqual([e.value_text for e in tl.current],["乙"])
        self.assertEqual([e.value_text for e in tl.history],["甲","乙"])
        self.assertEqual(l.read_snapshot("r",9000,9000,subject="person:甲",audience_context="private",local_judgment="ok").facts[0].turn_id,"history")
        for i,(q,city) in enumerate([("我妈说‘我明天去上海’","上海"),("小王说她要去东京","东京"),("朋友跟我说他搬去杭州了","杭州")]):
            self.put("r","report"+str(i),fact(q,city))
        nested="姐姐说：“我想去泉州”"
        self.ledger.ingest_span("r",RawSpanInput("nested","session",nested,180,"nested"),[fact("我想去泉州","泉州")],audience_context="private",local_judgment="ok")
        self.put("r","mine",fact("我刚才说我去过松桥","松桥"))
        self.assertEqual(l.store._db.execute("SELECT count(*) FROM v2_bitemporal_events WHERE epistemic='reported'").fetchone()[0],4)
        self.assertEqual({e.turn_id for e in self.surfaces("r")[0]},{"next","mine"})
        evidence("C25",dict(isolated_subjects=4,reported=4,partner_history=["甲","乙"],independent_person_history=1))

    def test_C29_modes_transitive_aliases_and_rollback_clock(self):
        l = self.ledger
        for mode in ("disable","silent","tombstone"):
            self.put(mode,"first",fact("我遇见南桥","南桥",alias_group_id="旧署名"))
            self.put(mode,"bridge",fact("我遇见木棉","木棉",alias_group_id="旧署名"))
            self.put(mode,"third",fact("我遇见木棉","木棉",alias_group_id="新署名"))
            self.put(mode,"last",fact("我遇见棠梨","棠梨",alias_group_id="新署名"))
            self.put(mode,"other",fact("我去了花市","花市",count_unit="once"))
            self.assertEqual(len(self.surfaces(mode)[0]),5)
            result=l.forget_entity(mode,"南桥",mode=mode,created_at=2000,op_id="forget",aliases=("南方笔名",))
            self.assertEqual((result["affected_turns"],result["affected_events"]),(4,4))
            self.assertEqual(result,l.forget_entity(mode,"南桥",mode=mode,created_at=2000,op_id="forget",aliases=("南方笔名",)))
            with self.assertRaises(ValueError):
                l.forget_entity(mode,"南桥",mode=mode,created_at=2001,op_id="forget",aliases=("南方笔名",))
            for clock in (1999,9000):
                outlets=self.surfaces(mode,clock)
                self.assertEqual([e.turn_id for e in outlets[0]],["other"])
                for word in ("南桥","棠梨","木棉","旧署名","新署名"):self.assertNotIn(word,repr(outlets))
            self.assertFalse(self.put(mode,"late",fact("南方笔名去了山谷","山谷")))
            self.assertEqual(l.drain_pending(mode),1)
        evidence("C29",dict(modes=3,turns_per_closure=4,read_outlets=6,historical_and_current_clock=True,alias_revivals=0))

    def test_C36_proposal_pending_and_restore(self):
        l=self.ledger
        ask=fact("你搬去竹苑了吗？","竹苑",claim_kind="assistant_utterance",predicate_class="residence",modality="state")
        parent=self.put("r","ask",ask,speaker="assistant")[0]
        self.put("r","uncertain",fact("我猜是那里","那里",epistemic="uncertain",entity_key="竹苑"))
        self.assertTrue(self.put("r","ok",replace(ask,quote="对，搬了。",claim_kind="accepted_proposal",evidence=(Evidence(parent,"proposal"),))))
        self.assertEqual(l.read_snapshot("r",9000,9000,audience_context="private",local_judgment="ok").facts[0].value_text,"竹苑")
        cold=self.root/"cold.sqlite3"
        with closing(sqlite3.connect(cold)) as db:l.store._db.backup(db)
        result=l.forget_entity("r","竹苑",created_at=500,op_id="erase")
        self.assertEqual(result["affected_turns"],3)
        log=l.governance_log("r")
        with LedgerStore(cold) as restored:
            restored.ingest_span("r",RawSpanInput("extra","s","我也到了竹苑",140,"extra"),[fact("我也到了竹苑","竹苑",alias_group_id="冷备别名")],audience_context="private",local_judgment="ok")
            restored.ingest_span("r",RawSpanInput("extra-ok","s","对，搬了。",145,"extra-ok"),
                [replace(ask,quote="对，搬了。",claim_kind="accepted_proposal",evidence=(Evidence(parent,"proposal"),))],audience_context="private",local_judgment="ok")
            restored.replay_governance_after_restore("r",log)
            restored.replay_governance_after_restore("r",log)
            restored.ingest_span("r",RawSpanInput("late","s","冷备别名出现",600,"late"),audience_context="private",local_judgment="ok")
            for ledger in (l,restored):
                self.assertEqual(ledger.drain_pending("r"),0)
                self.assertFalse(ledger.commit_pending("r","ok","ok.0",0))
                self.assertFalse(ledger.read_snapshot("r",9000,9000,audience_context="private",local_judgment="ok").facts)
                for table in ("v2_claim_evidence","v2_bitemporal_events","v2_pending_commits","v2_raw_spans"):
                    self.assertEqual(ledger.store._db.execute("SELECT count(*) FROM "+table).fetchone()[0],0)
        evidence("C36",dict(original_turns=3,restored_extra_turns=2,replays=2,orphan_edges=0,revivals=0))

    def test_C31_constrained_hub_counts_and_fallback(self):
        l=self.ledger
        for i in range(150):
            name=f"港区{i}站"
            wording="我的航程到" if i<=47 else "我的航程已订到"
            self.put("r","t"+str(i),fact(wording+name,name,count_unit=str(i),
                    predicate_class="travel_trip" if i<47 else "travel_booking",
                    cues=(Cue("episode","north" if i%2==0 else "south"),)))
        def query(**opts):
            return l.query_constrained_hub("r",{"predicate_class":"travel_trip"},9000,9000,**{"audience_context":"private","local_judgment":"ok",**opts})
        start=time.perf_counter()
        full=query(fallback_text="航程",read_cap=999)
        latency=(time.perf_counter()-start)*1000
        struct=[r["event"] for r in full["items"] if r["provenance"]=="structured"]
        self.assertEqual((len(struct),full["count_range"].max_count),(24,24))
        self.assertEqual(len(full["items"]),127)
        capped=l.query_constrained_hub("r",{"episode":"north","predicate_class":"travel_trip"},9000,9000,fallback_text="航程",audience_context="private",local_judgment="ok")
        self.assertEqual(len(capped["items"]),128)
        strict=l.query_constrained_hub("r",{"episode":"north","predicate_class":"travel_trip"},9000,9000,audience_context="private",local_judgment="ok")
        self.assertEqual(len(strict["items"]),24)
        self.assertTrue(all(int(row["event"].turn_id[1:])%2==0 for row in strict["items"]))
        self.assertTrue(any(row["event"].turn_id=="t47" and row["provenance"]=="unstructured_fallback" for row in full["items"]))
        self.assertEqual(full,query(fallback_text="航程",read_cap=999))
        for forbidden in ("session_id","turn_id","subject","unclassified"):
            with self.assertRaises(ValueError):l.query_constrained_hub("r",{forbidden:"north"},9000,9000,audience_context="private",local_judgment="ok")
        evidence("C31",dict(records=150,structured=len(struct),total_cap=len(capped["items"]),count=full["count_range"].max_count,
                            deliberately_misclassified=1,fallback=len(full["items"])-len(struct),elapsed_ms=round(latency,3)))
