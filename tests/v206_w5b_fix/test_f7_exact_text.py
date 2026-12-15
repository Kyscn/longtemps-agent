import unittest
import test_f5_general_fixes as f
from persona_memory.ledger.recall_request import parse_request, plan_recall
from persona_memory.ledger.relations import semantic_fields


class Exact(unittest.TestCase):
    db=f.Witness.db
    ask=f.Witness.ask
    question="我之前给指南针起的名字是哪几个字？"

    def test_object_and_bounded_delivery(self):
        core="我的指南针叫「朝夕」。"
        cue=self.ask(self.db(core+"周末柜台不营业。","我之前给指南书起的名字叫「微光」。"),self.question)
        self.assertEqual(cue.proof_ids,("0",))
        self.assertIn(core,cue.text)
        self.assertNotIn("柜台",cue.text)
        self.assertNotIn("微光",cue.text)

    def test_uncertain(self):
        for lines in [("我给指南书取名为「疏影」。",),("指南针旁边是《朝夕》。",),
                      ("指南针叫「晨曦」。","指南针叫「落日」。"),
                      ("我拿出指南针，口琴叫「朝夕」。",),
                      ("假如指南针叫「朝夕」。",)]:
            with self.subTest(lines=lines):
                self.assertFalse(self.ask(self.db(*lines),self.question).proof_ids)

    def test_quote(self):
        restricted=self.ask(self.db("我特别喜欢石榴。"),"我之前说喜欢石榴的原话是什么？")
        self.assertFalse(restricted.proof_ids)
        line="我在盒子旁发现了新卡片。卡片背面还有几行字。"
        db=self.db(line)
        def enc(batch):
            return [[1.,0.] for _ in batch]
        db.sync_index("r",enc,model_space="quote")
        cue=self.ask(db,"关于发现新卡片的原话是什么？",embedder=enc,model_space="quote",online_query_only=True)
        self.assertIn(line,cue.text)

    def test_focus(self):
        ops=plan_recall("搭棚和收摊各在几点，收摊在哪儿？").operations
        self.assertEqual([op.projection for op in ops],["FIELD","PLACE"])
        demands=(("搭棚","time"),("收摊","time"),("收摊","place"))
        for line,votes in [("我在草场搭棚。",(.61,.95)),("我在草场架起棚子。",(.9,.61)),
                           ("我在草场活动。",(.8,.8)),("我在草场活动。",(.1,.54)),
                           ("上午三点我忙完了，在草场等。",(.1,.9))]:
            self.assertFalse(semantic_fields(line,demands,dict(zip(("搭棚","收摊"),votes))))

    def test_quantity_with_separate_cause(self):
        self.assertIsNone(parse_request("我一共退了几个订单？原因是什么？").inventory)

    def test_implicit_frequency_keeps_local_fields(self):
        for question,projection in (("上课在哪儿？","PLACE"),("上课是几点？","FIELD")):
            with self.subTest(question=question):
                count,lookup=plan_recall("我练了多少琴？"+question).operations
                self.assertEqual((count.operation,count.dimension),("COUNT","completed"))
                self.assertEqual((lookup.operation,lookup.projection),("LOOKUP",projection))
