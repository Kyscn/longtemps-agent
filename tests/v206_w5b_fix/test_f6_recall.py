"""Offline grammar contrasts, authority snapshots and actual delivered proof closure."""
from datetime import date, timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_f5_general_fixes as fixtures
from persona_memory.ledger.disclosure import ReadFrame
from persona_memory.ledger.inventory_core import temporal_window
from persona_memory.ledger.inventory_identity import _own_assertion, _witness_scopes
from persona_memory.ledger.span_recall import _field_hits
from persona_memory.ledger.queries import local_date
from persona_memory.ledger.recall_request import plan_recall, requested_fields, focus_demands
from persona_memory.ledger.relations import place_witness, bound_fields
from persona_memory.ledger.stage_manager import _reopened

NOW = fixtures.NOW
TODAY = local_date(NOW)
RAIN = "昨天下午在河边把风筝放完时还滴着雨，倒是一直没落雨。"
DONE = "刚把样稿校完了，也没觉得累。"
OPEN = "你还记得我们以前聊过什么有趣的小事吗？"


class Recall(unittest.TestCase):
    db = fixtures.Witness.db
    ask = fixtures.Witness.ask
    check = fixtures.Witness.check

    def test_spelling_and_independent_amount(self):
        for unit in ("哪几个字","哪几字","哪几个词","什么字","哪几个数字","哪组字符","哪串字母","哪几个音节"):
            q = "我之前给照片起的名字是"+unit+"？"
            p = plan_recall(q)
            self.assertEqual(p.operations[0].projection,"EXACT_TEXT")
            self.assertEqual(p.requested_fields,requested_fields(q))
            self.assertNotIn("quantity",p.requested_fields)
            self.assertIn("quantity",plan_recall(q+"我买了几个？").requested_fields)
        for q in ("有几个字","共多少字","买了几个","有几字"):
            self.assertIn("quantity",plan_recall(q).requested_fields)
            self.assertEqual(plan_recall(q).intent.trigger,"RECALL")

    def test_exact_text_no_quantity_or_filler(self):
        cue=self.ask(self.db("我之前给照片起的名字叫「归航」。","之前的草图名字叫「年轮」。"),
                     "我之前给照片起的名字是哪几个字？",field_status=True)
        self.assertIn("归航",cue.text)
        self.assertNotIn("年轮",cue.text)
        self.assertNotIn("未确认字段",cue.text)
        self.assertEqual(cue.proof_ids,("0",))
        for q in ("《某月记录》那条，念给我听。","我上次走了多少小时？"):
            self.assertNotIn("未确认字段为数量",self.ask(self.db(DONE),q,field_status=True).text)

    def test_temporal_kinds_and_cross_year(self):
        for q in ("到今天","截至今天","截止今天","至今","到现在"):
            self.assertEqual(temporal_window(q,TODAY),("UPPER_BOUND",(date.min,TODAY)))
        self.assertEqual(temporal_window("昨天",TODAY),("POINT",(TODAY-timedelta(days=1),)*2))
        for start in ("十二月三十号","二〇二六年十二月三十日","2026年12月30日"):
            self.assertEqual(temporal_window("从"+start+"到今天",TODAY),("INTERVAL",(date(2026,12,30),TODAY)))
        self.assertEqual(temporal_window("12月28日到1月3日",date(2026,12,31))[1],
                         (date(2026,12,28),date(2027,1,3)))
        for q in ("最近两个月","这两个月","最近三周"):
            self.assertEqual(temporal_window(q,TODAY)[0],"ROLLING")
        for q in ("上月","本周"):
            self.assertEqual(temporal_window(q,TODAY)[0],"CALENDAR")
        self.assertEqual(temporal_window("《昨天到今天》",TODAY),("UNRESOLVED",None))
        for bad in ("二月三十日","2026-13-01","从2027年1月16日到今天"):
            self.assertFalse(self.ask(self.db(RAIN,DONE),bad+"我完成了哪些事情？").proof_ids)

    def test_clause_binding(self):
        for head in ("明天得准备行李，","下周要出发。","明天我要动身，"):
            p=plan_recall(head+"我去过哪些地方？")
            self.assertEqual(p.collection.time_window,())
            self.check(self.ask(self.db(RAIN),p.text),RAIN)
        p=plan_recall("上周，我到过哪些地方，参加过哪些活动？")
        self.assertEqual([op.time_window for op in p.operations],[("上周",)]*2)
        self.assertEqual(plan_recall("从昨天到今天相隔几天？").operations[0].projection,"DURATION")
        q="到今天我去过哪些地方，昨天我到过哪些地方？"
        cue=self.ask(self.db("我去了山顶。"),q)
        self.assertNotIn("0001-01-01",str(cue))
        self.assertIn("山顶",cue.text)

    def test_spoken_axis_and_full_sentences(self):
        db=self.db(RAIN,DONE)
        self.check(self.ask(db,"今天我说过完成了哪些事情？"),RAIN,DONE)
        self.check(self.ask(db,"今天我完成了哪些事情？"),DONE)
        self.check(self.ask(db,"截至今天我完成了哪些事情？"),RAIN,DONE)
        self.check(self.ask(db,"这两个月我先后都去过哪几个地方？"),RAIN)
        self.assertFalse(self.ask(db,"今天我到过哪些地方？").proof_ids)

    def test_negative_controls(self):
        lines=("下周准备把样稿校完。","假如我把样稿校完了。","梦里把样稿校完了。","小说中我把样稿校完了。",
               "昨天小明校完了。","昨天同事在河边校完了。","她说我已经校完了。","我只是快要校完了。",
               "我还没校完。","我把样稿校完了，后来取消了。","我原定去山脚但没去成。",
               "我打算取消去山脚的安排。","我校完了，其实没校完。","我正想把样稿校完。")
        for line in lines:
            with self.subTest(line=line):
                cue=self.ask(self.db(line),"到今天我完成了哪些事情")
                self.assertFalse(cue.proof_ids,cue)
        db=self.db(RAIN)
        db.record_decision("r","DISABLE","0",NOW-1,op_id="withdraw")
        self.assertFalse(self.ask(db,"我去了哪些地方？").proof_ids)

    def test_outcomes_and_operation_constraints(self):
        missed="我没去成南岸。"
        db=self.db(RAIN,missed)
        self.check(self.ask(db,"我去过哪些地方、哪些没去成"),RAIN,missed)
        self.check(self.ask(db,"我去过哪些地方？"),RAIN)
        shot="我在岸上拍过几张照片。"
        self.check(self.ask(self.db("我把照片放完了。",shot),"我拍过哪些照片"),shot)
        stage="第一阶段我换成了蓝色，倒是没觉得累。"
        self.check(self.ask(self.db(stage),"各阶段分别用了哪些材料？"),stage)
        self.assertFalse(self.ask(self.db(RAIN),"我在西河参加过哪些活动？").proof_ids)
        self.assertFalse(self.ask(self.db("我去了东岸。"),"我在西河去过哪些地方？").proof_ids)
        self.assertFalse(self.ask(self.db("刚把样稿校完了；其实没完成。"),"我完成了哪些事情？").proof_ids)
        self.assertFalse(self.ask(self.db(RAIN),"我完成了哪些「青羽」任务？").proof_ids)

    def test_vector_subset_and_no_foreground_passages(self):
        q="我去过哪些地方抄录？"
        first="赶到木桥，誊写完了。"
        noise="沿着坡道走了一圈。"
        calls=[]
        def enc(batch):
            calls.append(batch)
            return [[1.,0.] if x in (q,first) else [0.,1.] for x in batch]
        db=self.db(first,noise)
        db.sync_index("r",enc,model_space="mock")
        calls.clear()
        # Simulate one missing warm vector without changing the source epoch.
        with db.store.ledger_index.connection() as c:
            from persona_memory.ledger.index_pipeline import QueryPlan, PlanReady
            from types import SimpleNamespace
            from persona_memory.store.ledger_index import auth_epoch
            ids=[r[0] for r in c.execute("SELECT span_id FROM span_vectors")]
            self.assertEqual(len(ids),2)
            plan=QueryPlan(db,"r",enc,"mock",{},True)
            plan.discover()
            plan.epoch=auth_epoch(db.store._db,"r")
            frame=SimpleNamespace(index_db=c)
            with self.assertRaises(PlanReady):
                plan.resolve(frame,ids[:1],enc,q,{})
            plan.attempted=True
            plan.queries={q:[1.,0.]}
            vectors,_=plan.resolve(frame,ids+["missing"],enc,q,{})
            self.assertEqual(set(vectors),set(ids))
        self.check(self.ask(db,q,embedder=enc,model_space="mock",online_query_only=True),first)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.trace["passage_embed_calls"],0)

    def test_single_locative_perfective(self):
        q="我去过哪些地方誊写？"
        line="我在桥头誊写了几段。"
        self.check(self.ask(self.db(line),q),line)
        for negative in ("我在桥头誊写了一半。","我计划在桥头誊写几段。","别人说我在桥头誊写了几段。"):
            self.assertFalse(self.ask(self.db(negative),q).proof_ids)

    def test_missing_vector_does_not_veto_contrast(self):
        from persona_memory.ledger.inventory import InventoryJob
        first="赶到壁廊，拓印完了。"
        db=self.db(first,"沿着外墙走了一圈。","绕到中庭，查验完了。")
        def scores(job,pool,requested,plan,trace,*,warm_only=False):
            self.assertTrue(warm_only)
            return {i:1. if pool[i].line==first else 0. for i in requested if "中庭" not in pool[i].line}
        with patch.object(InventoryJob,"vectors",scores):
            cue=self.ask(db,"我去过哪些地方抄录？",embedder=lambda _:self.fail("unexpected encoding"),
                         model_space="mock",online_query_only=True)
        self.check(cue,first)
        self.assertEqual(self.trace["passage_embed_calls"],0)

    def test_spatial_and_clock_relations(self):
        for s in ("开放日：下午","开放日，下午","开放日。上午","安排在以前","安排在以后","安排在下午三点"):
            self.assertFalse(place_witness("",s),s)
        for s in ("在门口等候","我在左侧集合","安排在石桥","放在桥下"):
            self.assertTrue(place_witness("",s),s)
        pairs=(("甲组开门","time"),("乙组开门","time"))
        for text in ("三点甲组开门，四点乙组开门。","甲组开门三点，乙组开门四点。","三点甲组开门四点乙组开门"):
            self.assertEqual(bound_fields(text,pairs),set(pairs))
        self.assertNotEqual(bound_fields("甲组开门和乙组开门三点",pairs),set(pairs))

    def test_attributes_in_relative_descriptions(self):
        for q in ("上回比对宽度的那件工具被我搁哪儿了？",
                  "上回确认地点的那件工具放在哪儿？",
                  "上回比对长度和宽度的那件工具在哪儿？",
                  "上回问过价格的那台设备收在哪里？",
                  "核对编号与型号的这批物品在哪儿？",
                  "确认口令及密码的设备在哪里？"):
            with self.subTest(q=q):
                self.assertEqual(requested_fields(q), {"place"})
                self.assertEqual(focus_demands(q), ())

    def test_independent_focuses_survive_relative_masking(self):
        tool = "上回比对长度和宽度的那件工具"
        for q, expected in (
            ("A 和 B 各在几点，B 安排在哪儿？", (("A","time"),("B","time"),("B","place"))),
            ("A 的价格和 B 的重量", (("A","price"),("B","weight"))),
            ("A、B 分别在几点", (("A","time"),("B","time"))),
            ("A的价格和"+tool+"的重量？", (("A","price"),(tool,"weight"))),
            ("A和"+tool+"分别在哪儿？", (("A","place"),(tool,"place"))),
        ):
            with self.subTest(q=q):
                self.assertEqual(focus_demands(q), expected)
                self.assertEqual(requested_fields(q), {field for _,field in expected})

    def test_joint_coverage_and_single_scan(self):
        q="开门和闭幕各在几点，闭幕在哪儿？"
        self.assertEqual(focus_demands(q),(("开门","time"),("闭幕","time"),("闭幕","place")))
        rows=("下午两点开门。","三点我在楼下闭幕。","开门时间还没定。")
        db=self.db(*rows)
        calls=[]
        def enc(batch):
            calls.append(batch)
            return [[1.,0.] for _ in batch]
        db.sync_index("r",enc,model_space="mock")
        for budget in (260,500,600,None):
            calls.clear()
            with patch.object(ReadFrame,"authorized_spans",autospec=True,side_effect=ReadFrame.authorized_spans) as scan:
                cue=self.ask(db,q,embedder=enc,model_space="mock",online_query_only=True,
                             **({"byte_budget":budget} if budget else {}))
                self.assertEqual(scan.call_count,1)
            self.assertEqual(len(calls),1)
            self.assertEqual(self.trace["passage_embed_calls"],0)
            self.assertEqual(set(cue.proof_ids),{"0","1"})
            self.assertEqual(cue.evidence_status,"EVIDENCE_PRESENT")
            self.assertLessEqual(len(cue.text.encode()),budget or 600)
            for line in rows[:2]:
                self.assertIn(line,cue.text)

    def test_repeated_evidence_does_not_crowd_out_a_focus(self):
        db=self.db(*(f"入场时间两点，备注第{i}条。" for i in range(32)),"三点我在门口散场。")
        cue=self.ask(db,"入场和散场各在几点，散场在哪儿？",byte_budget=260)
        self.assertEqual(cue.evidence_status,"EVIDENCE_PRESENT")
        self.assertIn("入场时间两点",cue.text)
        self.assertIn("三点我在门口散场",cue.text)
        self.assertIn("32",cue.proof_ids)
        self.assertEqual(len(cue.proof_ids),2)

    def test_missing_recomputed_and_wrong_owner(self):
        q="云雀的价格和竹篮的重量分别是多少？"
        self.assertEqual(focus_demands(q),(("云雀","price"),("竹篮","weight")))
        db=self.db("云雀价格三元。","竹篮重两斤，"+"说明"*60+"。","竹篮价格四元。","云雀重一斤。")
        cue=self.ask(db,q,byte_budget=260,field_status=True)
        self.assertEqual(cue.proof_ids,("0",))
        self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")
        self.assertIn("竹篮的重量",cue.text)
        self.assertNotIn("两斤",cue.text)
        self.assertEqual(set(self.ask(db,q,byte_budget=600).proof_ids),{"0","1"})
        self.assertEqual(focus_demands("云雀的价格和重量？"),())
        db.record_decision("r","DISABLE","1",NOW-1,op_id="drop")
        self.assertNotIn("两斤",self.ask(db,q).text)

    def test_optional_is_narrow_and_never_reopens(self):
        for q in (OPEN,"陪我聊聊以前那些开心的事吧","过去有什么值得怀念的事吗？","以前有没有什么好玩的事？"):
            p=plan_recall(q)
            self.assertEqual((p.intent.trigger,p.history_dependency),("RECALL","OPTIONAL"))
            rules=[dict(decision_id="1",scope_rule=dict(target_topic="以前",allow_self_query=True))]
            self.assertFalse(_reopened(rules,p.to_request(),"private",None))
        for q in (OPEN+"我去过哪里？",OPEN+"我的原话是什么？",OPEN+"你答应过我什么？",
                  "你还记得去年我们在山里发生的趣事吗？","你还记得我以前说过的那个有趣的名字吗？",
                  "你还记得以前我明明说过三次的趣事吗？",OPEN+"盘点一下有几次？",OPEN+"重新打开静默话题。"):
            self.assertIn(plan_recall(q).history_dependency,("REQUIRED","UNCERTAIN"),q)
        for opts in (dict(topic="以前"),dict(slot="name")):
            self.assertNotEqual(plan_recall(OPEN,**opts).history_dependency,"OPTIONAL")
        db=self.db(DONE)
        db.record_decision("r","SILENT_SCOPE","0",NOW-1,op_id="mute",
                           scope_rule=dict(v=2,target_topic="以前",allow_self_query=True))
        self.assertEqual(self.ask(db,OPEN).mode,"COMPLY_SILENT")

    def test_subjective_choice_and_social_lead(self):
        for q in ("忙完这一阵，你还记得哪件小事最有意思？","以前那些小插曲，你最喜欢哪一件？",
                  "最近想聊聊往事，你觉得哪件事最有趣？","最近想聊聊以前那些有趣的小事。",
                  "说起来，以前那些小事里，你对哪一件印象最深？",
                  "终于闲下来了，以前哪件小事最难忘？","最近挺累的，聊聊往事吧，什么事最有意思？",
                  "以前你最难忘的是哪件事？","还记得哪件事情最让你难忘？"):
            p=plan_recall(q)
            self.assertEqual((p.intent.trigger,p.history_dependency),("RECALL","OPTIONAL"),q)
            for kw in ({"topic":"往事"},{"slot":"event"}):
                self.assertNotEqual(plan_recall(q,**kw).history_dependency,"OPTIONAL")
        for q in ("你觉得最有趣的那次发生在几号？","你还记得我上周去了哪里吗？",
                  "我当时答应了你什么？","哪个人最有趣？","以前哪件事更有趣？","我以前最喜欢哪件事？",
                  "以前在南山，哪件事最有趣？","以前跟阿树聊的哪件事最有趣？",
                  "当初我提到的哪件事最有趣？","以前哪件事最有趣？我的原话是什么？"):
            self.assertEqual(plan_recall(q).history_dependency,"REQUIRED",q)
        for prefix in ("重新打开隐私话题，","先解除静默，","那天，","上次，","那个，"):
            self.assertNotEqual(plan_recall(prefix+"以前哪件小事最有趣？").history_dependency,"OPTIONAL")

    def test_scoped_indoor_proofs(self):
        for phrase in ("在北窗那张桌子","在东廊","在小厅","在三楼工作室","在前台","在靠墙的书架",
                       "在窗下的储物柜","在二层","在走廊的拐角","在房间","在内区","在西侧工位","在亭子旁"):
            self.assertTrue(place_witness("",phrase),phrase)
        for phrase in ("现在台灯亮了","在上午开场","在下午三点开场","在以前的房间","在以后开场",
                       "安排在现在","安排在周五下午","安排在明年","我正在准备开场",
                       "在等，北窗","在等：大堂","在等。棚内","开放日：下午两点开门"):
            self.assertFalse(place_witness("",phrase),phrase)

    def test_semantic_focus_needs_both_proof_and_subquery(self):
        q="之前那份日程，开门和演示各在几点，演示安排在哪儿？"
        a="来访安排好了：下午两点开门。"
        b="三点我在北窗那张桌子示范，桌角的台灯要先搬走。"
        demands=focus_demands(q)
        self.assertEqual(demands,(("开门","time"),("演示","time"),("演示","place")))
        self.assertEqual(_field_hits({"place","time"},a),{"time"})
        self.assertEqual(_field_hits({"place","time"},b),{"time","place"})
        self.assertFalse(bound_fields(b,demands))
        calls=[]
        def enc(xs):
            calls.append(xs)
            return [[1.,0.,0.] if x=="演示" else [0.,1.,0.] if x in (a,"开门") else
                    [0.,0.,1.] if x==q else [score,0.,(1-score**2)**.5] for x in xs]
        opts=dict(embedder=enc,model_space="mock",online_query_only=True)
        score=1.
        d=self.db(a,b)
        d.sync_index("r",enc,model_space="mock")
        calls.clear()
        with patch.object(ReadFrame,"authorized_spans",autospec=True,side_effect=ReadFrame.authorized_spans) as scan:
            cue=self.ask(d,q,**opts)
            self.assertEqual(scan.call_count,1)
        self.assertEqual(calls,[[q,"开门","演示"]])
        self.assertEqual(self.trace["passage_embed_calls"],0)
        self.assertEqual(set(cue.proof_ids),{"0","1"})
        self.assertEqual(cue.evidence_status,"EVIDENCE_PRESENT")
        self.assertIn(b,cue.text)
        self.assertEqual(self.ask(d,q).proof_ids,("0",))
        d.record_decision("r","DISABLE","1",NOW-1,op_id="withdraw")
        self.assertNotIn("1",self.ask(d,q,**opts).proof_ids)
        for score,line in ((.54,b),(1.,"我在准备材料。"),(1.,"三点我不在北窗那张桌子示范。"),
                           (1.,"朋友三点在前台示范。"),(1.,"假如三点我在大厅示范。"),
                           (1.,"三点张三在大厅示范。"),(1.,"三点开门，在大厅集合。"),
                           (1.,"三点我在北窗开门。"),(1.,"听说三点在前台示范。")):
            d=self.db(a,line)
            d.sync_index("r",enc,model_space="mock")
            cue=self.ask(d,q,**opts)
            self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE",line)
            self.assertIn("演示的地点",cue.text)
            self.assertIn("演示的所问时点",cue.text)
        score=.56
        d=self.db(a,"三点我示范。")
        d.sync_index("r",enc,model_space="mock")
        cue=self.ask(d,q,**opts)
        self.assertEqual(set(cue.proof_ids),{"0","1"})
        self.assertIn("演示的地点",cue.text)
        self.assertNotIn("演示的所问时点",cue.text)

    def test_diary_actor_and_topic(self):
        first="周五在湖边那块空地摆完摊，回来累坏了也没吃晚饭。"
        second="旧剧院那场周六收完时还滴着雨。"
        cancel="原定去南城那趟临时取消了。"
        for text in (first,second,cancel,"本星期三在外院收完了。","上礼拜天在楼下摆完摊。",
                     "北坡这批昨天装好了。","原本要去西山那趟没去成。","本来办展那场取消了。"):
            self.assertTrue(_own_assertion(text),text)
        negatives=("小王昨天把报告写完了。","邻居把箱子搬走了。","张三去过北京。",
                   "周五他把灯修完了。","她收完了。","别人周六在场。","同事转述我做完了。",
                   "上周五小周在车站收完了。","朋友那场周六收完了。")
        for line in negatives:
            self.assertFalse(_own_assertion(line),line)
        self.check(self.ask(self.db(first,second,cancel,*negatives),"我完成了哪些事情？"),first,second)

    def test_purpose_region_and_negative_roles(self):
        def scopes(q):
            return list(_witness_scopes(plan_recall(q).to_request(),TODAY))
        for purpose in ("可以装箱","准备带走","要交接"):
            q="明天得准备行李。现在手里有几类做完的东西"+purpose+"？"
            s,=scopes(q)
            self.assertEqual((s.entities,s.roles),((),()))
            self.check(self.ask(self.db(DONE,"我跑过码头。","我下周把纸鸢做好。"),q),DONE)
        s,=scopes("我在西河参加过哪些活动？")
        self.assertEqual(s.entities,("西河",))
        q="这两个月我实地跑过哪些站点？哪一趟约了，最后没去？"
        self.assertEqual(scopes(q)[0].roles,("跑",))
        q="从四月一日到今天，我实际跑完了哪几趟出差？原定要去、最后取消的是哪一趟？"
        self.assertEqual(scopes(q)[-1].roles,())
        done="我跑完了东区的出差。"
        cancel="原定去南城那趟临时取消了。"
        self.check(self.ask(self.db(done,cancel,"我打算取消另一趟。"),q),done,cancel)

    def test_opposed_oral_tallies(self):
        self.assertEqual([op.lifecycle for op in plan_recall("办几场黄几场").operations],
                         [("COMPLETED",),("CANCELLED",)])
        for unit in "场次趟回":
            for action in ("取消","黄","落空","泡汤","没成","未成"):
                q=f"忙完这阵，做了几{unit}{action}了几{unit}，我都记混了。"
                p=plan_recall(q)
                self.assertEqual([op.operation for op in p.operations],["COUNT","COUNT"],q)
                self.assertEqual(p.operations[0].lifecycle,("COMPLETED",))
                self.assertIn(p.operations[1].lifecycle, (("CANCELLED",),("EXPLICIT_NON_OCCURRENCE",)))
                self.assertEqual([s.roles for s in _witness_scopes(p.to_request(),TODAY)],[(),()])
        done="旧剧院那场周六收完时还滴着雨。"
        failed="港口那场临时黄了。"
        q="这夏天一过，做了几场黄了几场，我都记混了。"
        self.check(self.ask(self.db(done,failed,"我跑过木桥。","同事那场取消了。","明天我办一场。"),q),done,failed)
        self.check(self.ask(self.db(done,failed),"我完成了哪些事情？"),done)

    def test_described_stages_only_nominate_actual_quotes(self):
        q="按完工先后来写。开张那天摆出来的、后来做好的、最后交还的，各是哪件？"
        lines=("我把木雕摆出来了。","后来我把纸伞做完了。","我最后把铜铃交还给了店主。")
        bad=("我后来完成了晨跑。","最后我吃完了晚饭。","我打算把灯笼做好。","我还没做好。",
             "后来小李做好了书架。","最后同事交还了手表。","最后小周交还了钥匙。","她做好了灯笼。",
             "我把风筝做好了，后来取消了。","我下周把书交还。","假如我把摆件摆出来了。")
        self.check(self.ask(self.db(*lines,*bad),q),*lines)
        variants=("开张时我把纸鹤摆了出来。","最后我把画册交还给图书馆了。")
        self.check(self.ask(self.db(*variants,*bad),q),*variants)
        self.assertFalse(self.ask(self.db(*bad),q).proof_ids)
        self.assertFalse(self.ask(self.db(*lines),"初期、中期、后期，各是哪件？").proof_ids)


if __name__=="__main__":
    unittest.main(verbosity=2)
