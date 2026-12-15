"""Independent transformations at the public stage boundary."""
from dataclasses import FrozenInstanceError, replace
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger import inventory_core as core
from persona_memory.ledger.raw_context import SpanCandidate
from persona_memory.ledger.recall_request import parse_request
from persona_memory.ledger.queries import local_date
from scale import populate, Encoder, OPEN, QUERY


class Inventory(TestCase):
    def setUp(self):
        self.db=LedgerStore(":memory:")
        self.addCleanup(self.db.close)
        self.tick=2_000_000_000
        self.trace={}

    def put(self,key,text,**kw):
        self.tick+=1
        self.db.ingest_span("r",RawSpanInput(key,"s",text,self.tick,key),**OPEN,**kw)

    def ask(self,q=QUERY,**kw):
        cue=StageManager(self.db).prepare_recall("r",q,self.tick+5,self.tick+5,session_id="s",
                                               trace=self.trace,**OPEN,**kw)
        self.inv=self.trace["inventory"]
        self.assertEqual(cue.proof_ids,tuple(self.inv["delivered_proof_ids"]))
        if self.inv["inventory_state"]=="ExactCount":
            self.assertGreater(self.inv["bounds"][0],0)
            self.assertTrue(all(self.inv["certificate"].values()))
        return cue

    def observations(self,text,event=None):
        span=SpanCandidate("x","s",text,self.tick,"user","personal")
        return list(core.observe(span,event))

    def query(self,text):
        return core.InventoryQuery.parse(parse_request(text),local_date(self.tick))

    def test_experiential_aspect_open_verbs(self):
        for verb,obj in (("逛","甲地"),("登","甲山"),("买","甲物"),("吃","甲店"),("住","甲店"),("租","甲物")):
            with self.subTest(verb=verb):
                line=f"我{verb}过{obj}。"
                row,=self.observations(line)
                self.assertEqual((row.state,row.frame.predicate,row.frame.aspect,row.concrete_object),
                                 ("completed",verb,"过",obj))
                self.put(verb,line)
                self.assertEqual(self.ask(f"我{verb}过几次{obj}？").proof_ids,(verb,))

    def test_aspect_parity(self):
        for verb in ("逛","登","买","吃","住","租","参加","登记","去"):
            with self.subTest(verb=verb):
                a,b=(self.observations(f"我{verb}{aspect}甲乙。")[0] for aspect in "了过")
                self.assertEqual(replace(a.frame,aspect="过"),b.frame)
                self.assertEqual(a.family,b.family)

    def test_nonaspect_guo_boundaries(self):
        for word in ("超过","通过","经过","不过","错过","路过","度过","过去","过年","过度","过于",
                     "过分","过程","过敏","过错","过滤","过关","过早","过晚","对甲物过敏"):
            with self.subTest(word=word):
                line="我"+word+"甲地。"
                self.assertIsNone(core._experience_parts(line))
                self.assertFalse(any(r.frame.aspect=="过" for r in self.observations(line)))
        for line in ("我路过甲地。","我经过甲地。","我租过。","我住过","我吃过一次。","我买过了。"):
            with self.subTest(line=line):
                self.assertFalse(self.observations(line))

    def test_aspect_multiple_guo(self):
        for line,verb,aspect,obj in (("我过去住过甲店","住","过","甲店"),("我买过过滤器","买","过","过滤器"),
                                     ("我通过了审核","通过","了","审核"),("我去过过滤站","去","过","过滤站")):
            with self.subTest(line=line):
                r,=self.observations(line+"。")
                self.assertEqual((r.state,r.frame.predicate,r.frame.aspect,r.concrete_object),
                                 ("completed",verb,aspect,obj))
                self.assertEqual(self.query(f"我{verb}{aspect}几次{obj}？").target.canonical_id,obj)
        self.assertEqual(self.query("我过去住过几次甲店？").action,"住")
        self.assertEqual(self.query("我买过几次「过去的甲店」？").target.canonical_id,"过去的甲店")

    def test_experiential_nonassertions(self):
        for i,line in enumerate(("我没住过甲店","我未住过甲店","我从未住过甲店","如果我住过甲店","听说我住过甲店",
                                 "我住过甲店吗","我住过甲店？","他住过甲店","小林住过甲店","甲某逛过甲店","我朋友住过甲店")):
            with self.subTest(line=line):
                self.assertFalse(self.observations(line))
                self.put(str(i),line)
        self.assertFalse(self.ask("我住过几次甲店？").proof_ids)
        event=SimpleNamespace(stance="literal",epistemic="asserted",polarity="affirm",update_intent="",modality="occurred")
        for field,value in (("polarity","deny"),("epistemic","inferred"),("stance","ironic")):
            with self.subTest(field=field):
                bad=SimpleNamespace(**{**vars(event),field:value})
                self.assertFalse(self.observations("我住过甲店。",bad))
        self.assertEqual(self.observations("我计划住过甲店。")[0].state,"planned")
        self.assertEqual(self.observations("我总共住过甲店三次。")[0].state,"reported")

    def test_object_ordinal_preservation(self):
        for name in ("第一个展","第二个展","第一间馆","第二间馆","第3号馆","「一个展」","“第三场展”"):
            with self.subTest(name=name):
                self.put(name,"我去了"+name+"。")
                query=f"我去了几次{name}？"
                self.assertEqual(self.query(query).target.canonical_id,name.strip("「」“”"))
                self.assertEqual(self.ask(query).proof_ids,(name,))

    def test_classifier_requires_number(self):
        for obj in ("本馆","台灯","场馆","张三","个展"):
            with self.subTest(obj=obj):
                row,=self.observations("我看过"+obj+"。")
                self.assertEqual(row.concrete_object,obj)
                self.assertEqual(self.query(f"我看了几次{obj}？").target.canonical_id,obj)
        for quantity in ("一个","两张","三件","另一次"):
            with self.subTest(quantity=quantity):
                row,=self.observations(f"我买了{quantity}甲物。")
                self.assertEqual(row.concrete_object,"甲物")
                self.assertEqual(self.query(f"我买了几次{quantity}甲物？").target.canonical_id,"甲物")
        row,=self.observations("我看了场甲剧。")
        self.assertEqual(row.concrete_object,"场甲剧")
        for unit,relation in (("场","⊑"),("次","⊥")):
            with self.subTest(unit=unit):
                target=self.query(f"我看过多少{unit}甲剧？").target
                self.assertEqual(row.frame.patient.relation(target),relation)

    def test_occurrence_ordinal_compatibility(self):
        for ordinal in ("第三次","第二场","第五趟","第4回"):
            with self.subTest(ordinal=ordinal):
                row,=self.observations(f"我参加了{ordinal}甲会。")
                self.assertEqual(row.concrete_object,"甲会")
                self.assertEqual(self.query(f"我参加了几次{ordinal}甲会？").target.canonical_id,"甲会")
                self.assertEqual(core.decide(self.query("我去过几次甲会？"),row,core.DEFAULT_POLICY),core.YES)

    def test_same_object_unknown_action(self):
        for obj in ("甲地","乙协会甲地","岛"):
            for action in ("登上了","逛过"):
                with self.subTest(obj=obj,action=action):
                    r,=self.observations(f"我{action}{obj}。")
                    q=self.query(f"我去了几次{obj}？")
                    self.assertEqual(core.decide(q,r,core.DEFAULT_POLICY),
                                     core.MembershipDecision("B","related_action",True))

    def test_activity_is_not_operation_conflict(self):
        for verb in ("登","爬"):
            with self.subTest(verb=verb):
                r,=self.observations(f"我{verb}过甲山。")
                self.assertIn("hiking",r.activity)
                self.assertEqual(core.decide(self.query("我去了几次甲山？"),r,core.DEFAULT_POLICY).reason,"related_action")

    def test_conflicting_operation_families(self):
        for request,witness in (("登记","修理"),("修理","登记")):
            with self.subTest(request=request):
                r,=self.observations(f"我{witness}了甲物。")
                q=self.query(f"我{request}了几次甲物？")
                self.assertEqual(core.decide(q,r,core.DEFAULT_POLICY,1.,0.),core.NO)

    def test_visit_requires_grounding(self):
        query="我去了几次甲地？"
        for i,line in enumerate(("我画了甲地。","我拍过甲地。","我提及了甲地。","我买过甲地的纪念品。","我看了甲地的照片。")):
            with self.subTest(line=line):
                row,=self.observations(line)
                self.assertNotEqual(core.decide(self.query(query),row,core.DEFAULT_POLICY,1.,0.),core.YES)
                self.put(str(i),line)
        self.ask(query)
        self.assertEqual(self.inv["authorized_member_candidates"],[])
        self.assertEqual(self.inv["inventory_state"],"Unresolved")

    def test_related_action_certificate(self):
        self.put("lead","我登过甲山。")
        for mixed in (False,True):
            with self.subTest(mixed=mixed):
                if mixed:
                    self.put("visit","我去了甲山。")
                cue=self.ask("我去了几次甲山？")
                self.assertEqual(self.inv["inventory_state"],"LowerBound" if mixed else "Unresolved")
                self.assertFalse(self.inv["certificate"]["classification_complete"])
                self.assertEqual(self.inv["bounds"][0],int(mixed))
                self.assertEqual(cue.proof_ids,("visit",) if mixed else ("lead",))
                self.assertIn("我去了甲山" if mixed else "我登过甲山",cue.text)

    def test_cancel_object_variants(self):
        for text,verb,obj in (("去甲地取消了","去","甲地"),("我取消了去甲地的行程","去","甲地"),
                              ("我把去甲地的安排取消了","去","甲地"),("我撤销了甲地","","甲地"),
                              ("我将原定去甲地的计划已经撤销","去","甲地"),("我取消了去「一个展」的计划","去","一个展"),
                              ("我取消了参加第二场甲会的安排","参加","甲会"),("我去目的地的安排告吹了","去","目的地"),
                              ("我把去甲地的行程作废了","去","甲地"),("我去将台的计划已取消","去","将台"),
                              ("我把将台的安排取消了","","将台"),("我取消了原定去甲地的行程","去","甲地")):
            with self.subTest(text=text):
                r,=self.observations(text+"。")
                self.assertEqual((r.state,r.frame.predicate,r.concrete_object),("cancelled",verb,obj))

    def test_cancel_intention_vs_nominal_plan(self):
        for prefix in ("计划","准备","可能","没有","打算","考虑","建议","想"):
            with self.subTest(prefix=prefix):
                line=f"我{prefix}取消甲会。"
                self.assertIsNone(core._status(line,None))
                self.assertFalse(self.observations(line))
        for marker in ("取消了","已取消","已经撤销","作废了"):
            with self.subTest(marker=marker):
                r,=self.observations("我参加甲会的计划"+marker+"。")
                self.assertEqual((r.state,r.concrete_object),("cancelled","甲会"))
        self.assertFalse(self.observations("我参加甲会的计划可能取消。"))

    def test_reschedule_object_and_date(self):
        for marker in ("改期到","改到","改为","推到","延后到","提前到","延期至","调到","顺延至"):
            with self.subTest(marker=marker):
                r,=self.observations(f"4月1日我把去甲地的行程{marker}5月5日。")
                self.assertEqual((r.state,r.frame.predicate,r.concrete_object,r.day),
                                 ("rescheduled","去","甲地",date(2033,5,5)))

    def test_lifecycle_without_explicit_id(self):
        for i,obj in enumerate(("甲地","乙地")):
            with self.subTest(obj=obj):
                ids=[f"{i}-{n}" for n in range(3)]
                for key,line in zip(ids,(f"我计划去{obj}。",f"我把去{obj}的行程改到5月5日。",f"去{obj}的计划取消了。")):
                    self.put(key,line)
                self.assertFalse(self.ask(f"我去了几次{obj}？").proof_ids)
                self.assertEqual(self.inv["instances"],[dict(sources=ids,state="cancelled",
                                 trajectory=["planned","rescheduled","cancelled"])])
                self.assertTrue(self.inv["certificate"]["lifecycle_complete"])

    def test_concrete_identity_and_syntax(self):
        a="今天我出席了晚风展。"
        obs,=core.observe(SpanCandidate("x","s",a,self.tick,"user","personal"),None)
        self.assertEqual(obs.concrete_object,"晚风展")
        with self.assertRaises(FrozenInstanceError):
            obs.unit="展"
        for text in ("我出席的展有几场？","我实际出席几场展？"):
            q=core.InventoryQuery.parse(parse_request(text),local_date(self.tick))
            self.assertEqual((q.action,q.target.canonical_id),("出席","展"))
            self.assertEqual(core.decide(q,obs,core.DEFAULT_POLICY).value,"M+")
        self.assertEqual(obs.concrete_object,"晚风展")

    def test_rename_organization_and_region(self):
        for i,name in enumerate(("冰山","云烟","金帆")):
            self.put(str(i),"昨天我参加了"+name+"协会春会。")
        for i,name in enumerate(("冰山","云烟","金帆")):
            self.assertEqual(self.ask("我参加了几次"+name+"协会春会？").proof_ids,(str(i),))
        self.put("short","我参加了春会。")
        self.ask("我参加了几次冰山协会春会？")
        self.assertEqual(self.inv["inventory_state"],"LowerBound")
        self.put("sub","我游览了云坪北峰。")
        self.assertEqual(self.ask("我到访过几次云坪？").proof_ids,("sub",))

    def test_move_past_thousand_and_page_boundaries(self):
        populate(self.db,1001)
        for size in (1,19,128,4096):
            with patch.object(core,"DEFAULT_POLICY",replace(core.DEFAULT_POLICY,page_size=size)):
                self.assertEqual(self.ask().proof_ids,("1001",))
                self.assertEqual(self.inv["pool"],1001)
        self.put("restricted","今天我去了星渡湾。请保密。")
        self.assertEqual(self.ask(paragraph_boundary=True).proof_ids,("1001",))
        self.assertNotIn("restricted",repr(self.trace))

    def test_early_target_after_insertions(self):
        self.db.ingest_span("r",RawSpanInput("start","s","今天我去了星渡湾。",0,"start"),**OPEN)
        populate(self.db,1001)
        self.db.record_decision("r","DISABLE","1001",1002,op_id="remove_duplicate")
        self.assertEqual(self.ask().proof_ids,("start",))
        self.assertEqual(self.inv["authorized_scan"][0],"start")
        self.assertEqual(self.inv["bounds"],[1,1])

    def test_copy_again_place_and_day(self):
        self.put("a","昨天我去了星渡湾。")
        self.put("b","昨天我去了星渡湾。")
        self.ask()
        self.assertEqual(self.inv["bounds"],[1,1])
        self.put("c","昨天我再次去了星渡湾。")
        self.ask()
        self.assertEqual(self.inv["bounds"],[2,2])
        self.put("d","今天我去了星渡湾。")
        self.ask()
        self.assertEqual(self.inv["bounds"],[3,3])
        self.ask("我去过几处地点？")
        self.assertEqual(self.inv["bounds"],[1,1])
        self.put("e","我去了星渡湾，说的是同一趟。")
        self.ask()
        self.assertEqual(self.inv["bounds"][0],3)
        self.assertEqual(self.inv["inventory_state"],"LowerBound")

    def test_temporal_and_revoke(self):
        self.put("a","昨天我去了星渡湾。")
        self.ask("昨天我去了几次星渡湾？")
        self.assertEqual(self.inv["inventory_state"],"ExactCount")
        self.put("unknown","我去了星渡湾。")
        self.ask("昨天我去了几次星渡湾？")
        self.assertFalse(self.inv["certificate"]["temporal_complete"])
        self.assertEqual(self.inv["inventory_state"],"LowerBound")
        self.db.record_decision("r","DISABLE","a",self.tick+1,op_id="hide")
        self.assertFalse(self.ask("昨天我去了几次星渡湾？").proof_ids)
        self.assertEqual(self.inv["inventory_state"],"Unresolved")

    def test_conflict_and_pre_window_history(self):
        self.put("p","任务号 PV-17，4月1日我计划参加茶会。")
        self.put("r","任务号 PV-17，我把茶会改到5月5日。")
        self.put("e","任务号 PV-17，5月5日我参加了茶会。")
        self.ask("2033年5月我参加了几次茶会？")
        self.assertEqual(self.inv["instances"][0]["trajectory"],["planned","rescheduled","completed"])
        self.assertEqual(self.inv["bounds"],[1,1])
        self.put("c","任务号 PV-17，我取消了茶会。")
        self.ask("2033年5月我参加了几次茶会？")
        self.assertEqual(self.inv["instances"][0]["state"],"conflict")
        self.assertEqual(self.inv["inventory_state"],"Unresolved")

    def test_ordinal_is_one_event(self):
        self.put("one","昨天是我第五次去星渡湾。")
        self.ask()
        self.assertEqual(self.inv["bounds"],[1,1])
        self.assertTrue(self.inv["reported_totals"])

    def test_nonassertions_and_named_agents(self):
        for i,prefix in enumerate(("他","小莫","朋友阿雪","如果我","听说我","我梦见我","开玩笑，我","我没","我可能")):
            self.put(str(i),prefix+"去了星渡湾。")
        self.put("q","我去了星渡湾吗？")
        self.assertFalse(self.ask().proof_ids)
        self.assertEqual(self.inv["resolution"],"EMPTY")

    def test_domains(self):
        for i,(verb,obj) in enumerate((("维修","水泵工单"),("签到","陶艺课程"),("交接","库房货物"),
                                      ("浇","水仙花"),("拍摄","星空照片"),("练习","长跑"),
                                      ("参加","志愿服务"),("练习","小提琴"),("完成","门诊预约"))):
            with self.subTest(obj=obj):
                self.put(str(i),f"今天我{verb}了{obj}。")
                cue=self.ask(f"我{verb}了几次{obj}？")
                self.assertEqual(cue.proof_ids,(str(i),))
                self.assertEqual(self.inv["inventory_state"],"ExactCount")

    def test_budget_frontier(self):
        self.put("long","任务号 AB-100，我参加了"+"蓝"*160+"展。")
        for i in range(8):
            self.put(str(i),f"任务号 RT-{200+i}，5月{i+1}日我参加了虹展。")
        prev=0
        for budget in (0,32,64,100,140,256,599,600,601,1000,1500):
            cue=self.ask("我参加了几场展？",byte_budget=budget)
            self.assertLessEqual(len(cue.text.encode()),budget)
            self.assertEqual(self.inv["verified_bounds"],[9,9])
            self.assertEqual(self.inv["bounds"][0],len(cue.proof_ids))
            self.assertGreaterEqual(len(cue.proof_ids),prev)
            prev=len(cue.proof_ids)
            if 64<=budget<=256:
                self.assertTrue(prev)
                self.assertNotIn("long",cue.proof_ids)
            if self.inv["clipped"]:
                self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")
                self.assertEqual(self.inv["inventory_state"],"LowerBound" if prev else "Unresolved")
            for i in range(8):
                self.assertEqual(f"RT-{200+i}，5月{i+1}日我参加了虹展" in cue.text,str(i) in cue.proof_ids)
        self.assertEqual(prev,9)

    def test_source_vectors_and_online_open_activity(self):
        enc=Encoder()
        for i in range(28):
            self.put(str(i),"我打了羽毛球。")
        self.db.sync_index("r",enc)
        enc.calls.clear()
        self.ask("我锻炼完成了几次？",embedder=enc,online_query_only=True)
        self.assertEqual(len(enc.calls),1)
        self.assertEqual(len(enc.calls[0]),1)
        self.assertEqual(self.trace["inventory_vector_states"],{"AVAILABLE":28})
        self.assertEqual(len(self.inv["nominations"]),28)


    def test_dimension_projections(self):
        self.put("a","我交接了样品，类型为仪器。")
        self.put("b","我交接了资料，类型为文件。")
        self.ask("我交接了几种物品？")
        self.assertEqual(self.inv["projection_bounds"],{"types":[2,2]})
        for i,s in enumerate(("我原定参加茶会。","茶会改到5月2日。","茶会改到5月3日。","茶会改到5月3日。")):
            self.put(str(i),s)
        self.ask("茶会前后改期几次？")
        self.assertEqual(self.inv["projection_bounds"],{"revisions":[2,2]})
        self.assertFalse(self.ask("我参加了几次茶会？").proof_ids)

    def test_calendar_and_legacy_entry(self):
        from persona_memory.ledger.disclosure import ReadFrame
        from persona_memory.ledger.inventory import CompletedOccurrenceView, _inventory_raw
        from persona_memory.ledger.span_recall import count_cue, occurrences
        self.put("early","昨天我去了星渡湾。")
        self.put("late","今天我去了星渡湾。")
        cue=StageManager(self.db).prepare_recall("r","两次去星渡湾相差几天？",self.tick,self.tick,
                                               session_id="s",**OPEN)
        self.assertIn("相差 1 天",cue.text)
        self.assertEqual(set(cue.proof_ids),{"early","late"})
        direct=self.ask()
        with self.db._transaction() as db:
            frame=ReadFrame(db,"r",self.tick,self.tick,session_id="s",**OPEN)
            groups=list(_inventory_raw(frame,()))
            records=occurrences(frame,groups,groups[:1],QUERY)
            self.assertEqual(len(records),2)
            self.assertTrue(all(isinstance(x,CompletedOccurrenceView) for x in records))
            cue=count_cue(frame,QUERY,groups,groups[:1],(),600,False)
            self.assertEqual((direct.proof_ids,direct.text),(cue.proof_ids,cue.text))

    def test_same_day_sessions_and_external_identity(self):
        self.put("first","昨天上午我去了星渡湾。")
        self.put("last","昨天下午我去了星渡湾。")
        self.ask()
        self.assertEqual(self.inv["bounds"],[2,2])
        for i in range(2):
            self.put("ticket"+str(i),f"凭证号 RP-{i+101}，昨天我参加了座谈会。")
        self.ask("我参加了几次座谈会？")
        self.assertEqual(self.inv["bounds"],[2,2])

    def test_ordinal_resolves_unique_place_with_both_sources(self):
        self.put("a","前天我去了星渡湾。")
        self.put("b","昨天是我第五次去那里。")
        cue=self.ask("昨天我去了几次星渡湾？")
        self.assertEqual(self.inv["bounds"],[1,1])
        self.assertEqual(set(cue.proof_ids),{"a","b"})
        self.assertIn("第五次",cue.text)
        self.assertIn("星渡湾",cue.text)

    def test_alternatives_for_one_place_and_prefix_control(self):
        self.put("long","昨天我去了星渡湾，"+"路上很安静"*22+"。")
        self.put("short","今天我去了星渡湾。")
        self.put("short2","今天我去了灯塔岛。")
        q="我去过几个不同地点？"
        with patch.object(core,"DEFAULT_POLICY",replace(core.DEFAULT_POLICY,optimize=False)):
            self.assertFalse(self.ask(q,byte_budget=100).proof_ids)
        self.assertEqual(set(self.ask(q,byte_budget=100).proof_ids),{"short","short2"})
        self.assertEqual(self.inv["bounds"],[2,2])
        self.assertEqual(self.inv["inventory_state"],"LowerBound")

    def test_identical_surface_partial_vectors(self):
        enc=Encoder()
        self.put("indexed","今天我去了星渡湾。")
        self.db.sync_index("r",enc)
        self.put("pending","今天我去了星渡湾。")
        enc.calls.clear()
        self.ask(embedder=enc,online_query_only=True)
        self.assertEqual(self.trace["inventory_vector_states"],{"AVAILABLE":1,"MISSING":1})
        self.assertIsNone(self.inv["nominations"][1]["cosine"])
        self.assertEqual(self.inv["inventory_state"],"LowerBound")
        self.assertEqual(enc.calls,[[QUERY]])

    def test_vector_provenance_and_degradation(self):
        self.put("a","昨天我去了星渡湾。")
        enc=Encoder()
        self.db.sync_index("r",enc)
        with self.db.ledger_index.connection(write=True) as con:
            con.execute("UPDATE span_vectors SET text_hash='superseded'")
        self.ask(embedder=enc,online_query_only=True)
        self.assertEqual(self.trace["inventory_vector_states"],{"STALE":1})
        self.assertEqual(self.inv["inventory_state"],"LowerBound")
        self.ask(embedder=enc,model_space="another-space",online_query_only=True)
        self.assertEqual(self.trace["inventory_vector_states"],{"MODEL_MISMATCH":1})

    def test_early_proof_revocation_and_state_overwrite(self):
        enc=Encoder()
        self.put("a","今天我去了星渡湾。")
        self.put("b","我的书架是浅木色。")
        self.db.sync_index("r",enc)
        self.put("c","我的书架改成蓝色。")
        with self.db.ledger_index.connection() as conn:
            self.assertFalse(conn.execute("SELECT 1 FROM indexed_spans WHERE turn_id='b'").fetchall())
        self.db.record_decision("r","DISABLE","a",self.tick+1,op_id="disable")
        cue=self.ask(embedder=enc,online_query_only=True)
        self.assertEqual((cue.proof_ids,cue.evidence_status),((),"NO_CONFIRMED_RECORD"))
        self.assertEqual(self.inv["inventory_state"],"Unresolved")

    def test_clear_is_role_scoped(self):
        enc=Encoder()
        for role in ("r","other"):
            self.db.ingest_span(role,RawSpanInput("a","s","今天我去了星渡湾。",self.tick,"a"),**OPEN)
            self.db.sync_index(role,enc)
        self.db.record_decision("r","DISABLE","a",self.tick+1,op_id="disable")
        with self.db.ledger_index.connection() as conn:
            for table in ("indexed_spans","span_vectors","span_fts","span_sessions"):
                self.assertEqual([x[0] for x in conn.execute("SELECT role FROM "+table)],["other"])

    def test_revocation_at_pack_discards_private_trace(self):
        from persona_memory.ledger import inventory
        original=inventory.deliver
        phases=[]
        def revoke(*args,**kwargs):
            if not phases:
                self.assertFalse(self.db.store._db.in_transaction)
                self.assertFalse(self.db.ledger_index.in_transaction())
                self.db.record_decision("r","DISABLE","vanished",self.tick+1,op_id="revoke")
                phases.append("withdrawn")
            return original(*args,**kwargs)
        self.put("vanished","今天我去了星渡湾。")
        enc=Encoder()
        self.db.sync_index("r",enc)
        enc.calls.clear()
        with patch.object(inventory,"deliver",revoke):
            cue=self.ask(embedder=enc,online_query_only=True)
        self.assertEqual(phases,["withdrawn"])
        self.assertNotIn("vanished",repr((cue,self.trace)))
        self.assertEqual(enc.calls,[[QUERY]])
        self.assertEqual(self.inv["inventory_state"],"Unresolved")


    def test_locative_head_requires_a_matching_stem(self):
        self.put("a","昨天我探访了青川保护区。")
        self.put("b","今天我探访了临江保护区。")
        self.put("c","今天我探访了东港开发区。")
        cue=self.ask("我到访了几处保护点？")
        self.assertEqual(set(cue.proof_ids),{"a","b"})
        self.assertEqual(self.inv["bounds"],[2,2])
