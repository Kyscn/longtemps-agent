"""W3.2 collection, companionship and quantity boundaries at the recall entry point."""
import unittest

from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.recall_request import parse_request, self_query

AT = 2_000_000_000


class StructuralRecall(unittest.TestCase):
    def setUp(self):
        self.store = LedgerStore(":memory:")
        self.addCleanup(self.store.close)
        self.calls = []
        self.trace = {}
        self.clock = AT

    def put(self, key, text, *modalities, boundary=False):
        self.clock += 1
        claims = tuple(ClaimInput(predicate="备忘", quote=text, value_text=text, entity_key=key,
                                  value_key=key, modality=m, claim_kind="user_assertion",
                                  polarity="affirm", epistemic="asserted", stance="literal",
                                  value_type="item", predicate_class="unclassified") for m in modalities)
        self.store.ingest_span("r", RawSpanInput(key, "s", text, self.clock, key), claims,paragraph_boundary=boundary,audience_context="private",local_judgment="ok")

    def recall(self, query, audience="private"):
        def encode(batch):
            self.calls.append(list(batch))
            return [[1., 0.] for _ in batch]
        return StageManager(self.store).prepare_recall("r", query, self.clock+1, self.clock+1,
                  session_id="s", audience_context=audience, embedder=encode, trace=self.trace)

    def test_split_counts_need_both_verb_and_object(self):
        self.put("ball", "2033-05-04去球馆打了羽毛球。")
        self.put("exhibit", "2033-05-05看了张木版画展。")
        self.put("buy", "2033-05-07买了新球。")
        self.put("film", "2033-05-09看了场电影。")
        self.put("about", "2033-05-11看了讲木刻展的专题片。")
        self.put("court", "2033-05-12打了个电话预订球场。")
        for q, expected in (("打了几次球", ("ball",)), ("看过多少场电影", ("film",)),
                            ("看了几次展", ("exhibit",)), ("看了多少展", ("exhibit",)),
                            ("打了几球", ("ball",)), ("逛了几次街", ()), ("做了几次", ())):
            with self.subTest(q=q):
                cue = self.recall("2033年5月，我"+q+"？")
                self.assertEqual(cue.proof_ids, expected)
                self.assertEqual(self.trace["inventory"]["bounds"], [len(expected)]*2)
                if not expected:
                    self.assertEqual(cue.evidence_status, "NO_CONFIRMED_RECORD")

    def test_explicit_whole_window(self):
        self.put("a", "2033-05-04我打了羽毛球。")
        self.put("b", "2033-05-05我看了场电影。")
        self.put("c", "2033-06-05我看了场电影。")
        for q in ("盘点我2033年5月所有已完成事项", "列出2033年5月全部日程"):
            self.assertEqual(set(self.recall(q).proof_ids), {"a", "b"})

    def test_unknown_activity_and_private_inputs(self):
        self.put("ball", "2033-05-04去球馆打了羽毛球。")
        self.put("hidden", "2033-05-05在场馆打了壁球。请保密。")
        for i, prefix in enumerate(("如果", "打算", "听说", "没", "取消")):
            self.put(str(i), "2033-05-06"+prefix+"去球馆打了网球。",boundary=i==0)
        cue = self.recall("2033年5月，我锻炼完成了几次？")
        self.assertEqual(cue.proof_ids, ("ball",))
        self.assertTrue(self.calls)
        self.assertNotIn("壁球", str(self.calls))
        self.assertNotIn("网球", str(self.calls))
        self.assertNotIn("hidden", self.trace["inventory"]["authorized_scan"])

    def test_support_structure_ignores_unseen_adjectives(self):
        self.put("fact", "我打了壁球。")
        for q in ("我是不是太容易内耗了？", "你觉得我这人是不是挺无趣的？", "我今天一点都不想动，是不是太懒了？",
                  "天啊，我怎么老是搞砸事情呢？", "如果明天大家都不喜欢我的方案，我该怎么面对？",
                  "我刚刚是不是太冲动了？", "好想找个人靠一靠，你愿意听我唠叨吗？", "你是不是觉得我很奇怪？",
                  "我这样算不算很失败啊？", "要是以后都没人理解我了可咋整？"):
            with self.subTest(q=q):
                request = parse_request(q)
                self.assertEqual(request.kind, "companion")
                self.assertFalse(self_query(request))
                self.assertEqual(self.recall(q).evidence_status, "RECALL_SILENT")
        self.assertFalse(self.calls)

    def test_open_factual_questions_remain_self_queries(self):
        for q in ("我老室友水费还清了吗？", "我体检报告出来了吗？", "我平时通勤坐什么？",
                  "我上次寄给妈妈的包裹签收了吗？", "我把备用钥匙放哪儿了？", "我去年办的健身卡什么时候到期？",
                  "我今天好委屈，顺便问一下我上周体检的血常规指标是多少？", "我有点焦虑，我之前预约的牙医到底是周几？"):
            with self.subTest(q=q):
                request = parse_request(q)
                self.assertNotEqual(request.kind, "companion")
                self.assertTrue(self_query(request))

    def test_object_witness_beats_shared_verb(self):
        self.put("order", "昨天退了三个订单，因为尺码偏小。", "state")
        q = "我一共退了几个包裹？"
        self.assertFalse(self.recall(q).proof_ids)
        self.put("parcel", "上个月退了五个包裹。")
        self.assertEqual(self.recall(q).proof_ids, ("parcel",))

    def test_modalities_and_price(self):
        self.put("shoe", "我买了两双跑鞋，花了一千两百元。")
        cue = self.recall("我一共买了几双跑鞋？花了多少钱？")
        self.assertIn("两双跑鞋", cue.text)
        self.assertIn("一千两百元", cue.text)
        self.put("other", "我买了四双布鞋。")
        self.assertFalse(self.recall("我一共买了几双布鞋？花了多少钱？").proof_ids)

    def test_no_state_proof_for_nonfactual_or_completion_query(self):
        for i, modifier in enumerate(("如果", "计划", "据说", "取消", "没有")):
            self.put(str(i), modifier+"调拨了四个音箱。")
        self.assertFalse(self.recall("我一共调拨了几个音箱？").proof_ids)
        self.put("speaker", "仓库调拨了四个音箱。", "state")
        self.assertFalse(self.recall("我一共完成了几个音箱？").proof_ids)

    def test_shared_classifiers_require_both_amount_and_price(self):
        from persona_memory.ledger.span_recall import _field_hits, _required_fields
        for unit in "双 副 盒 箱 组 棵 株 颗 辆 架 栋 间 碗 杯 盘 块 片 根 扇 对 斤 公斤 克 包 套 批 单 台 张 卷 条 把 支 枚 份 册 本 只 件 个".split():
            with self.subTest(unit=unit):
                req = parse_request(f"我一共买了几{unit}样品？价位是多少？")
                self.assertEqual(_required_fields(req)[0], {"price","quantity"})
                self.assertEqual(_field_hits({"quantity"},f"五{unit}样品"), {"quantity"})

    def test_zero_single_multiple_claims_confirm_same_amount(self):
        for i, modes in enumerate(((), ("state",), ("state","state"))):
            noun = ("铜扣","银簪","陶片")[i]
            self.put(str(i),f"库房调拨了四个{noun}。",*modes)
            cue = self.recall(f"我一共调拨了几个{noun}？")
            self.assertEqual(cue.evidence_status, "EVIDENCE_PRESENT")
            self.assertIn(f"四个{noun}",cue.text)
            self.assertEqual({s.split(".")[0] for s in cue.proof_ids},{str(i)})

    def test_emotional_prefix_reopens_only_named_private_record(self):
        target="旧室友欠风纹券"
        text=target+"，今早结清为桑纹珠。"
        claim=ClaimInput(predicate=target,quote=text,value_text="桑纹珠",value_key="桑纹珠",
                         entity_key="桑纹珠",modality="state",claim_kind="user_assertion",
                         polarity="affirm",epistemic="asserted",stance="literal",value_type="item",
                         predicate_class="unclassified")
        self.store.ingest_span("r",RawSpanInput("held","s",text,AT,"held"),(claim,),audience_context="private",local_judgment="ok")
        self.store.record_decision("r","SILENT_SCOPE","held",AT+1,op_id="govern",
                     scope_rule={"v":2,"target_topic":target,"allow_self_query":True})
        self.clock=AT+2
        query="我今天好委屈，我前室友风纹券结清了吗？"
        self.assertIn("桑纹珠",self.recall(query,"private").text)
        self.assertEqual(self.recall(query,"bystander_present").evidence_status,"COMPLY_SILENT")

