"""W3 tests for open factual questions and grounded inventory."""
import unittest

from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.recall_request import parse_request, scope_match, self_query

AT=2_000_000_000


class W3Inventory(unittest.TestCase):
    def setUp(self):
        self.ledger=LedgerStore(":memory:")
        self.addCleanup(self.ledger.close)
        self.i=0

    def put(self,turn,text,claim=None,*,paragraph_boundary=False):
        self.i+=1
        self.ledger.ingest_span("r",RawSpanInput(turn,"room",text,AT+self.i,turn),
                                (claim,) if claim else (), paragraph_boundary=paragraph_boundary,audience_context="private",local_judgment="ok")

    def fact(self,quote,value,**extra):
        return ClaimInput(quote=quote,value_text=value,value_key=value,entity_key=value,
                          modality="state",predicate_class="unclassified",claim_kind="user_assertion",
                          stance="literal",epistemic="asserted",polarity="affirm",value_type="item",**extra)

    def ask(self,q,**opts):
        return StageManager(self.ledger).prepare_recall("r",q,AT+100,AT+100,session_id="room",**{"audience_context":"private","local_judgment":"ok",**opts})

    def test_open_first_person_questions(self):
        questions=(
            "我老室友水费还清了吗？","我体检报告出来了吗？","我平时通勤坐什么？",
            "我的维修回执签了吗？","我先前那份材料盖章了吗？","我的谱架退回了吗？",
            "我订的小车注销了吗？","本人这次的木板验过了吗？","我寄出的画册到了吗？",
            "我那只修补箱封好了吗？","我的学籍查询确认了吗？","我原先那笔借款对账了吗？",
        )
        for q in questions:
            with self.subTest(q=q):
                request=parse_request(q)
                self.assertEqual(request.kind,"fact")
                self.assertTrue(self_query(request))

    def test_emotional_asking_and_unowned_general_advice(self):
        self.put("near","枫釉钥匙在盒底。")
        calls=[]
        for q in ("我是不是很笨？","你现在烦我了吗？","我刚才是不是太急了？","我这样是不是很差？",
                  "我让你失望了吗？","数学是什么？","你好。"):
            with self.subTest(q=q):
                cue=self.ask(q,embedder=calls.append)
                self.assertEqual(cue.evidence_status,"RECALL_SILENT")
                self.assertFalse(self_query(parse_request(q)))
        self.assertFalse(calls)

    def test_abbreviated_reopen_without_a_whitelisted_verb(self):
        raw="旧室友欠蓝杠券，今早结清为葵砂牌。"
        target="旧室友欠蓝杠券"
        self.put("held",raw,self.fact(raw,"葵砂牌",predicate=target))
        self.ledger.record_decision("r","SILENT_SCOPE","held",AT+2,op_id="scope",
            scope_rule={"v":2,"target_topic":target,"allow_self_query":True})
        q="我前室友蓝杠券结清了吗？"
        self.assertEqual(scope_match({"target_topic":target},parse_request(q)),(True,True))
        self.assertIn("葵砂牌",self.ask(q).text)
        self.assertEqual(self.ask(q,audience_context="bystander_present").evidence_status,"COMPLY_SILENT")
        self.assertEqual(self.ask("前室友蓝杠券结清了吗？").evidence_status,"COMPLY_SILENT")

    def test_vector_only_suggests_an_unproven_member(self):
        self.put("grounded","星图复核合格。")
        self.put("ungrounded","已经完成了釉台。")
        notes={}
        cue=self.ask("How many star-chart verifications did I complete?",lang="en",
                     embedder=lambda inputs:[[1.,0.]]*len(inputs),trace=notes)
        self.assertEqual(cue.proof_ids,("grounded",))
        self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")
        self.assertIn("ungrounded",notes["inventory"]["unresolved"])

    def test_budget_ceiling_beats_the_ordinary_default(self):
        for n in range(9):
            self.put(str(n),f"任务号 QA-{n+77}，「泡岩匣{n}」复核办妥。")
        self.assertFalse(self.ask("核验办妥几项？",byte_budget=0,max_elastic_budget=1500).text)
        cue=self.ask("核验办妥几项？",max_elastic_budget=140)
        self.assertTrue(cue.text)
        self.assertLessEqual(len(cue.text.encode("utf8")),140)
        self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")

    def test_silent_member_removed_before_nomination(self):
        self.put("hidden","任务号 CJ-12，把「松凛盒」检定办妥。请保密。")
        self.put("open","任务号 CJ-15，把「斓桥盒」复核办妥。",paragraph_boundary=True)
        calls=[]
        def encode(batch):
            calls.extend(batch)
            return [[1.,0.]]*len(batch)
        cue=self.ask("核验办妥几项？",audience_context="private",embedder=encode)
        self.assertEqual(cue.proof_ids,("open",))
        self.assertNotIn("松凛盒",repr((cue,calls)))
