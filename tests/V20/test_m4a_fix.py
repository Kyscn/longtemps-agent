"""Synthetic boundaries for offline extraction, disclosure, ranking and source expansion."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from persona_memory.ledger import Evidence, LedgerStore, RawSpanInput, StageManager, parse_extraction_payload
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.hybrid_recall import Group, _groups, _render
from persona_memory.ledger.lexicon import offsets
from test_m2_stage_manager_and_spec import claim
from test_m4a_extractor_and_recall import entry, wire


class RecallRepair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = LedgerStore(Path(tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        self.stage = StageManager(self.ledger)
        self.tick = 100

    def put(self, turn, *events, text=None, speaker="user", at=None):
        self.tick = at if at is not None else self.tick + 1
        src = RawSpanInput(turn, "one", text or " ".join(e.quote for e in events), self.tick, "op-" + turn, speaker)
        ids = self.ledger.ingest_span("r", src, events, enqueue_async=False,audience_context="private",local_judgment="ok")
        self.assertEqual(len(ids), len(events))
        return ids

    def ask(self, text, **options):
        return self.stage.prepare_recall("r", text, self.tick + 100, self.tick + 100, session_id="one",
                                         force_recall=True, **{"audience_context":"private","local_judgment":"ok",**options})

    def test_unique_repeated_overlapping_and_question_anchors(self):
        q = "蓝色缎带"
        item = entry(q, q, left_anchor="顺手多填了很长的一整句")
        self.assertEqual(len(parse_extraction_payload(wire(item), span_text="拿起"+q+"。").claims), 1)
        self.assertEqual(offsets("旧"+q+"，新"+q,q,"新"), (7,11))
        self.assertIsNone(offsets("旧"+q+"，新"+q,q,"错"))
        self.assertIsNone(offsets("aaaa","aa"))
        self.assertIsNone(offsets("aaaa","aa","a"))
        self.assertEqual(offsets("aaaa","aa","aa"),(2,4))
        self.assertIsNone(offsets("到了？","到了？","冗余"))
        self.assertEqual(offsets("到了？","到了？","冗余",allow_question=True),(0,3))

    def test_flat_and_set_members_are_independent(self):
        for i in range(13):
            place = f"village-{i:02}"
            hobby = f"craft-{i:02}"
            self.put("visit"+str(i),claim("I visited "+place+".", place,"travel_trip","place",
                                           modality="occurred",entity_key="visits",count_unit=place))
            self.put("craft"+str(i),claim("I practice "+hobby+".",hobby,"routine_hobby","activity",
                                          modality="preference",entity_key="crafts"))
        with self.ledger._transaction() as db:
            frame = ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok")
            groups = list(_groups(frame,False))
            self.assertEqual(len(groups),26)
            self.assertTrue(all(len(g.events)==1 for g in groups))
        for name, expected in (("village-09","visit9.0"),("craft-05","craft5.0")):
            cue = self.ask("What did I say about "+name+"?",max_groups=1)
            self.assertEqual(cue.proof_ids,(expected,))
        count = self.ask("How many visits did I make?",slot_key="trip.visit",lang="en",max_groups=1)
        self.assertIn("13",count.text)
        self.assertEqual(len(count.proof_ids),13)

    def test_conditional_set_member_and_exclusive_slot(self):
        for turn, condition in (("a","工作日"),("b","周末")):
            self.put(turn,claim(condition+"我用刻针","刻针","routine_hobby","activity",modality="preference",
                                entity_key=turn,scope_key="workday" if turn=="a" else "weekend"))
            self.put(turn+"x",claim(condition+"我住钟楼","钟楼",entity_key="residence"))
        self.put("c",claim("我使用丝网","丝网","routine_hobby","activity",modality="preference",entity_key="a"))
        with self.ledger._transaction() as db:
            gs=list(_groups(ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok"),False))
        self.assertEqual(sorted((g.mode,len(g.events)) for g in gs),[("composite",2),("composite",2),("fact",1)])

    def test_benign_siblings_keep_proof_and_safe_neighbor(self):
        fact=claim("I indexed the folio.","folio","work","activity",modality="occurred")
        maybe=replace(fact,quote="Perhaps a second folio exists.",epistemic="uncertain")
        joke=replace(fact,quote="The index sings opera.",value_key="opera",value_text="opera",stance="non_literal")
        self.put("folio",fact,maybe,joke,text=" ".join((fact.quote,maybe.quote,joke.quote,"The tab bears a hexagonal stamp.")))
        with self.ledger._transaction() as db:
            f=ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok")
            self.assertFalse(f.hidden.get("folio"))
            self.assertEqual([(e.event_id,e.quote) for e in f.current()],[("folio.0",fact.quote)])
            self.assertIsNone(f.pointers("folio",f.current()).full_text)
        cue=self.ask("What did I index?",max_groups=1,allow_zoom=True,lang="en")
        self.assertEqual(cue.proof_ids,("folio.0",))
        self.assertEqual(cue.zoom_used,1)
        self.assertGreater(cue.extra_bytes,0)
        self.assertIn("hexagonal stamp",cue.text)
        self.assertNotIn("second folio",cue.text)
        self.assertNotIn("opera",cue.text)

    def test_embedded_fiction_stays_out_of_wide_quotes_and_embeddings(self):
        real = "I sorted the ribbons."
        fiction = "In the play the loom whispers."
        wide = claim(real+" "+fiction,"ribbons","work","activity",modality="occurred")
        story = claim(fiction,"loom","work","other",stance="fiction")
        self.put("wide",wide,story,text=real+" "+fiction+" The labels are octagonal.")
        seen=[]
        def vectors(texts):
            seen.extend(texts)
            return [[1.,0.] for _ in texts]
        cue=self.ask("Which ribbons did I sort?",allow_zoom=True,embedder=vectors)
        self.assertEqual(cue.proof_ids,("wide.0",))
        self.assertIn(real,cue.text)
        self.assertIn("octagonal",cue.text)
        self.assertNotIn("loom",cue.text+" ".join(seen))
        with self.ledger._transaction() as db:
            e,=ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok").current()
            self.assertEqual(wide.quote[e.char_start:e.char_end],e.quote)

    def test_private_siblings_mask_the_quote_and_block_zoom(self):
        for action,turn in (("DISABLE","wax"),("SILENT_SCOPE","ink")):
            with self.subTest(action=action):
                label=turn+" tablet"
                fact=claim("I catalogued the "+label+".",label,"work","activity",modality="occurred")
                secret=claim("The envelope bore a cipher.","cipher","finance_admin","other",modality="occurred")
                self.put(turn,fact,secret,text=fact.quote+" "+secret.quote+" The lining was scarlet.")
                opts=dict(scope_rule={"v":2,"op":"entity_turn"}) if action=="SILENT_SCOPE" else {}
                self.ledger.record_decision("r",action,turn,self.tick+1,target_event_id=turn+".1",op_id="mask-"+turn,**opts)
                with self.ledger._transaction() as db:
                    f=ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok")
                    self.assertTrue(f.hidden.get(turn))
                    self.assertFalse(f.zoom_candidates([e for e in f.current() if e.turn_id==turn]))
                cue=self.ask("What did I catalogue on the "+label+"?",max_groups=1,allow_zoom=True)
                self.assertNotIn(turn+".1",cue.proof_ids)
                for term in ("cipher","scarlet",fact.quote):self.assertNotIn(term,cue.text)

    def test_auxiliary_labels_in_both_languages_and_truth_isolation(self):
        items=[
            ("p",claim("I plan to try etching.","etching","education","activity",modality="plan"),
             "关于 etching 的安排？","What is my etching plan?","[计划/未确认]","[Plan/Unconfirmed]"),
            ("c",claim("I promise to sort the vellum.","vellum","assistant_directive","activity",modality="commitment"),
             "vellum 有何约定？","What did I promise about vellum?","[约定/承诺]","[Commitment]"),
            ("u",claim("Maybe the frame is pewter.","pewter","work","other",epistemic="uncertain"),
             "pewter 是什么？","What did I say about pewter?","[未确定/随口一提]","[Uncertain/Tentative]"),
            ("n",claim("I avoid anise.","anise","diet","food",modality="preference",polarity="negate"),
             "有没有提过 anise？","Do I avoid anise?","[否定/忌口]","[Negation/Avoidance]"),
            ("a",claim("Try joining the lino workshop.","lino","education","activity",modality="plan",claim_kind="assistant_utterance"),
             "你推荐的 lino 是什么？","What did you suggest about lino?","[助手曾提议，用户未确认]","[Assistant suggestion, unconfirmed by user]"),
        ]
        for turn,item,*_ in items:self.put(turn,item,speaker="assistant" if turn=="a" else "user")
        with self.ledger._transaction() as db:
            f=ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok")
            self.assertFalse(f.current())
            self.assertFalse(f.timeline("diet.pref").current)
            self.assertFalse(any(p.mode=="single" for ps in f._parts.values() for p in ps))
        for turn,item,zh,en,zh_tag,en_tag in items:
            for lang,q,tag in (("zh",zh,zh_tag),("en",en,en_tag)):
                with self.subTest(turn=turn,lang=lang):
                    cue=self.ask(q,lang=lang,max_groups=1)
                    self.assertEqual(cue.proof_ids,(turn+".0",))
                    self.assertTrue(cue.text.startswith(tag),cue.text)
        self.assertNotIn("a.0",self.ask("What do I remember about lino?").proof_ids)
        self.assertNotIn("a.0",self.ask("What did I recommend about lino?").proof_ids)
        self.assertFalse(self.ask("我吃什么？").proof_ids)
        self.assertFalse(self.ask("How many workshops did I attend?").proof_ids)

    def test_cancelled_uncertain_and_old_negatives(self):
        p=claim("I plan an intaglio session.","intaglio","education","activity",modality="plan")
        old,=self.put("first",p)
        tentative,=self.put("tentative",replace(p,epistemic="uncertain"))
        self.put("survives",replace(p,quote="I plan a mezzotint session.",value_text="mezzotint",value_key="mezzotint"))
        self.put("cancel",replace(p,quote="I cancelled the intaglio session.",evidence=(
            Evidence(old,"cancels"),Evidence(tentative,"cancels"))))
        neg=claim("我不吃榛果","榛果","diet","food",modality="preference",polarity="negate")
        self.put("unsure",replace(neg,epistemic="uncertain"))
        self.assertFalse(self.ask("我的饮食是什么？").proof_ids)
        self.assertIn("unsure.0",self.ask("我忌口榛果吗？").proof_ids)
        self.put("new",replace(neg,quote="我现在吃榛果",polarity="affirm",update_intent="update"))
        with self.ledger._transaction() as db:
            f=ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok")
            self.assertEqual([e.event_id for e in f.current(soft="plan")],["survives.0"])
            self.assertFalse(f.soft_uncertain() or f.negative_evidence())
        self.assertNotIn("unsure.0",self.ask("我还忌口榛果吗？").proof_ids)

    def test_named_negative_object_and_generic_question(self):
        negative=claim("在院子里我受不了芥籽的味道。","辛辣味道","diet","food",
                       modality="preference",polarity="negate",value_key="flavour",entity_key="seasoning")
        self.put("season",negative)
        self.assertTrue(self.ask("芥籽怎么样？").text.startswith("[否定/忌口]"))
        self.assertFalse(self.ask("我吃什么？").proof_ids)
        self.assertFalse(self.ask("院子里有什么？").proof_ids)

    def test_count_uses_canonical_slot_across_predicate_wording(self):
        event=claim("I visited the rostrum.","rostrum","travel_trip","place",modality="occurred",count_unit="v1",predicate="excursion")
        self.put("excursion",event)
        self.put("outing",replace(event,quote="I visited the pier.",value_key="pier",value_text="pier",
                                  entity_key="pier",count_unit="v2",predicate="outing"))
        cue=self.ask("How many visits did I make?",slot_key="trip.visit",lang="en")
        self.assertEqual(set(cue.proof_ids),{"excursion.0","outing.0"})
        self.assertIn("count: 2",cue.text)
        self.assertEqual(self.ask("How many visits to the pier?",lang="en").proof_ids,("outing.0",))

    def test_unsupported_sources_remain_invisible_even_to_vector_and_zoom(self):
        base=claim("Try the alabaster mold.","alabaster","work","activity",modality="plan")
        disallowed=[]
        for i,(stance,epistemic) in enumerate((("fiction","asserted"),("non_literal","asserted"),
                                               ("literal","hypothetical"),("literal","reported"))):
            turn="story"+str(i)
            disallowed.extend(self.put(turn,replace(base,stance=stance,epistemic=epistemic)))
        self.put("assistant",replace(base,claim_kind="assistant_utterance",epistemic="reported"),speaker="assistant")
        health=claim("My sister has a pollen allergy.","pollen","health","condition",subject="kin:sister",slot_owner="kin:sister")
        self.put("kin",health)
        self.put("kin-a",replace(health,claim_kind="assistant_utterance"),speaker="assistant")
        for domain in ("external_web","tool_output"):
            src=RawSpanInput(domain,"one","A zircon clasp.",self.tick+1,"op-"+domain,"external",domain)
            self.ledger.ingest_external_span("r",src,audience_context="private",local_judgment="ok")
        seen=[]
        def vectors(texts):
            seen.extend(texts)
            return [[1,0] for _ in texts]
        cue=self.ask("What did you suggest?",allow_zoom=True,embedder=vectors)
        self.assertFalse(cue.proof_ids)
        self.assertEqual(cue.zoom_used,0)
        self.assertFalse(seen)
        for word in ("alabaster","pollen","zircon"):self.assertNotIn(word,cue.text)

    def test_calendar_ranking_event_record_dates_and_synthetic_clock(self):
        stamp=lambda y,m,d: int(datetime(y,m,d,12,tzinfo=timezone.utc).timestamp())
        first=stamp(2023,3,11)
        self.put("old",claim("I sealed a parcel.","parcel","work","activity",modality="occurred",valid_from=first,time_precision="exact"),at=stamp(2023,3,19))
        self.put("recent",claim("I signed a receipt.","receipt","work","activity",modality="occurred"),at=stamp(2024,3,19))
        for text in ("3月11日","3月11号","03-11","Mar 11","2023-03-19"):
            cue=self.ask("What happened "+text+"?",max_groups=1,lang="en")
            self.assertEqual(cue.proof_ids,("old.0",))
            self.assertIn("Event 2023-03-11",cue.text)
            self.assertIn("Recorded 2023-03-19",cue.text)
        for query in ("2024-03-19？","March 19, 2024?"):
            self.assertEqual(self.ask(query,max_groups=1).proof_ids,("recent.0",))
        self.assertFalse(self.ask("04-11?",max_groups=1).proof_ids)
        e=claim("我住在横桥","横桥")
        self.put("real",e,at=stamp(2024,4,1))
        self.put("mask",replace(e,quote="我搬到岚谷",value_key="岚谷",value_text="岚谷",valid_to=stamp(2024,4,9)),
                 at=stamp(2024,4,5))
        self.ledger.record_decision("r","DISABLE","mask",self.tick+1,op_id="mask-date")
        cue=self.stage.prepare_recall("r","我以前住哪？",stamp(2024,4,11),stamp(2024,4,12),session_id="one",slot_key="residence.primary",allow_zoom=True,audience_context="private",local_judgment="ok")
        for term in ("岚谷","2024-04-05","2024-04-09"):self.assertNotIn(term,cue.text)
        self.assertIn("2024-04-01",cue.text)

    def test_mixed_count_bucket_and_empty_renderer(self):
        self.put("state",claim("I work with ceramics.","ceramics","work","activity"))
        self.put("fired",claim("I fired ceramics.","ceramics","work","activity",modality="occurred",count_unit="kiln"))
        with self.ledger._transaction() as db:
            by_id={e.event_id:e for e in ReadFrame(db,"r",999,999,audience_context="private",local_judgment="ok").current()}
        mixed=Group((by_id["state.0"],by_id["fired.0"]),"fact")
        with patch("persona_memory.ledger.hybrid_recall._groups",return_value=[mixed]):
            cue=self.ask("How many times did I fire ceramics?",lang="en")
        self.assertIn("Documented count: 1",cue.text)
        self.assertNotIn("1970",cue.text)
        self.assertEqual(cue.proof_ids,("fired.0",))
        self.assertEqual(_render(Group((),"count"),False,True),("",""))

    def test_sentence_zoom_uses_one_batch_one_turn_and_hard_budget(self):
        fact=claim("I labelled the drawer.","drawer","work","activity",modality="occurred")
        self.put("drawer",fact,text="I labelled the drawer. The latch bears a compass rose. The wood is pale.")
        base=self.ask("What marks were on my drawer latch?",lang="en")
        self.assertEqual((base.zoom_used,base.extra_bytes),(0,0))
        with patch.object(ReadFrame,"zoom_contexts",autospec=True,side_effect=ReadFrame.zoom_contexts) as batch:
            zoom=self.ask("What marks were on my drawer latch?",lang="en",allow_zoom=True)
        self.assertEqual((batch.call_count,zoom.zoom_used),(1,1))
        self.assertIn("compass rose",zoom.text)
        self.assertEqual(zoom.extra_bytes,len(zoom.text.encode())-len(base.text.encode()))
        tiny=self.ask("What marks were on my drawer latch?",lang="en",allow_zoom=True,byte_budget=len(base.text.encode()))
        self.assertEqual((tiny.zoom_used,tiny.extra_bytes),(0,0))
        self.assertLessEqual(len(zoom.text.encode()),600)
        self.assertNotIn("1970",zoom.text)

    def test_abstention_and_auxiliary_semantics(self):
        self.put("plan",claim("I plan to visit a foundry.","foundry","travel_trip","place",modality="plan"))
        query="Where did I visit?"
        self.assertFalse(self.ask(query).proof_ids)
        self.assertFalse(self.ask(query,embedder=lambda texts:[[1.,0.]]+[[0.,1.]]*(len(texts)-1)).proof_ids)
        self.assertFalse(self.ask("What is the glider registration number?",
                         embedder=lambda texts:[[1.,0.]]*len(texts)).proof_ids)
        solid=self.ask("Where would I like to go next?",embedder=lambda texts:[[1.,0.]]*len(texts),lang="en")
        self.assertTrue(solid.text.startswith("[Plan/Unconfirmed]"))

    def test_implicit_prohibition_filters_auxiliary_material_and_zoom(self):
        directive=claim("别提青铜铃","青铜铃","assistant_directive","activity",predicate="仪式")
        self.put("rule",directive)
        self.put("soft",claim("我打算去看青铜铃。","青铜铃","travel_trip","place",modality="plan"))
        self.put("safe",claim("我整理了卷轴。","卷轴","work","activity",modality="occurred"),
                 text="我整理了卷轴。标签上另有青铜铃三个字。卷轴上写着两行签名。")
        seen=[]
        def vectors(texts):
            seen.extend(texts)
            return [[1,0] for _ in texts]
        cue=self.ask("我整理的卷轴有哪些细节？",allow_zoom=True,embedder=vectors,max_groups=1)
        self.assertEqual(cue.proof_ids,("safe.0",))
        self.assertNotIn("青铜铃",cue.text+" ".join(seen))
        self.assertIn("两行签名",cue.text)
        self.assertLessEqual(len(cue.text.encode()),600)
