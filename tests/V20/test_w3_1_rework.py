"""Regressions from the W3 hard review, exercised through the normal read path."""

import unittest

from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.queries import local_date
from persona_memory.ledger.recall_request import parse_request, self_query


AT = 2_000_000_000


class W31Rework(unittest.TestCase):
    def setUp(self):
        self.ledger = LedgerStore(":memory:")
        self.addCleanup(self.ledger.close)
        self.turn = 0

    def put(self, key, raw, *, modality=None, predicate="普通记录"):
        self.turn += 1
        claims = () if modality is None else (ClaimInput(
            predicate=predicate, quote=raw, value_text=raw, value_key=key, entity_key=key,
            modality=modality, predicate_class="unclassified", claim_kind="user_assertion",
            stance="literal", epistemic="asserted", polarity="affirm", value_type="item",
        ),)
        self.ledger.ingest_span("r", RawSpanInput(key, "s", raw, AT+self.turn, key), claims,audience_context="private",local_judgment="ok")

    def recall(self, text, **kwargs):
        return StageManager(self.ledger).prepare_recall("r", text, AT+100, AT+100, session_id="s", **{"audience_context":"private","local_judgment":"ok",**kwargs})

    def test_state_quantity_and_cause(self):
        self.put("refund", "昨天整理退货，一共退了3个订单，因为尺码偏小。", modality="state", predicate="退单")
        self.put("shelf", "书架上一共有18本推理小说。")
        self.put("furniture", "家里一共买了7把椅子。")
        self.put("pets", "家里一共养了2只猫，叫团子和糯米。", modality="state", predicate="养猫")
        for query, expected, proof in (
            ("我一共退了几个订单？原因是什么？", ("3个订单", "因为尺码偏小"), "refund.0"),
            ("我家里一共养了几个宠物？", ("2只猫",), "pets.0"),
            ("我书架上一共有几本推理小说？", ("18本推理小说",), "shelf"),
        ):
            with self.subTest(query=query):
                self.assertIsNone(parse_request(query).inventory)
                cue = self.recall(query)
                self.assertIn(proof, cue.proof_ids)
                for witness in expected:
                    self.assertIn(witness, cue.text)

    def test_empty_inventory_does_not_tally_a_state_or_a_plan(self):
        self.put("state", "我手头有9次排练的资料。", modality="state")
        self.put("plan", "打算参加排练。", modality="plan")
        cue = self.recall("我实际完成了几次排练？")
        self.assertFalse(cue.proof_ids)
        self.assertNotIn("9次", cue.text)

    def test_ambiguous_object_count_falls_back_to_a_direct_state_witness(self):
        self.put("speakers", "仓库调拨了4个音箱。", modality="state", predicate="调拨音箱")
        trace = {}
        cue = self.recall("我一共调拨了几个音箱？", trace=trace)
        self.assertEqual(trace["inventory"]["bounds"], [0, 0])
        self.assertIn("4个音箱", cue.text)
        self.assertEqual(cue.proof_ids, ("speakers.0",))
        cue = self.recall("我一共完成了几个音箱？")
        self.assertFalse(cue.proof_ids)

    def test_companionship_never_opens_recall(self):
        self.put("tempting", "我这次考试是周四。")
        calls = []
        for query in (
            "你是不是早就嫌我烦了？", "我今天好累，你陪我聊聊好吗？", "我最近是不是太黏人了？",
            "我有点睡不着，你在干嘛？", "我觉得自己什么都干不好，是不是太蠢了？",
            "如果我这次考砸了怎么办？", "我心情不太好，能安静听我说会儿话吗？",
            "我现在脑子一团乱，你说我该先干嘛？", "我刚才话是不是说重了？", "你不会突然不理我吧？",
            "今天有点怕黑，你能陪我坐一会吗？", "我是不是又显得太矫情了？",
            "你以后会不会开始讨厌我呀？", "万一我明天把场面弄僵了怎么办？",
            "我现在心慌得厉害，你觉得我该先做什么？", "咱们随便说说话，好吗？",
            "我会不会显得太小题大做了？", "你现在是不是不想理我？",
            "我今天没精神，要不要先歇会儿？", "能不能抱抱我呀？",
        ):
            with self.subTest(query=query):
                request = parse_request(query)
                self.assertEqual(request.kind, "companion")
                self.assertFalse(self_query(request))
                self.assertEqual(self.recall(query, embedder=calls.append).evidence_status, "RECALL_SILENT")
        self.assertFalse(calls)

    def test_disclosing_a_feeling_can_still_request_a_fact(self):
        request = parse_request("我今天好累，能告诉我上次的维修验收是什么时候吗？")
        self.assertEqual(request.kind, "fact")
        self.assertTrue(self_query(request))

    def test_english_word_boundaries(self):
        for query, kind, inventory in (
            ("Did I finish my report?", "fact", None),
            ("How many days between my first and second trip?", "fact", None),
            ("List all completed items", "count", "completed"),
            ("How many times did I reschedule my checkup?", "count", "revisions"),
            ("Which items were completed and which were cancelled?", "count", "outcomes"),
        ):
            with self.subTest(query=query):
                request = parse_request(query)
                self.assertEqual((request.kind, request.inventory), (kind, inventory))
        self.assertTrue(self_query(parse_request("Did I finish my report?")))

    def test_past_raw_candidates_omit_negation_hypothesis_report_and_plan(self):
        self.put("art", "2033-05-01去美术馆看了版画展")
        self.put("history", "2033-05-08去博物馆看了青铜展")
        self.put("negated", "2033-05-10没看了那组壁画展。")
        self.put("hypothesis", "2033-05-11如果我看了雕塑展就给你打电话。")
        self.put("reported", "2033-05-12听说同事看了建筑展。")
        self.put("planned", "2033-05-13打算去展厅看油画展。")
        self.put("wrong_month", "2033-06-08去博物馆看了古画展。")
        self.put("question", "2033-05-20那场展我看了吗？")
        calls = []
        def encode(batch):
            calls.extend(batch)
            return [[1.0, 0.0]] * len(batch)
        trace = {}
        cue = self.recall("2033年5月，我观展完成了几次？", embedder=encode, trace=trace)
        self.assertEqual(set(cue.proof_ids), {"art", "history"})
        self.assertEqual(trace["inventory"]["bounds"], [2, 2])
        self.assertEqual(len(calls), 3)
        self.assertIn("版画展", calls[1])
        self.assertIn("青铜展", calls[2])

    def test_typed_predicate_proves_outcomes(self):
        month = local_date(AT).month
        for key, utterance in (("ran", "慢跑五公里"), ("cancelled", "游泳取消")):
            self.put(key, f"2033-{month:02d}-01{utterance}", modality="occurred", predicate="锻炼")
        trace = {}
        cue = self.recall("我这个月锻炼完成了哪些、取消了哪些？", trace=trace)
        self.assertEqual(set(cue.proof_ids), {"ran.0", "cancelled.0"})
        self.assertEqual(trace["inventory"]["field_coverage"], {"completed": 1, "cancelled": 1})

    def test_short_past_object_and_unconfirmed_cancellation(self):
        self.put("read", "2033-05-14读了书。")
        self.put("proposal", "2033-05-16计划取消读书。")
        self.put("denial", "2033-05-19没有取消读书。")
        trace = {}
        cue = self.recall("2033年5月读书完成了哪些、取消了哪些？", trace=trace,
                          embedder=lambda batch: [[1.0,0.0]] * len(batch))
        self.assertEqual(cue.proof_ids, ("read",))
        self.assertEqual(trace["inventory"]["field_coverage"], {"completed": 1, "cancelled": 0})

    def test_daily_nomination_embeds_only_corroborated_visible_candidates(self):
        self.put("real", "2033-05-07弹了十二遍音阶。")
        self.put("irrelevant", "2033-05-03看了四十页传记。")
        self.put("protected", "2033-05-17吹了一首横笛小曲。请保密。")
        batches = []
        def encode(batch):
            batches.append(batch)
            return [[1.0, 0.0]] * len(batch)
        cue = self.recall("2033年5月，我的器乐活动完成了几次？",
                          embedder=encode, audience_context="private", paragraph_boundary=True)
        self.assertEqual(cue.proof_ids, ("real",))
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0][1:], ["2033-05-07弹了十二遍音阶。"])
