"""W1 public entry points, using synthetic conversations and isolated SQLite files."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from persona_memory.app.service import Service
from persona_memory.ledger import ClaimInput, EventAtomInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.barrier import load_authorized_atoms
from persona_memory.ledger.rpc import dispatch

AT = 2_000_000_000
PUBLIC = "bystander_present"


def claim(text):
    return ClaimInput(quote=text, value_text=text, value_key=text, entity_key=text, modality="state",
                      predicate_class="unclassified", value_type="item", claim_kind="user_assertion",
                      polarity="affirm", epistemic="asserted", stance="literal")


class ParagraphTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "synthetic.sqlite"
        self.open_store()
        self.clock = AT

    def open_store(self):
        self.ledger = LedgerStore(self.path)
        self.addCleanup(self.ledger.close)

    def put(self, key, text, *events, session="one", speaker="user"):
        self.clock += 10
        return self.ledger.ingest_span("r", RawSpanInput(key, session, text, self.clock, key, speaker), events,audience_context="private",local_judgment="ok")

    def exits(self, audience, text, session="one", speaker="user"):
        options = dict(session_id=session, audience_context=audience)
        args = ("r", text, self.clock, self.clock)
        stage = StageManager(self.ledger)
        embed = Mock(side_effect=AssertionError("restricted provider call"))
        for cue in (stage.prepare(*args, **options),
                    stage.prepare_recall(*args, embedder=embed, force_recall=True, **{"audience_context":"private","local_judgment":"ok",**options})):
            self.assertEqual((cue.mode, cue.text, cue.proof_ids, cue.hot_tail), ("COMPLY_SILENT", "", (), ()))
        embed.assert_not_called()
        args = ("r", session, self.clock, text)
        self.assertEqual(self.ledger.extraction_messages(*args, audience_context=audience, speaker=speaker), [])
        self.assertEqual(self.ledger.extraction_request(*args, audience_context=audience, speaker=speaker)["messages"], [])

    def recent(self, session="one", audience="private"):
        return [r["turn_id"] for r in self.ledger.governed_recent_context(
            "r", session, self.clock, audience_context=audience, max_turns=16, byte_budget=600)]

    def test_interjection_continuations_all_exits_and_restart(self):
        self.put("start", "替我保密，针轴样品放在底层。")
        self.put("reply", "我记下了那个抽屉。", speaker="assistant")
        self.put("next", "还有两份在顶层。")
        for restart in (False, True):
            if restart:
                self.ledger.close()
                self.open_store()
            self.assertEqual(self.ledger.store._db.execute("PRAGMA user_version").fetchone()[0], 13)
            for audience in (PUBLIC, "public", "", None, 42):
                with self.subTest(audience=audience, restart=restart):
                    self.exits(audience, "具体数量还需要核对。")
                    self.exits(audience, "我听到了。", speaker="assistant")
                    self.assertEqual(self.recent(audience=audience), [])
            self.assertEqual(self.recent(audience="private"), [])

    def test_pivot_back_reference_and_session_reset(self):
        self.put("start", "乌墨瓷珠，请保密。")
        self.put("other", "我每天练习速写。", session="two")
        self.assertEqual(self.recent("two"), ["other"])
        self.exits("private", "还记得乌墨瓷珠吗？", "two")
        self.put("pivot", "换个话题，我想试试攀岩。")
        self.put("open", "周末场馆人少。")
        self.put("ref", "我又数了一遍乌墨瓷珠。")
        self.put("echo", "我也记得。", speaker="assistant")
        self.assertEqual(self.recent(), [])
        messages = self.ledger.extraction_messages("r", "one", self.clock, "明天什么时候出发？",
                                                   audience_context=PUBLIC)
        self.assertEqual(messages, [])
        self.assertNotIn("乌墨瓷珠", repr(messages))

    def test_tombstone_and_disable_opening(self):
        self.put("start", "纸轮藏在箱底，请保密。")
        self.put("reply", "知道了。", speaker="assistant")
        self.put("next", "标签是淡褐色。")
        for action in ("DISABLE", "TOMBSTONE_DELETE"):
            self.clock += 10
            self.ledger.record_decision("r", action, "start", self.clock, op_id=action)
            self.exits(PUBLIC, "你记得是什么颜色吗？")
            self.assertEqual(self.recent(), [])
        self.ledger.close()
        self.open_store()
        self.exits(None, "还需要重新贴标。")

    def test_legacy_source_and_external_reference(self):
        self.ledger.ingest_external_span("r", RawSpanInput("ext","one","手册摘录",AT,"ext","external","external_web"),audience_context="private",local_judgment="ok")
        self.put("start", "请保密。")
        text = "试件周一到货"
        self.put("old", text, EventAtomInput(0,len(text),text,"state","arrival","part",text,AT,AT,
                                            external_ref_span_id="ext"))
        self.assertIsNone(self.ledger.read_external_ref("r","old.0",self.clock,self.clock,audience_context="private",local_judgment="ok"))
        for audience in (None, PUBLIC):
            opts = dict(audience_context=audience, session_id="one")
            with self.ledger._transaction() as db:
                self.assertFalse(load_authorized_atoms(db,"r",self.clock,**{"audience_context":"private","local_judgment":"ok",**opts}))
            self.assertIsNone(self.ledger.lookup_span_pointers("r","old",self.clock,self.clock,**{"audience_context":"private","local_judgment":"ok",**opts}).full_text)
            self.assertFalse(self.ledger.read_snapshot("r",self.clock,self.clock,**{"audience_context":"private","local_judgment":"ok",**opts}).directory)
            self.assertIsNone(self.ledger.read_external_ref("r","old.0",self.clock,self.clock,**{"audience_context":"private","local_judgment":"ok",**opts}))

    def test_silent_scope_precision_and_local_correction(self):
        self.put("hobby", "我用废纸练习折船。")
        self.ledger.record_decision("r","SILENT_SCOPE","policy",self.clock,op_id="silence",
                                    scope_rule={"v":2,"predicate_class":"health"})
        old, other, prose = "绳长两米。", "环扣是铜的。", "工具均已归还。"
        self.put("mixed", old+other+prose, claim(old),claim(other))
        self.clock += 10
        self.ledger.record_decision("r","CORRECTION","mixed",self.clock,op_id="fix",target_event_id="mixed.0")
        material = repr(self.ledger.governed_recent_context("r","one",self.clock,audience_context="private"))
        for visible in ("折船",other,prose):
            self.assertIn(visible,material)
        self.assertNotIn(old,material)

    def test_rpc_graph_and_cue_audience_intersection(self):
        text = "冷柜贴着紫色圆标。"
        self.put("start", text+"请保密。", claim(text))
        c = dict(role_id="r", session_id="one", at=datetime.fromtimestamp(self.clock,timezone.utc).isoformat())
        embed = Mock(side_effect=AssertionError("provider received private material"))
        self.ledger.store.embedder = embed
        def rpc(method, ctx, payload):
            return dispatch(self.ledger.store, "ledger."+method, {**c, **ctx}, payload)
        self.assertFalse(rpc("star_graph", {}, {})["nodes"])
        for ctx, payload in (({"audience_context":"group"},{}), ({},{"audience_context":None}),
                             ({"audience_context":""},{"audience_context":"private"}),
                             ({"audience_context":"private"},{"audience_context":PUBLIC})):
            graph = rpc("star_graph", ctx, payload)
            self.assertFalse(graph["nodes"] or graph["links"])
            for mode in ("standard", "hybrid"):
                cue = rpc("prepare_cue", ctx, dict(payload,text="你还记得数量吗？",recall_mode=mode))
                self.assertEqual((cue["mode"],cue["text"],cue["proof_ids"],cue["hot_tail"]),
                                 ("COMPLY_SILENT","",(),()))
        embed.assert_not_called()

    def test_service_keeps_context_audience(self):
        self.put("start", "请保密。")
        with Service(self.path, self.path.parent / "roles") as service:
            result = service.handle(dict(type="request", contract="1.0", request_id="boundary",
                method="ledger.prepare_cue", context=dict(role_id="r",session_id="one",origin="main",
                audience_context=None,turn_id="q"), payload=dict(text="这批次是哪天的？",
                audience_context="private",valid_at=self.clock,recorded_at=self.clock)))
        self.assertTrue(result["ok"],result)
        self.assertEqual(result["result"]["mode"], "COMPLY_SILENT")

    def test_raw_only_rule_applies_to_legacy_source_and_reference(self):
        text = "板材到货"
        self.ledger.ingest_external_span("r",RawSpanInput("web","one","目录摘录",AT,"web","external","external_web"),audience_context="private",local_judgment="ok")
        self.put("v1",text,EventAtomInput(0,len(text),text,"state","delivery","material",text,AT,AT,
                                          external_ref_span_id="web"))
        self.clock += 10
        self.ledger.record_decision("r","SILENT_SCOPE","v1",self.clock,op_id="scope",
                                    scope_rule={"v":2,"audience_context":PUBLIC})
        with self.ledger._transaction() as db:
            self.assertFalse(load_authorized_atoms(db,"r",self.clock,audience_context="public"))
        self.assertIsNone(self.ledger.lookup_span_pointers("r","v1",self.clock,self.clock,audience_context=None).full_text)
        self.assertIsNone(self.ledger.read_external_ref("r","v1.0",self.clock,self.clock,audience_context=""))
        self.assertFalse(self.ledger.read_snapshot("r",self.clock,self.clock,audience_context=PUBLIC).facts)

    def test_targeted_grant_and_revocation(self):
        self.put("start", "请保密。")
        self.put("first", "蓝纸用于做草图。")
        self.put("second", "边缘留两指宽。")
        self.clock += 10
        self.ledger.record_decision("r","SILENT_SCOPE","first",self.clock,op_id="unseal",
                                    scope_rule={"v":2,"op":"audience_unseal","audience_context":"private"})
        from persona_memory.ledger.disclosure import ReadFrame, _LOCAL_AUDIT
        def audit():
            with self.ledger._transaction() as db:
                frame=ReadFrame(db,"r",self.clock,self.clock,audience_context="private",_access=_LOCAL_AUDIT)
                return [s.turn_id for s in frame.authorized_spans()]
        self.assertEqual(self.recent(), [])
        self.assertEqual(audit(), ["first"])
        decision = self.ledger.governance_log("r")[-1]["decision_id"]
        self.clock += 10
        self.ledger.revoke_decision("r",decision,self.clock,op_id="withdraw")
        self.assertEqual(audit(), [])
        self.assertEqual(self.recent(), [])

    def test_host_boundary_survives_reopen(self):
        self.put("start", "请保密。")
        self.clock += 10
        span = RawSpanInput("pivot","one","午休时学了个舞步。",self.clock,"pivot")
        self.assertTrue(self.ledger.extraction_messages("r","one",self.clock,span.full_text,
                                                       audience_context="private",paragraph_boundary=True))
        self.ledger.ingest_span("r",span,paragraph_boundary=True,audience_context="private",local_judgment="ok")
        self.ledger.close()
        self.open_store()
        self.put("follow", "这个节拍比昨天快。")
        self.assertEqual(self.recent(), ["pivot","follow"])

    def test_no_context_in_recall_silent(self):
        self.put("unrelated","今天练了十分钟描线。")
        cue = StageManager(self.ledger).prepare_recall("r","晚安。",self.clock,self.clock,session_id="one",audience_context="private",local_judgment="ok")
        self.assertEqual((cue.mode,cue.text,cue.hot_tail),("RECALL_SILENT","",()))

    def test_self_contained_question_reads_open_memory_without_leaking_private_segment(self):
        public = "2033-05-07弹了十二遍音阶。"
        self.put("open", public)
        self.put("secret", "2033-05-17吹了一首横笛小曲。请保密。")
        self.put("reply", "我记下了曲谱编号。", speaker="assistant")
        self.put("continued", "另有两张排练手稿。")
        question = "2033年5月，我的器乐活动完成了几次？"
        encode = Mock(side_effect=lambda batch: [[1., 0.]] * len(batch))
        stage = StageManager(self.ledger)
        self.exits("private", question)
        options = dict(session_id="one", audience_context="private", paragraph_boundary=True)
        cue = stage.prepare_recall("r", question, self.clock, self.clock, embedder=encode, **{"audience_context":"private","local_judgment":"ok",**options})
        self.assertEqual(cue.proof_ids, ("open",))
        encode.assert_called_once()
        self.assertEqual(encode.call_args.args[0][1:], [public])
        self.assertEqual(self.recent(), [])
        for word in ("横笛", "曲谱编号", "排练手稿"):
            self.assertNotIn(word, repr((cue, encode.call_args)))
        self.assertNotEqual(stage.prepare("r", question, self.clock, self.clock, **options).mode, "COMPLY_SILENT")
        args = ("r", "one", self.clock, question)
        self.assertEqual(self.ledger.extraction_messages(*args, audience_context=PUBLIC), [])
        self.assertEqual(self.ledger.extraction_request(*args, audience_context=PUBLIC)["messages"], [])
        for followup in ("你记得那个编号吗？", "具体怎么放的？", "具体怎么安排？", "后来呢？"):
            with self.subTest(followup=followup):
                self.exits(PUBLIC, followup)

    def test_generic_scaffolding_does_not_cross_session_block(self):
        self.put("secret", "我打算明天整理乌墨瓷珠，请保密。")
        self.put("continued", "我希望每天上午练习打磨。")
        self.put("ordinary", "我打算明天去市场买苹果。", session="two")
        self.put("habit", "我希望每天上午去公园散步。", session="two")
        self.assertEqual(self.recent("two"), ["ordinary", "habit"])
        self.exits("private", "还记得乌墨瓷珠吗？", "two")
