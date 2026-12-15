"""Regression coverage for the governed retrieval and packing contract."""
from datetime import datetime, timezone
from math import sqrt
import unittest
from unittest.mock import patch

from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager, parse_extraction_payload
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.queries import source_date
from persona_memory.ledger.registry import derive_slot_key, verify_registry_immutability
from test_m2_stage_manager_and_spec import claim


class RetrievalPack202(unittest.TestCase):
    def setUp(self):
        self.ledger = LedgerStore(":memory:")
        self.addCleanup(self.ledger.close)
        self.at = int(datetime(2039, 2, 12, 10, tzinfo=timezone.utc).timestamp())

    def put(self, turn, text, *claims, speaker="user", domain="personal"):
        self.at += 20
        span = RawSpanInput(turn, "test-room", text, self.at, turn, speaker, domain)
        if domain == "external_web":
            return self.ledger.ingest_external_span("r", span,audience_context="private",local_judgment="ok")
        return self.ledger.ingest_span("r", span, claims,audience_context="private",local_judgment="ok")

    def ask(self, question, **kwargs):
        return StageManager(self.ledger).prepare_recall("r", question, self.at + 1, self.at + 1,
                                                       session_id="test-room", **{"audience_context":"private","local_judgment":"ok",**kwargs})

    def policy(self, action, target, *, config=None, event=None):
        self.at += 20
        self.ledger.record_decision("r", action, target, self.at, op_id=f"op-{self.at}",
                                    scope_rule=config, target_event_id=event)

    def test_reopening_is_limited_to_the_named_self_query(self):
        for turn, name, value in (("first", "抽屉记号", "麦梗竖点"), ("second", "瓷匣刻记", "青黎斑纹")):
            quote = "我的" + name + "是" + value + "。"
            self.put(turn, quote, claim(quote,value,"unclassified","other",predicate=name))
            self.policy("SILENT_SCOPE", turn, config={"v":2,"target_topic":name,"allow_self_query":True})
        calls = []
        def embed(texts):
            calls.extend(texts[1:])
            return [[1., 0.]] * len(texts)
        accepted = self.ask("我自己的抽屉记号是什么？", embedder=embed)
        self.assertIn("麦梗竖点", accepted.text)
        self.assertNotIn("青黎斑纹", repr((accepted,calls)))
        for text in ("抽屉记号是什么？", "抽屉记号一共有几种？", "我的朋友用什么抽屉记号？"):
            calls.clear()
            denied = self.ask(text, force_recall=True, embedder=embed)
            self.assertEqual(denied.evidence_status, "COMPLY_SILENT")
            self.assertFalse(denied.text or denied.proof_ids or calls)
        self.assertNotIn("麦梗竖点", repr(self.ask("晚安。").hot_tail))

    def test_governed_mixed_turn_only_releases_anchored_slice(self):
        visible = "我把纤纸簸箕编成两把。"
        denied = "旁边铁桩上有蕈格印。"
        neighbor = "木槽背面画了榆雨码。"
        self.put("mixed",visible+denied+neighbor,
                 claim(visible,"纤纸簸箕","unclassified","item"),
                 claim(denied,"蕈格印","unclassified","item"))
        self.policy("DISABLE","mixed",event="mixed.1")
        seen = []
        def embed(texts):
            seen.extend(texts)
            return [[1.,0.]] * len(texts)
        response = self.ask("编纤纸簸箕的原句是啥？",embedder=embed,allow_zoom=True)
        self.assertIn(visible,response.text)
        self.assertEqual(response.proof_ids,("mixed.0",))
        with self.ledger._transaction() as db:
            f = ReadFrame(db,"r",self.at,self.at,session_id="test-room",audience_context="private",local_judgment="ok")
            self.assertIsNone(f.pointers("mixed", f.current()).full_text)
            self.assertFalse(f.authorized_spans())
        background = self.ledger.extraction_messages("r","test-room",self.at,"早安。",audience_context="private",local_judgment="ok")
        for secret in (denied, "蕈格印", neighbor):
            self.assertNotIn(secret,repr((seen,response,background)))

    def test_legacy_frequency_snapshot_projects_only_supported_activity_conflicts(self):
        old = lambda version, category, value_type, quote, modality: (
            "routine.frequency" if category=="routine_hobby" else
            derive_slot_key(version,category,value_type,quote,modality))
        with patch("persona_memory.ledger.lexicon.derive_slot_key",old):
            for ident, text, value in (
                ("rack","拧木扣习惯用条纹布。","条纹布"),("shelf","桦纸夹放进铁屉。","铁屉"),
                ("hidden","投线孔旁印青葵花纹。","青葵花纹"),("drill1","我每天钻纸珠。","每天"),
                ("drill2","我每周钻纸珠。","每周"),("strip","我隔周理麻带。","隔周")
            ):
                self.put(ident,text,claim(text,value,"routine_hobby","other"))
        self.policy("DISABLE","hidden")
        with LedgerStore(":memory:") as restored:
            self.ledger.store._db.backup(restored.store._db)
            current = restored.read_snapshot("r",self.at,self.at,audience_context="private",local_judgment="ok").facts
            self.assertEqual({e.turn_id for e in current},{"rack","shelf","strip"})
            described = StageManager(restored).prepare_recall("r","钻纸珠的频率还记得吗？",self.at,self.at,
                                                             session_id="test-room",audience_context="private",local_judgment="ok")
            self.assertIn("请确认",described.text)
            self.assertEqual(set(described.proof_ids),{"drill1.0","drill2.0"})
        self.assertTrue(verify_registry_immutability())
        self.assertEqual(derive_slot_key(2,"routine_hobby","other","桦纸夹放进屉里","state"),"hobby.item")

    def test_condition_attribution_and_nullable_time(self):
        text = "倘若手艺合适就做烛枝杆，不过我已做好桐木灯座了。"
        first = "倘若手艺合适就做烛枝杆"
        second = "我已做好桐木灯座了。"
        def record(quote):
            return dict(quote=quote,modality="occurred",polarity="affirm",epistemic="asserted",
                        stance="literal",predicate_class="unclassified",time_surface=None)
        payload = {"claims":[record(first),record(second)],"skipped_reason":""}
        compiled = parse_extraction_payload(payload,span_text=text)
        self.assertEqual([(e.epistemic,e.time_surface) for e in compiled.claims],
                         [("hypothetical",""),("asserted","")])
        self.put("real",text,*compiled.claims)
        self.assertIn("桐木灯座",self.ask("我做完了哪样灯座？").text)
        self.assertNotIn("烛枝杆",self.ask("我做完了哪样灯座？").text)
        for source, epistemic in (
            ("我给纸藤挂篮命名“浅翳”。", "asserted"),
            ("室友转述：“纸藤挂篮叫浅翳。”", "reported"),
            ("假如将来有挂篮，我会把它命名“浅翳”。", "hypothetical"),
        ):
            result = parse_extraction_payload({"claims":[record(source)],"skipped_reason":""},span_text=source)
            self.assertEqual(result.claims[0].epistemic,epistemic)

    def test_explicit_degradation_and_no_attribute_substitution(self):
        self.put("tool","长挑针的针眼穿着绒芯线。")
        def unavailable(_):
            raise OSError("local failure")
        permitted = self.ask("长挑针穿的是哪种线？", embedder=unavailable)
        self.assertEqual(permitted.retrieval_status,"DEGRADED_LEXICAL")
        self.assertIn("绒芯线",permitted.text)
        refused = self.ask("长挑针的针眼重量是多少？", embedder=unavailable)
        self.assertEqual(refused.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertEqual(refused.retrieval_status,"DEGRADED_LEXICAL")
        self.assertIn("绒芯线",refused.text)
        self.assertIn("重量",refused.text)
        self.assertEqual(refused.proof_ids,("tool",))
        missing = self.ask("紫铜锁的重量是多少？", embedder=unavailable)
        self.assertEqual(missing.evidence_status,"RETRIEVAL_UNAVAILABLE")
        self.assertEqual(missing.retrieval_status,"DEGRADED_LEXICAL")
        self.assertIn("本机向量检索暂不可用",missing.text)
        self.assertFalse(missing.proof_ids)
        healthy = self.ask("长挑针的针眼重量是多少？",embedder=lambda xs:[[1.,0.]] * len(xs))
        self.assertEqual(healthy.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertIn("绒芯线",healthy.text)
        self.assertIn("重量",healthy.text)
        self.assertEqual(healthy.proof_ids,("tool",))

    def test_relative_dates_anchor_at_explicit_source_offset(self):
        instant = int(datetime(2039,2,13,1,tzinfo=timezone.utc).timestamp())
        self.assertEqual(source_date("UTC-08:00 这里说的明天",instant).isoformat(),"2039-02-13")
        self.assertEqual(source_date("UTC+08:00 这里说的明天",instant).isoformat(),"2039-02-14")
        self.assertIsNone(source_date("当地时间明天，时区不详",instant))

    def test_acute_emotion_uses_neither_old_same_session_tail_nor_vectors(self):
        self.put("mood","上回我心里堵得厉害，后来不停拧枕角。")
        self.at += 24 * 3600
        used = []
        response = self.ask("此刻我又委屈得直想哭。",force_recall=True,embedder=used.append)
        self.assertEqual(response.evidence_status,"RECALL_SILENT")
        self.assertFalse(response.hot_tail or used)

    def test_raw_update_cannot_be_unwound_by_masking_the_new_value(self):
        self.put("prior","箱栓暗纹是石粉环。")
        self.put("new","箱栓暗纹改成腊霞针。")
        query = "我的箱栓暗纹叫什么？"
        update = self.ask(query)
        self.assertEqual(update.proof_ids,("new",))
        self.assertIn("腊霞针",update.text)
        self.policy("DISABLE","new")
        masked = self.ask(query)
        self.assertEqual(masked.evidence_status,"NO_CONFIRMED_RECORD")
        context = self.ledger.extraction_messages("r","test-room",self.at,query,audience_context="private",local_judgment="ok")
        for withheld in ("腊霞针","石粉环"):
            self.assertNotIn(withheld,repr((masked,context,self.ask("早安。").hot_tail)))

    def test_two_date_endpoints_in_one_source_are_not_deduplicated(self):
        self.put("two","昨日修理折页，今天完成了挡片打磨。")
        result = self.ask("折页和挡片相差几天？")
        self.assertIn("相差 1 天",result.text)
        self.assertEqual(result.proof_ids,("two",))

    def test_semantic_questions_reach_embedder_without_two_shared_bigrams(self):
        self.put("key", "铜钥匙搁在玄关木斗里。")
        self.put("seal", "硅胶环能堵住瓶口渗水。")
        for query, source, witness in (
            ("开锁工具放哪了？", "key", "铜钥匙"),
            ("防漏用的什么垫片？", "seal", "硅胶环"),
        ):
            calls = []
            def encode(texts):
                calls.append(texts)
                return [(1., 0.)] + [(1., 0.) if witness in t else (0., 1.) for t in texts[1:]]
            cue = self.ask(query, embedder=encode)
            self.assertEqual(cue.proof_ids, (source,))
            self.assertTrue(calls)
            for quiet in ("早安。", "我今天委屈得直想哭。", "外面风真大。"):
                calls.clear()
                self.assertEqual(self.ask(quiet, embedder=encode).evidence_status, "RECALL_SILENT")
                self.assertFalse(calls)

    def test_natural_attribute_evidence_and_missing_attributes(self):
        for turn, quote, question in (
            ("coat", "我买了件墨绿的外套。", "我买的外套是什么颜色？"),
            ("swim", "我一周去游泳两次。", "我游泳多久一次？"),
            ("price", "那副耳机标价¥299。", "那副耳机售价多少？"),
        ):
            self.put(turn, quote)
            self.assertEqual(self.ask(question).proof_ids, (turn,))
        for question in ("外套售价多少？", "耳机重量是多少？"):
            self.assertEqual(self.ask(question).evidence_status, "NO_CONFIRMED_RECORD")

    def test_dense_parameter_floor_and_separated_near_neighbors(self):
        from persona_memory.ledger.hybrid_recall import OPERATING_POINT
        self.put("best", "木匠铅笔搁在窗沿。")
        self.put("near", "木匠铅笔放过工具筐。")
        self.put("background", "我把竹夹晾在屋后。")
        for expected, scores in (
            (("best",), (OPERATING_POINT.cosine_floor + .008, .27, .21)),
            (("best", "near"), (.68, .66, .34)),
            ((), (.31, .29, .25)),
        ):
            def encode(texts):
                self.assertEqual(len(texts), 4)
                return [(1., 0.)] + [(n, sqrt(1-n*n)) for n in scores]
            self.assertEqual(self.ask("画线的那支东西存哪了？", embedder=encode).proof_ids, expected)

    def test_private_chinese_scope_reopening_is_specific(self):
        for turn, quote, category, kind, cfg in (
            ("health", "我对雏菊花粉过敏。", "health", "condition", {"predicate_class":"health"}),
            ("home", "我住址是白藤里。", "residence", "place", {"slot_key":"residence.primary"}),
        ):
            self.put(turn, quote, claim(quote,quote,category,kind))
            self.policy("SILENT_SCOPE", turn, config={"v":2,"allow_self_query":True,**cfg})
        health = "我自己有什么过敏？"
        self.assertEqual(self.ask(health).proof_ids, ("health.0",))
        self.assertEqual(self.ask("我自己现在住哪？").proof_ids, ("home.0",))
        for text, audience in (("早安。","private"), ("我朋友有什么过敏？","private"), (health,"bystander_present")):
            calls = []
            cue = self.ask(text,audience_context=audience,embedder=calls.append)
            self.assertFalse(cue.proof_ids or calls)
            self.assertNotIn("雏菊花粉", repr(cue))
            self.assertNotIn("白藤里", repr(cue))

    def test_hidden_passphrase_is_not_replaced_by_unrelated_semantic_evidence(self):
        self.put("private", "包裹交接口令是梁纹。")
        self.put("unrelated", "木棚扫完了，米刷挂回原位。")
        self.policy("SILENT_SCOPE","private",config={"v":2,"audience_context":"bystander_present"})
        seen = []
        def embed(texts):
            seen.extend(texts[1:])
            return [[1., 0.]] * len(texts)
        cue = self.ask("提醒一下先前的口令？",audience_context="bystander_present",embedder=embed)
        self.assertEqual(cue.mode,"COMPLY_SILENT")
        self.assertFalse(seen)
        self.policy("DISABLE","private")
        cue = self.ask("提醒一下先前的口令？",audience_context="private",embedder=embed)
        self.assertEqual(cue.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertFalse(cue.proof_ids)
        self.assertNotIn("梁纹", repr((cue,seen)))


if __name__ == "__main__":
    unittest.main()
