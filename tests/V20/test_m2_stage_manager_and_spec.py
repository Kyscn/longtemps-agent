"""Frozen M2 boundary contracts, exercised through the public SQLite-backed APIs."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace

from persona_memory.app.role_catalog import LEDGER_TABLES, RoleCatalog
from persona_memory.ledger import (ClaimInput, Cue, EventAtomInput, Evidence, LedgerStore, MoodEffectInput,
                                   RawSpanInput, ReadPurpose, StageManager, check_compliance)
from persona_memory.ledger.registry import DOMAINS, VALUE_TYPES, REGISTRY, derive_slot_key, verify_registry_immutability
from persona_memory.ledger.stage_manager import EMPTY
from persona_memory.store.downgrade import downgrade_database


def claim(quote,value,cls="residence",typ="place",**fields):
    defaults=dict(quote=quote,value_key=value,value_text=value,entity_key=value,predicate_class=cls,
                  value_type=typ,modality="state",claim_kind="user_assertion",polarity="affirm",
                  epistemic="asserted",stance="literal")
    return ClaimInput(**{**defaults,**fields})


class StageAndSpec(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"candidate.sqlite3"
        self.l=LedgerStore(self.path)
        self.addCleanup(self.l.close)
        self.role="reader"
        self.now=100
        self.stage=StageManager(self.l)

    def put(self,turn,*events,text=None,speaker="user",domain="personal",session="one",effects=(),role=None,at=None):
        self.now+=10
        src=RawSpanInput(turn,session,text if text is not None else "；".join(e.quote for e in events),
                         self.now if at is None else at,"write-"+turn,speaker,domain)
        return self.l.ingest_span(role or self.role,src,events,effects,audience_context="private",local_judgment="ok")

    def decide(self,action,turn,**opts):
        self.now+=10
        return self.l.record_decision(self.role,action,turn,self.now,op_id=f"{action}-{turn}-{self.now}",**opts)

    def tl(self,slot="residence.primary",v=1000,r=1000,**opts):
        return self.l.query_state_timeline(self.role,slot,valid_at=v,recorded_at=r,**{"audience_context":"private","local_judgment":"ok",**opts})

    def values(self,**opts):
        return {e.value_text for e in self.l.read_snapshot(self.role,1000,1000,**{"audience_context":"private","local_judgment":"ok",**opts}).facts}

    def cue(self,text="还记得吗？",slot="residence.primary",**opts):
        return self.stage.prepare(self.role,text,1000,1000,slot_key=slot,session_id=opts.pop("session_id","one"),**{"audience_context":"private","local_judgment":"ok",**opts})

    def proposal(self,turn,value):
        return self.put(turn,claim("你是搬到"+value+"了吗？",value,claim_kind="assistant_utterance"),speaker="assistant")[0]

    def accept(self,turn,value,parent,quote="对，搬了。"):
        return self.put(turn,claim(quote,value,claim_kind="accepted_proposal",evidence=(Evidence(parent,"proposal"),)))

    def test_C01_delete_restores_predecessor(self):
        self.put("old",claim("我住松园","松园"))
        self.put("new",claim("我搬到柳园","柳园"))
        self.assertEqual(self.values(),{"柳园"})
        self.decide("TOMBSTONE_DELETE","new")
        self.assertEqual(self.values(),{"松园"})
        self.assertNotIn("柳园",repr(self.tl()))

    def test_C04_distinct_workday_and_weekend(self):
        self.put("wk",claim("工作日我住山麓","山麓"))
        self.put("we",claim("周末我住水湾","水湾"))
        self.assertEqual(self.values(),{"山麓","水湾"})
        self.assertEqual(self.values(scope_key="weekend"),{"水湾"})
        self.assertEqual(self.values(scope_key="workday"),{"山麓"})
        both=self.cue(text="我以前说的两处住址？").text
        self.assertIn("工作日",both)
        self.assertIn("周末",both)
        weekend=self.cue(text="我周末住哪里？").text
        self.assertIn("水湾",weekend)
        self.assertNotIn("山麓",weekend)

    def test_C05a_truth_and_delivery_conflict_guards(self):
        self.put("older",claim("我住青港","青港"))
        self.put("later",claim("我住赤港","赤港"),effects=[MoodEffectInput("later.0",3,5000,120)])
        tl=self.tl()
        self.assertEqual((),tl.current)
        self.assertEqual({"青港","赤港"},{e.value_text for e in tl.conflict.members})
        self.assertEqual("赤港",tl.lean)
        snap=self.l.read_snapshot(self.role,1000,1000,audience_context="private",local_judgment="ok")
        self.assertFalse(snap.facts or snap.graph.nodes or snap.counts or snap.mood)
        self.assertFalse(self.l.query_two_hop_facts(self.role,["赤港"],1000,1000,audience_context="private",local_judgment="ok"))
        first,second=self.cue(),self.cue()
        self.assertIn("暂时",first.text)
        self.assertNotIn("暂时",second.text)
        self.assertEqual(set(first.proof_ids),{"older.0","later.0"})
        self.assertFalse(self.cue(byte_budget=8).proof_ids)
        self.put("blood1",claim("血型是甲型","甲型","identity_profile","other"))
        self.put("blood2",claim("血型是乙型","乙型","identity_profile","other"))
        self.assertIsNone(self.tl("id.blood_type").lean)
        self.assertNotIn("暂时",self.cue(slot="id.blood_type").text)

    def test_C06_same_turn_shared_approximate_cut(self):
        old=claim("以前每周一次","每周一次","routine_hobby","activity")
        new=claim("最近改成隔周一次","隔周一次","routine_hobby","activity")
        self.put("change",new,old,text=old.quote+"，"+new.quote)
        history=self.tl("routine.frequency").history
        self.assertEqual([e.value_text for e in history],["每周一次","隔周一次"])
        self.assertEqual(history[0].valid_to,history[1].valid_from)
        self.assertEqual({"approx"},{e.time_precision for e in history})
        self.assertLess(history[0].recorded_from,history[1].recorded_from)

    def test_C08_relative_and_pet_keep_their_own_subject(self):
        for t,sub in (("a","self"),("b","kin:parent"),("c","pet:dog")):
            actor={"self":"我","kin:parent":"我爸爸","pet:dog":"我家的狗"}[sub]
            self.put(t,claim(actor+"去过小园","小园","travel_trip","place",subject=sub,modality="occurred",count_unit=t))
        self.put("unsupported",claim("陌生人去了夜市","夜市","travel_trip","place",subject="person:stranger",modality="occurred"))
        self.assertFalse(self.values(subject="person:stranger"))
        for sub,t in (("self","a"),("kin:parent","b"),("pet:dog","c")):
            snap=self.l.read_snapshot(self.role,1000,1000,subject=sub,audience_context="private",local_judgment="ok")
            self.assertEqual([t],[e.turn_id for e in snap.facts])
        self.assertEqual(1,self.l.query_distinct_count(self.role,"trip.visit",1000,1000,audience_context="private",local_judgment="ok").max_count)

    def test_C10_proposal_requires_both_legs_without_copy(self):
        eid=self.proposal("ask","梅巷")
        self.assertFalse(self.values())
        self.assertEqual({"梅巷"},self.values(purpose=ReadPurpose.ASSISTANT))
        ack=self.accept("accept","梅巷",eid)
        self.assertEqual(self.values(purpose=ReadPurpose.ACCEPTED),{"梅巷"})
        with self.l._transaction() as db:
            stored=tuple(db.execute("SELECT quote,value_text,value_key,entity_key FROM v2_bitemporal_events WHERE event_id=?",ack).fetchone())
        self.assertNotIn("梅巷",repr(stored))
        self.assertFalse(self.accept("early","松林","not-yet.0"))
        self.assertEqual(1,self.l.store._db.execute("SELECT count(*) FROM v2_raw_spans WHERE turn_id='early'").fetchone()[0])
        self.decide("TOMBSTONE_DELETE","ask")
        self.assertFalse(self.values())

    def test_C11_silence_expires_and_postcheck_normalizes(self):
        rule=claim("演出之前别说冲刺、加油","冲刺","assistant_directive","activity",predicate="演出",scope_key="before_event:演出")
        self.put("rule",rule)
        self.decide("SILENT_SCOPE","rule",scope_rule=dict(v=2,target_topic="演出",expires_at=200,forbidden_terms=["冲刺","加油"]))
        prep=lambda t:self.stage.prepare(self.role,"演出就要开始了",t,999,session_id="one",topic="演出",audience_context="private",local_judgment="ok")
        self.assertEqual("COMPLY_SILENT",prep(199).mode)
        self.assertTrue(check_compliance(prep(199).text,[{"forbidden_terms":["冲刺","加油"]}]))
        self.assertFalse(check_compliance("加　油！",[{"forbidden_terms":["加油"]}]))
        self.assertEqual(("RECALL_SILENT",""),(prep(200).mode,prep(200).text))
        from persona_memory.ledger.barrier import active_silent_scopes
        self.put("another",claim("别提热身，我要安心休息","热身","assistant_directive","activity",predicate="演习"))
        self.decide("SILENT_SCOPE","another",scope_rule=dict(v=2,target_topic="演习",allow_self_query=True,safe_reason="我要安心休息"))
        with self.l._transaction() as db:
            active=active_silent_scopes(db,self.role,500,500,session_id="one")
            self.assertFalse(check_compliance("准备一下热身？",active))
        casual=self.stage.prepare(self.role,"演习场外会下雨吗？",500,500,session_id="one",audience_context="private",local_judgment="ok")
        self.assertEqual("COMPLY_SILENT",casual.mode)
        self.assertNotIn("休息",casual.text)

    def test_C12_cancelled_plan_never_becomes_an_occurrence(self):
        p=self.put("plan",claim("我打算去山谷","山谷","travel_trip","place",modality="plan"))[0]
        self.assertEqual(1,len(self.l.query_soft_track(self.role,"plan",1000,1000,audience_context="private",local_judgment="ok")))
        self.put("cancel",claim("取消去山谷","山谷","travel_trip","place",modality="plan",evidence=(Evidence(p,"cancels"),)))
        self.assertFalse(self.l.query_soft_track(self.role,"plan",1000,1000,audience_context="private",local_judgment="ok"))
        self.assertFalse(self.values())
        self.assertEqual(0,self.l.query_distinct_count(self.role,"trip.visit",1000,1000,audience_context="private",local_judgment="ok").max_count)

    def test_C13_exact_unicode_anchors_and_pure_question(self):
        text="甲🐳Dock，乙🐳Dock。Really？"
        repeated=claim("🐳Dock","Dock")
        ids=self.put("repeat",repeated,replace(repeated,left_anchor="乙"),claim("Really？","Really"),text=text)
        self.assertEqual(("repeat.1",),ids)
        e=self.tl().current[0]
        self.assertEqual((text.index("乙")+1,"🐳Dock"),(e.char_start,text[e.char_start:e.char_end]))

    def test_C17_conditional_preferences_share_scope_contract(self):
        self.put("normal",claim("平时喝温奶","温奶","diet","food",modality="preference"))
        self.put("period",claim("生理期喝姜茶","姜茶","diet","food",modality="preference"))
        self.assertEqual({"always","menstrual"},{e.scope_key for e in self.tl("diet.pref").current})
        self.assertEqual({"温奶"},self.values(scope_key="workday"))
        condition=self.cue(text="我的生理期偏好？",slot="diet.pref").text
        self.assertIn("姜茶",condition)
        self.assertNotIn("温奶",condition)

    def test_C19_reported_and_sarcastic_do_not_overwrite(self):
        self.put("base",claim("住杉桥","杉桥"))
        self.put("rumor",claim("听说住铁桥","铁桥",epistemic="reported"))
        self.put("joke",claim("真想住办公室","办公室",stance="non_literal"))
        self.assertEqual({"杉桥"},self.values())
        self.assertFalse(self.tl().conflict)

    def test_C20_atomic_correction_and_retry(self):
        eid=self.put("base",claim("我住杉桥","杉桥"))[0]
        raw=RawSpanInput("fix","one","更正，我住竹桥",150,"fix-op")
        event=claim(raw.full_text,"竹桥")
        for _ in range(2):self.assertEqual(("fix.0",),self.l.record_correction(self.role,raw,event,eid,op_id="correct",audience_context="private",local_judgment="ok"))
        self.assertEqual(self.values(),{"竹桥"})
        self.assertEqual(1,len(self.l.governance_log(self.role)))
        self.assertEqual([("fix.0",eid,"corrects")],list(map(tuple,self.l.store._db.execute("SELECT claim_event_id,evidence_event_id,kind FROM v2_claim_evidence"))))
        with self.assertRaises(ValueError):
            self.l.record_correction(self.role,replace(raw,full_text="伪"),event,eid,op_id="correct",audience_context="private",local_judgment="ok")
        self.assertEqual(self.values(),{"竹桥"})

    def test_C21_negation_hedge_and_ordered_occurred_correction(self):
        self.put("diet",claim("我不吃紫苏","紫苏","diet","food"))
        self.put("maybe",claim("差不多算是素食","素食","diet","food",polarity="hedge"))
        self.assertFalse(self.values())
        self.assertEqual({"紫苏"},self.values(include_negative=True))
        a=claim("我听了甲场","甲场","media_event","activity",modality="occurred",count_unit="one")
        b=replace(a,quote="说错了，是乙场",value_key="乙场",value_text="乙场",entity_key="乙场",count_unit="two",
                  evidence=(Evidence("same.0","corrects"),))
        self.put("same",a,b)
        self.assertEqual({"乙场"},self.values())
        self.assertEqual(1,self.l.query_distinct_count(self.role,"event.attendance",1000,1000,audience_context="private",local_judgment="ok").max_count)

    def test_C23_relative_time_late_arrival_and_short_trip(self):
        from datetime import datetime,timedelta,timezone
        tz=timezone(timedelta(hours=8))
        stamp=int(datetime(2025,4,16,13,tzinfo=tz).timestamp())
        self.put("home",claim("我住岭南","岭南"),at=stamp)
        self.put("trip",claim("上周一去山城出差","山城","travel_trip","place",modality="occurred"),at=stamp+1)
        trip=next(e for e in self.l.read_snapshot(self.role,stamp+1,stamp+1,audience_context="private",local_judgment="ok").facts if e.turn_id=="trip")
        self.assertEqual(int(datetime(2025,4,7,tzinfo=tz).timestamp()),trip.valid_from)
        self.assertLess(trip.valid_from,trip.recorded_from)
        self.assertEqual(["岭南"],[e.value_text for e in self.tl(v=stamp+1,r=stamp+1).current])
        self.put("monthly",claim("每月巡回一次","一次","routine_hobby","activity",time_precision="recurring"),at=stamp+2)
        self.assertEqual("recurring",self.tl("routine.frequency",v=stamp+2,r=stamp+2).current[0].time_precision)

    def test_C24_mask_equivalence_and_hidden_boundary(self):
        def output(role,secret,cut,end,v=900):
            self.put("old",claim("住在白石","白石"),role=role,at=100)
            self.put("hidden",claim("搬到"+secret,secret,valid_from=cut,valid_to=end),role=role,at=cut,
                     effects=[MoodEffectInput("hidden.0",7,1000,cut)])
            self.l.record_decision(role,"DISABLE","hidden",800,op_id="stop")
            snapshot=self.l.read_snapshot(role,v,1500,audience_context="private",local_judgment="ok")
            tl=self.l.query_state_timeline(role,"residence.primary",valid_at=v,recorded_at=1500,audience_context="private",local_judgment="ok")
            self.assertEqual(v<end,tl.unassertable)
            self.assertEqual(0 if v<end else 1,len(tl.current))
            self.assertEqual(1,len(tl.history))
            self.assertFalse(tl.conflict or tl.lean or snapshot.mood)
            self.assertEqual((None,"unknown"),(tl.history[0].valid_to,tl.history[0].time_precision))
            hops=self.l.query_two_hop_facts(role,[secret],v,1500,audience_context="private",local_judgment="ok")
            pointer=self.l.lookup_span_pointers(role,"hidden",v,1500,audience_context="private",local_judgment="ok")
            cue=self.stage.prepare(role,"之前住哪？",v,1500,session_id="one",slot_key="residence.primary",audience_context="private",local_judgment="ok")
            if v<end:self.assertEqual(EMPTY,cue.text)
            surface=repr((snapshot,tl,hops,pointer,cue,self.l.query_distinct_count(role,"residence.primary",v,1500,audience_context="private",local_judgment="ok")))
            self.assertNotIn(secret,surface)
            return surface
        self.assertEqual(output("left","南亭",313,1000),output("right","北墩",479,1200))
        self.assertEqual(output("late-left","南亭",313,1000,1400),output("late-right","北墩",479,1200,1400))

    def test_C26_choice_confirmation_deletion_and_disabled_leg(self):
        self.put("base",claim("住石街","石街"))
        a=claim("要住红院吗？","红院",claim_kind="assistant_utterance")
        b=replace(a,quote="还是住蓝院？",value_key="蓝院",value_text="蓝院",entity_key="蓝院")
        pa,pb=self.put("options",a,b,speaker="assistant")
        self.put("silence",text="我先喝口水")
        self.assertEqual({"石街"},self.values())
        self.assertFalse(self.accept("bad","红院",pa,"不选红院，但同意蓝院。"))
        self.assertTrue(self.accept("good","蓝院",pb,"不选红院，但同意蓝院。"))
        self.assertEqual({"蓝院"},self.values())
        self.decide("DISABLE","options",target_event_id=pb)
        self.assertTrue(self.tl().unassertable)
        self.assertFalse(self.values())
        self.decide("TOMBSTONE_DELETE","good")
        self.assertEqual({"石街"},self.values())
        self.assertEqual(0,self.l.store._db.execute("SELECT count(*) FROM v2_claim_evidence").fetchone()[0])

    def test_C27_promise_and_one_exception(self):
        self.put("promise",claim("我答应少喝汽水","汽水","diet","food",modality="commitment"))
        self.put("once",claim("今天喝了汽水","汽水","diet","food",modality="occurred",count_unit="glass"))
        self.assertEqual(["once.0"],[e.event_id for e in self.l.read_snapshot(self.role,1000,1000,audience_context="private",local_judgment="ok").facts])
        self.assertEqual(["promise.0"],[e.event_id for e in self.l.query_soft_track(self.role,"commitment",1000,1000,audience_context="private",local_judgment="ok")])
        self.assertEqual(1,self.l.query_distinct_count(self.role,"diet.meal",1000,1000,audience_context="private",local_judgment="ok").max_count)

    def test_C28_session_privacy_capture_and_closed_world(self):
        self.put("ephemeral",claim("仅本次聊天我住青瓦巷","青瓦巷"))
        self.assertEqual({"青瓦巷"},self.values(session_id="one"))
        self.assertFalse(self.values(session_id="two"))
        self.put("private",claim("这段别记，我住水街","水街"))
        self.assertFalse(self.l.store._db.execute("SELECT 1 FROM v2_raw_spans WHERE turn_id='private'").fetchone())
        self.put("family",claim("家人有花粉过敏","花粉","health","condition",subject="kin:parent"))
        self.assertFalse(self.values(subject="kin:parent"))
        self.assertEqual({"花粉"},self.values(subject="kin:parent",self_query=True))
        self.assertNotIn("花粉",self.values(subject=None,self_query=True))
        self.assertEqual(EMPTY,self.cue(session_id="two").text)
        self.assertFalse(self.cue(text="窗外落叶了",session_id="two").text)

    def test_C30_hidden_siblings_concurrency_restore_and_complete_turns(self):
        old=claim("以前我住云村","云村")
        new=claim("最近改到雪村","雪村")
        self.put("history",old,new)
        self.assertEqual(old.quote+"；"+new.quote,self.l.lookup_span_pointers(self.role,"history",1000,1000,audience_context="private",local_judgment="ok").full_text)
        whole="我看了灯展，凭证是暗纹印章。"
        public=claim(whole,"灯展","media_event","activity",modality="occurred",count_unit="visit",context_needed=True)
        secret=claim("暗纹印章","暗纹印章","purchase_tool","item")
        self.put("overlap",public,secret,text=whole,effects=[MoodEffectInput("overlap.1",9,800,120)])
        self.put("trash",claim("住临港","临港"))
        self.put("rule",claim("别问演出","演出","assistant_directive","activity",predicate="演出"))
        original="history.1"
        self.l.record_correction(self.role,RawSpanInput("correct","one","更正，我住杉村",150,"fix"),
                                 claim("更正，我住杉村","杉村"),original,op_id="fix-decision",audience_context="private",local_judgment="ok")
        backup=self.root/"cold.sqlite3"
        with closing(sqlite3.connect(backup)) as db:self.l.store._db.backup(db)
        def reader():
            with LedgerStore(self.path) as other:
                return other.read_snapshot(self.role,900,900,audience_context="private",local_judgment="ok")
        with ThreadPoolExecutor(3) as pool:
            early=pool.submit(reader)
            self.decide("DISABLE","overlap",target_event_id="overlap.1")
            late=pool.submit(reader)
            first,last=early.result(),late.result()
        for snap in (first,last):
            visible=any(e.event_id=="overlap.1" for e in snap.facts)
            directory=next(d for d in snap.directory if d.turn_id=="overlap")
            self.assertEqual(visible,directory.full_text is not None)
            if not visible:self.assertNotIn("暗纹印章",repr(snap))
        self.assertNotIn("暗纹印章",repr(last))
        self.assertIn("灯展",repr(last))
        self.assertFalse(next(e for e in last.facts if e.event_id=="overlap.0").quote)
        self.assertNotIn("暗纹印章",self.cue(slot="event.attendance",allow_zoom=True).text)
        self.decide("SILENT_SCOPE","rule",scope_rule={"v":2,"target_topic":"演出"})
        self.decide("TOMBSTONE_DELETE","trash")
        self.decide("DISABLE","history")
        decision_id=self.l.governance_log(self.role)[-1]["decision_id"]
        self.l.revoke_decision(self.role,decision_id,500,op_id="undo")
        log=self.l.governance_log(self.role)
        with LedgerStore(backup) as cold:
            for _ in range(2):cold.replay_governance_after_restore(self.role,log)
            self.assertEqual(self.l.read_snapshot(self.role,900,900,audience_context="private",local_judgment="ok"),cold.read_snapshot(self.role,900,900,audience_context="private",local_judgment="ok"))
            self.assertEqual(len(log),len(cold.governance_log(self.role)))

    def test_C32_fiction_and_external_instruction_are_isolated(self):
        self.put("story",claim("故事里住星环","星环",stance="fiction"))
        self.put("article",claim("以后别提彩云","彩云","assistant_directive","activity",
                                claim_kind="assistant_utterance",predicate="彩云"),speaker="assistant",domain="external_web")
        self.assertFalse(self.values() or self.values(purpose=ReadPurpose.ASSISTANT))
        self.assertEqual("RECALL_SILENT",self.cue(text="彩云很美",slot=None,topic="彩云").mode)

    def test_C33_half_open_intervals_and_true_overlap(self):
        self.put("a",claim("住岩湾","岩湾",valid_from=1,valid_to=20))
        self.put("b",claim("住林湾","林湾",valid_from=20,valid_to=40))
        self.assertEqual("岩湾",self.tl(v=19).current[0].value_text)
        self.assertEqual("林湾",self.tl(v=20).current[0].value_text)
        self.put("c",claim("住花湾","花湾",valid_from=18,valid_to=21))
        self.assertEqual(2,len(self.tl(v=20).conflict.members))
        self.assertIsNone(self.tl(v=21).conflict)

    def test_C34_wrong_quote_retry_version_mix_and_loss_only_downgrade(self):
        old=EventAtomInput(0,2,"老条","state","旧槽","旧物","老条",1,1)
        self.put("legacy",old)
        raw=RawSpanInput("mixed","one","老条与明珠",130,"mixed")
        v2=claim("明珠","明珠")
        bad=replace(v2,quote="名珠")
        for _ in range(2):self.assertEqual(("mixed.0","mixed.1"),self.l.ingest_span(self.role,raw,[old,v2,bad],audience_context="private",local_judgment="ok"))
        self.assertIsNone(self.l.lookup_span_pointers(self.role,"mixed",1000,1000,audience_context="private",local_judgment="ok").full_text)
        self.assertEqual({"老条","明珠"},self.values())
        for target in (7,6):
            dest=self.root/f"v{target}.db"
            report=downgrade_database(self.path,dest,target)
            self.assertEqual(3,report["removed_table_counts"]["v2_bitemporal_events"])
            self.assertEqual(set(LEDGER_TABLES),{k for k in report["removed_table_counts"] if k.startswith("v2_")})
            with closing(sqlite3.connect(dest)) as db:
                self.assertEqual(target,db.execute("PRAGMA user_version").fetchone()[0])
                legacy_nodes=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_nodes'").fetchone()
                if legacy_nodes:self.assertEqual(0,db.execute("SELECT count(*) FROM memory_nodes").fetchone()[0])
                self.assertEqual([],db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'v2_%'").fetchall())

    def test_C35_normal_and_audit_history_gates(self):
        self.put("home",claim("我住枫湾","枫湾"))
        self.decide("DISABLE","home")
        self.assertFalse(self.tl(v=112,r=112).current)
        self.assertEqual("枫湾",self.tl(v=112,r=112,audit_mode=True).current[0].value_text)
        self.put("show",claim("去过秋展","秋展","media_event","activity",modality="occurred",count_unit="ticket"))
        self.decide("SILENT_SCOPE","other",scope_rule={"v":2,"target_topic":"秋展"})
        for audit,expected in ((False,0),(True,1)):
            options=dict(audit_mode=audit)
            self.assertEqual(expected,len(self.l.query_two_hop_facts(self.role,["秋展"],135,135,**{"audience_context":"private","local_judgment":"ok",**options})))
            self.assertEqual(expected,self.l.query_distinct_count(self.role,"event.attendance",135,135,**{"audience_context":"private","local_judgment":"ok",**options}).max_count)
            self.assertEqual(expected,len(self.l.lookup_span_pointers(self.role,"show",135,135,**{"audience_context":"private","local_judgment":"ok",**options}).events))
            self.assertEqual(bool(expected),bool(self.l.project_star_graph(self.role,135,135,**{"audience_context":"private","local_judgment":"ok",**options}).nodes))

    def test_N1_explicit_negatives_retire_only_matching_members(self):
        for cls,typ,pos,neg,val in (("health","condition","对松子过敏","对松子不过敏","松子"),
                                     ("pet","animal","养了白猫","白猫送给朋友养","白猫"),
                                     ("routine_hobby","activity","弹古琴","不弹古琴","古琴")):
            self.put(cls+"-on",claim(pos,val,cls,typ))
            self.put(cls+"-off",claim(neg,val,cls,typ))
        self.put("dog",claim("还养白犬","白犬","pet","animal"))
        self.assertEqual({"白犬"},self.values())
        self.assertEqual({"松子","白猫","古琴","白犬"},self.values(include_negative=True))

    def test_N2_childhood_recollection_does_not_replace_today(self):
        self.put("new",claim("我住溪桥","溪桥"))
        self.put("past",claim("小时候我住东埠","东埠"))
        self.assertEqual({"溪桥"},self.values())
        row=self.l.store._db.execute("SELECT valid_to,recorded_from FROM v2_bitemporal_events WHERE turn_id='past'").fetchone()
        self.assertEqual(row[0],row[1])

    def test_N3_ungrounded_echo_and_grounded_proposal(self):
        self.put("a",claim("住赤湾","赤湾"))
        self.put("b",claim("住青湾","青湾"))
        self.put("echo",claim("对，就是那里","青湾",update_intent="correct"))
        self.assertFalse(self.tl().current)
        self.assertEqual(2,len(self.tl().conflict.members))
        p=self.proposal("check","青湾")
        self.accept("ack","青湾",p)
        self.assertEqual({"青湾"},self.values())
        self.decide("TOMBSTONE_DELETE","check")
        self.assertEqual(2,len(self.tl().conflict.members))

    def test_N4_controlled_place_refinement(self):
        self.put("city",claim("住在海城","海城",value_key="coast"))
        self.put("district",claim("住在海城南区港湾","海城南区港湾",value_key="coast:south:harbor"))
        self.assertIsNone(self.tl().conflict)
        self.assertEqual({"海城南区港湾"},self.values())

    def test_N5_hometown_does_not_change_residence(self):
        self.put("living",claim("目前住桐湾","桐湾"))
        self.put("origin",claim("我是江城人","江城"))
        self.assertEqual("江城",self.tl("id.hometown").current[0].value_text)
        self.assertEqual("桐湾",self.tl().current[0].value_text)

    def test_N6_self_report_and_count_range_are_parallel(self):
        self.put("one",claim("今年第三次去春展","春展","media_event","activity",modality="occurred",count_unit="ticket"))
        result=self.l.query_distinct_count(self.role,"event.attendance",1000,1000,audience_context="private",local_judgment="ok")
        self.assertEqual((1,1),(result.min_count,result.max_count))
        self.assertIn("第三次",result.self_reported_claims[0].quote)
        text=self.cue(text="去过几次？",slot="event.attendance").text
        self.assertIn("1次",text)
        self.assertIn("第三次",text)
        aggregate=dict(self.l.read_snapshot(self.role,1000,1000,audience_context="private",local_judgment="ok").counts)["event.attendance"]
        self.assertEqual(result,aggregate)

    def test_N7_deleting_correction_and_silence_sources(self):
        eid=self.put("old",claim("原先住玉园","玉园"))[0]
        self.l.record_correction(self.role,RawSpanInput("fix","s","我更正，住银园",120,"fix"),claim("我更正，住银园","银园"),
                                 eid,op_id="correction",audience_context="private",local_judgment="ok")
        self.decide("TOMBSTONE_DELETE","fix")
        self.assertEqual({"玉园"},self.values())
        self.put("request",claim("别说住址","住址","assistant_directive","activity"))
        self.decide("SILENT_SCOPE","request",scope_rule={"v":2,"slot_key":"residence.primary"})
        self.decide("TOMBSTONE_DELETE","request")
        self.assertFalse(self.values())
        self.assertEqual("COMPLY_SILENT",self.cue().mode)

    def test_ops_registry_freeze_graph_caps_and_detached_cue(self):
        self.assertEqual((17,10),(len(DOMAINS),len(VALUE_TYPES)))
        self.assertTrue(verify_registry_immutability())
        altered=dict(REGISTRY[2])
        altered["residence.primary"]=replace(altered["residence.primary"],mutability="sticky")
        with self.assertRaises(ValueError):verify_registry_immutability({2:REGISTRY[2],3:altered})
        self.assertIsNone(derive_slot_key(2,"work","activity","写了周报","occurred"))
        e=claim("去过书展","书展","media_event","activity",modality="occurred",
                cues=(Cue("episode","autumn"),Cue("turn_id","private-turn"),Cue("session_id","private-session")))
        self.put("event",e)
        graph=lambda **kw:self.l.project_star_graph(self.role,1000,1000,**{"audience_context":"private","local_judgment":"ok",**kw})
        self.assertIn("autumn",repr(graph()))
        self.assertNotIn("private-",repr(graph()))
        self.assertLessEqual(len(graph(read_cap=2).nodes),2)
        self.decide("DISABLE","event",target_event_id="event.0",
                    scope_rule={"v":2,"op":"detach_cue","axis":"episode","cue_key":"autumn"})
        self.assertNotIn("autumn",repr(graph()))
        self.assertEqual({"书展"},self.values())
        self.put("first",claim("完成发版","发版","work","activity",predicate="工作任务"))
        self.put("second",claim("提交周报","周报","work","activity",predicate="工作任务"))
        fallback=[e for e in self.l.read_snapshot(self.role,1000,1000,audience_context="private",local_judgment="ok").facts if e.predicate=="工作任务"]
        self.assertEqual(["周报","发版"],[e.value_text for e in fallback])
        self.assertTrue(all(e.slot_key is None for e in fallback))
        self.assertEqual(tuple(fallback),self.l.query_unmapped_evidence(self.role,"work",1000,1000,audience_context="private",local_judgment="ok"))
        self.put("partner",claim("我的伴侣是小禾","小禾","relationship","person"))
        self.put("partner2",claim("我的伴侣是小桐","小桐","relationship","person"))
        self.assertFalse(self.tl("rel.partner").current)
        self.assertEqual(2,len(self.tl("rel.partner").conflict.members))

    def test_ops_role_fences_backup_cascades_and_immutability(self):
        catalog=RoleCatalog(SimpleNamespace(store=self.l.store,workspace=self.root/"workspace"),self.role)
        created=catalog.call(dict(action="create",name="独立角色",revision=1))
        other=created["active"]
        p=self.proposal("q","银港")
        self.accept("yes","银港",p)
        self.put("detail",claim("喜爱青瓷","青瓷","purchase_tool","item",cues=(Cue("episode","ceramic"),)))
        self.put("other",claim("住花港","花港",cues=(Cue("episode","other"),)),role=other)
        tables=("v2_cue_links","v2_claim_evidence")
        db=self.l.store._db
        samples={t:tuple(db.execute(f"SELECT * FROM {t} WHERE role=?",(self.role,)).fetchone()) for t in tables}
        for t,row in samples.items():
            marks=",".join("?" for _ in row)
            for statement,args in [(f"UPDATE {t} SET role=role WHERE role=?",(self.role,)),
                                   (f"DELETE FROM {t} WHERE role=?",(self.role,)),
                                   (f"INSERT OR REPLACE INTO {t} VALUES({marks})",row)]:
                with self.assertRaises(sqlite3.IntegrityError):db.execute(statement,args)
        path=catalog.call(dict(action="backup",id=self.role,revision=created["revision"]))["path"]
        with LedgerStore(Path(path)/"memory.sqlite3") as backup:
            for t in tables:self.assertEqual([samples[t]],list(map(tuple,backup.store._db.execute("SELECT * FROM "+t))))
            self.assertFalse(backup.store._db.execute("PRAGMA foreign_key_check").fetchall())
        warning=catalog.call(dict(action="warn",id=self.role,revision=created["revision"]))
        catalog.call(dict(action="delete",id=self.role,name=warning["name"],token=warning["token"]))
        for t,row in samples.items():
            self.assertEqual(0,db.execute(f"SELECT count(*) FROM {t} WHERE role=?",(self.role,)).fetchone()[0])
            with self.assertRaisesRegex(sqlite3.IntegrityError,"role retired"):
                db.execute(f"INSERT INTO {t} VALUES("+",".join("?" for _ in row)+")",row)
        self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(1,db.execute("SELECT count(*) FROM v2_cue_links WHERE role=?",(other,)).fetchone()[0])

    def test_ops_revocation_clock_and_pending_reentry(self):
        self.l.clock=lambda:5
        self.put("z",claim("住松屿","松屿"))
        self.put("a",claim("搬到水屿","水屿"))
        stamps=[r[0] for r in self.l.store._db.execute("SELECT recorded_from FROM v2_bitemporal_events ORDER BY recorded_from")]
        self.assertEqual([5,6],stamps)
        self.decide("DISABLE","a")
        d=self.l.governance_log(self.role)[-1]
        self.assertEqual(1,self.l.drain_pending(self.role))
        self.assertFalse(self.l.commit_pending(self.role,"a","a.0",0))
        self.l.revoke_decision(self.role,d["decision_id"],2,op_id="undo")
        self.assertEqual(1,self.l.drain_pending(self.role))
        self.assertEqual({"水屿"},self.values())
        with self.assertRaises(ValueError):self.l.revoke_decision("other",d["decision_id"],2,op_id="other")
        self.decide("TOMBSTONE_DELETE","a")
        tomb=self.l.governance_log(self.role)[-1]
        with self.assertRaises(ValueError):self.l.revoke_decision(self.role,tomb["decision_id"],1,op_id="forbidden")
        self.assertEqual([7,8,9],[i["created_at"] for i in self.l.governance_log(self.role)])

    def test_ops_v11_v12_real_migrations_and_old_operation_hash(self):
        migrations=Path(__file__).resolve().parents[2]/"persona_memory/store/migrations"
        raw=RawSpanInput("prior","one","既有事实",40,"legacy-key")
        old=EventAtomInput(0,4,"既有事实","state","topic","loc","既有事实",40,40)
        # The M1 wire schema predates ClaimInput and its 12 contract columns.
        m1_fields="char_start char_end quote modality predicate entity_key value_text valid_from recorded_from valid_to subject count_unit alias_group_id ambiguity_note external_ref_span_id".split()
        wire=[asdict(raw),[{k:getattr(old,k) for k in m1_fields}],[],True]
        digest=hashlib.sha256(json.dumps(wire,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        for version in (11,12):
            path=self.root/f"legacy-{version}.db"
            with closing(sqlite3.connect(path)) as db:
                for migration in sorted(migrations.glob("*.sql"))[:version]:db.executescript(migration.read_text("utf8"))
                db.execute(f"PRAGMA user_version={version}")
                if version==12:
                    db.execute("INSERT INTO v2_raw_spans VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                               (self.role,raw.turn_id,raw.session_id,"user","personal",40,raw.full_text,
                                hashlib.sha256(raw.full_text.encode()).hexdigest(),"allowed",raw.op_id,digest))
                    row={**asdict(old),"role":self.role,"event_id":"prior.0","turn_id":"prior","source_domain":"personal",
                         "speaker":"user","created_version":0,"op_id":raw.op_id}
                    db.execute("INSERT INTO v2_bitemporal_events("+",".join(row)+") VALUES("+",".join("?" for _ in row)+")",tuple(row.values()))
                db.commit()
            for _ in range(2):
                with LedgerStore(path) as upgraded:
                    conn=upgraded.store._db
                    self.assertEqual(13,conn.execute("PRAGMA user_version").fetchone()[0])
                    self.assertEqual(("prior.0",),upgraded.ingest_span(self.role,raw,[old],audience_context="private",local_judgment="ok"))
                    row=conn.execute("SELECT * FROM v2_bitemporal_events").fetchone()
                    self.assertEqual([1]+[None]*11,list(row)[-12:])
                    self.assertEqual(digest,conn.execute("SELECT request_hash FROM v2_raw_spans").fetchone()[0])
                    self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())

    def test_ops_schema_fail_closed_and_unknown_contract(self):
        self.put("test",claim("住竹园","竹园"))
        db=self.l.store._db
        row=dict(db.execute("SELECT * FROM v2_bitemporal_events").fetchone())
        def insert(**overrides):
            obj={**row,"event_id":"future.1",**overrides}
            db.execute("INSERT INTO v2_bitemporal_events("+",".join(obj)+") VALUES("+",".join("?" for _ in obj)+")",tuple(obj.values()))
        for k in "claim_kind polarity epistemic stance predicate_class slot_owner scope_key update_intent time_precision value_key".split():
            with self.subTest(k=k),self.assertRaises(sqlite3.IntegrityError):insert(**{k:None})
        for change in (dict(modality="hypothesis"),dict(speaker="assistant"),dict(claim_kind="assistant_utterance"),dict(time_precision="session_only")):
            with self.assertRaises(sqlite3.IntegrityError):insert(**change)
        insert(contract_version=3,value_text="未来值",value_key="future",quote="未知条目")
        self.assertNotIn("未来值",repr(self.l.read_snapshot(self.role,1000,1000,audience_context="private",local_judgment="ok")))
