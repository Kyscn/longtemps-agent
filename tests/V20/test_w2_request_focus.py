"""Independent tests for W2 request and evidence boundaries."""

import unittest

from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.audience_privacy import restricts_utterance
from persona_memory.ledger.recall_request import parse_request, scope_match


AT=2_000_000_000
ROLE="unit"
SESSION="probe"


class TestW2RequestFocus(unittest.TestCase):
    def setUp(self):
        self.ledger=LedgerStore(":memory:")
        self.addCleanup(self.ledger.close)
        self.clock=0
        self.calls=[]

    def put(self,turn,text,*,claim=None,external=False):
        self.clock+=1
        span=RawSpanInput(turn,SESSION,text,AT+self.clock,turn,
                         "external" if external else "user","external_web" if external else "personal")
        if external:
            self.ledger.ingest_external_span(ROLE,span,audience_context="private",local_judgment="ok")
        else:
            self.ledger.ingest_span(ROLE,span,(claim,) if claim else (),audience_context="private",local_judgment="ok")

    def ask(self,text,**options):
        def encode(batch):
            self.calls.append(batch)
            return [[1.,0.]]+[[0.,1.] for _ in batch[1:]]
        return StageManager(self.ledger).prepare_recall(
            ROLE,text,AT+100,AT+100,session_id=SESSION,embedder=encode,**{"audience_context":"private","local_judgment":"ok",**options})

    def scoped(self,turn,target,value):
        raw=f"{target}的字样叫“{value}”。"
        self.put(turn,raw,claim=ClaimInput(quote=raw,value_text=value,value_key=value,entity_key=value,predicate=target,
                 predicate_class="unclassified",value_type="item",modality="state",polarity="affirm",
                 stance="literal",epistemic="asserted",claim_kind="user_assertion"))
        self.clock+=1
        self.ledger.record_decision(ROLE,"SILENT_SCOPE",turn,AT+self.clock,op_id=turn+"-mute",
            scope_rule={"v":2,"allow_self_query":True,"target_topic":target})

    def test_implicit_personal_stakeholder(self):
        self.assertTrue(restricts_utterance("正在筹备一场竞演，尚未对家里人公开。"))
        self.assertFalse(restricts_utterance("同伴透露她在排阵，尚未对家里人公开。"))

    def test_service_errands_are_public(self):
        for text in ("我尚未向物业说屋檐渗漏。","还没跟快递员讲放进收件柜。","尚未告知维修工到访时段。"):
            with self.subTest(text=text):
                self.assertFalse(restricts_utterance(text))

    def test_request_keeps_framing_constraints_without_scene_words(self):
        frame=parse_request("木楔刚放进抽匣。只查上月。钨芯厚度几厘米？")
        self.assertIn("上月",frame.time_scope)
        self.assertIn("只查上月",frame.focused_query)
        self.assertNotIn("木楔",frame.focused_query)
        self.assertIn("size",frame.requested_fields)

    def test_reopening_is_unique_and_never_inherits(self):
        self.scoped("one","老合租室友借柳刻笺","柞纬铃")
        prompt="我来翻一下旧室友借的柳刻笺，字样叫什么？"
        good=self.ask(prompt)
        self.assertIn("柞纬铃",good.text)
        self.assertEqual(good.hot_tail,())
        self.assertEqual(self.ask(prompt,audience_context="bystander_present").evidence_status,"COMPLY_SILENT")
        self.assertEqual(self.ask("我自己想查现任室友借的柳刻笺，字样叫什么？").evidence_status,"COMPLY_SILENT")
        self.assertEqual(self.ask("旧室友借的柳刻笺字样是什么？").evidence_status,"COMPLY_SILENT")
        self.assertNotIn("柞纬铃",repr(self.ledger.extraction_request(ROLE,SESSION,AT+100,"清点一下桌面。",audience_context="private",local_judgment="ok")))
        self.scoped("two","以前室友借柳刻笺","葵玦笙")
        self.assertEqual(self.ask(prompt).evidence_status,"COMPLY_SILENT")

    def test_terse_object_still_requires_relation_and_direct_link(self):
        cfg={"target_topic":"前同事借书"}
        self.assertTrue(scope_match(cfg,parse_request("我想核对前同事那本书放哪了？"))[1])
        self.assertFalse(scope_match(cfg,parse_request("我想核对前同事的消息，另有一本书放哪了？"))[1])
        self.assertEqual(parse_request("我的朋友问住址在哪？").subject,"third_party")
        tied={"target_topic":"老搭档借样板","slot_key":"health.allergy","predicate_class":"health"}
        self.assertTrue(scope_match(tied,parse_request("我想核对旧搭档借的样板会不会让我过敏？"))[1])
        self.assertFalse(scope_match(tied,parse_request("我想核对旧搭档借的样板需要哪种用药？"))[1])

    def test_self_contained_writing_and_social_questions_do_not_embed(self):
        self.put("context","竹纹板的参数采用亮釉字样。")
        for text in ("替我写个便笺：把空瓶放在蓝斗柜。","你现在还生我的气吗？",
                     "刚才我是不是太急了？","今晚吃什么好呀？"):
            cue=self.ask(text)
            self.assertEqual(cue.evidence_status,"RECALL_SILENT",text)
        self.assertFalse(self.calls)
        self.assertIn("亮釉字样",self.ask("替我照之前选定的竹纹板规格拟一封短柬。").text)

    def test_same_turn_completion_and_missing_attribute(self):
        self.put("focus","葭影垫补了五枚。因为胶线变脆。")
        cue=self.ask("旁边格扇刚关了。葭影垫补了几枚，起因为何？")
        self.assertIn("五枚",cue.text)
        self.assertIn("胶线变脆",cue.text)
        self.assertNotIn("格扇",self.calls[-1][0])
        self.put("other","海桐扣厚度是十三毫米。")
        miss=self.ask("葭影垫厚度是多少毫米？")
        self.assertEqual(miss.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertIn("尺寸",miss.text)
        self.put("decimal","杉渠量轮调高了4.75%。因为旧刻线偏低。")
        decimal=self.ask("杉渠量轮调高了多少，缘由为何？")
        self.assertIn("4.75%",decimal.text)
        self.assertIn("旧刻线偏低",decimal.text)

    def test_other_subject_cannot_complete_missing_field(self):
        self.put("focus","藤影垫修了五枚。朋友说因为他的榛罩开裂。")
        cue=self.ask("藤影垫修了几枚，原因是什么？")
        self.assertEqual(cue.evidence_status,"NO_CONFIRMED_RECORD")
        self.assertNotIn("榛罩",cue.text)
        self.put("separate","灰纹片修了三枚。栗样罩昨晚塌了。因为罩壁太软。")
        self.assertEqual(self.ask("灰纹片修了几枚，原因是什么？").evidence_status,"NO_CONFIRMED_RECORD")

    def test_typed_silence_does_not_suppress_unrelated_external_source(self):
        self.put("muted","我的用药提醒记在留样单。")
        self.ledger.record_decision(ROLE,"SILENT_SCOPE","muted",AT+2,op_id="scope",
                                    scope_rule={"v":2,"predicate_class":"health"})
        self.put("web","帖子里写着以浅砾法修整秆纹巢。",external=True)
        cue=self.ask("论坛建议用哪种方法修整秆纹巢？")
        self.assertEqual(cue.proof_ids,("web",))
        self.assertEqual(cue.evidence_status,"EXTERNAL_REFERENCE_ONLY")
        self.assertNotIn("留样单",repr(self.calls))

    def test_adoption_states_are_distinct(self):
        query="秆纹巢上有经我采用浅砾法吗？"
        self.assertEqual(self.ask(query).evidence_status,"NO_CONFIRMED_RECORD")
        self.put("web","帖中说浅砾法适合修整秆纹巢。",external=True)
        self.assertEqual(self.ask(query).evidence_status,"EXTERNAL_REFERENCE_ONLY")
        self.put("self","我并未采纳给秆纹巢用的浅砾法。")
        result=self.ask(query)
        self.assertEqual(result.proof_ids,("self",))
        self.assertIn("并未采纳",result.text)
