"""Offline structural contrasts and a real turn through the service, stage and inventory."""
from dataclasses import FrozenInstanceError
from datetime import date, datetime, timezone
from math import ceil
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from persona_memory.app.service import Service
from persona_memory.ledger import LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger import hybrid_recall, recall_request as planner
from persona_memory.ledger.inventory_core import InventoryQuery
from persona_memory.ledger.stage_manager import StageCue

OPEN = dict(audience_context="private", local_judgment="ok")
DOMAINS = (
    ("乐团排练", "排练", "曲名", "小时"),
    ("社区义工", "值班", "活动标题", "天"),
    ("宠物寄养", "寄养", "宠物名字", "星期"),
    ("天文观测", "观测", "星体编号", "分钟"),
    ("烘焙试验", "发酵", "配方名", "钟头"),
    ("图书修复", "装订", "书名", "个月"),
    ("园艺记录", "育苗", "品种名称", "周"),
    ("水下摄影", "潜水", "相册标题", "秒"),
)
ENUM = ("ENUMERATE", "PLACE", "DISTINCT_SET")
DURATION = ("LOOKUP", "DURATION", "SINGLE")
LITERAL = ("LOOKUP", "EXACT_TEXT", "SINGLE")
RECORD = ("RETELL", "RECORD", "SINGLE")
MAPPING = ("GROUP_MAP", "STAGE_MAP", "MULTIPLE")
STATUS = ("STATUS", "STATUS", "SINGLE")
MISSED = ("STATUS", "EVENT", "SINGLE")
FIELD = ("LOOKUP", "FIELD", "SINGLE")
COUNT = ("COUNT", "EVENT", "COUNT")
LIST = ("ENUMERATE", "EVENT", "DISTINCT_SET")
DISTRIBUTED = ("GROUP_MAP", "STAGE_MAP", "DISTINCT_SET")


def contrasts():
    for domain, verb, name, unit in DOMAINS:
        yield f"上个月参加了哪些{domain}？", "QUESTION", "INVENTORY", (("ENUMERATE", "EVENT", "DISTINCT_SET"),)
        yield f"上个月都去过哪几个地方{verb}？", "QUESTION", "INVENTORY", (ENUM,)
        yield f"我上次{verb}了几{unit}？", "QUESTION", "RECALL", (DURATION,)
        yield f"上个月{verb}了几次？", "QUESTION", "INVENTORY", (("COUNT", "EVENT", "COUNT"),)
        yield f"{name}是哪几个字？", "QUESTION", "RECALL", (LITERAL,)
        yield f"《{domain}盘点》那份记录念给我听", "RETELL", "RECALL", (RECORD,)
        yield f"{domain}盘点那条照我平时的顺序说", "RETELL", "RECALL", (RECORD,)
        yield f"我准备多{verb}几天。", "STATEMENT", "QUIET", ()
        yield f"这几天先不{verb}了。", "STATEMENT", "QUIET", ()
        yield f"{domain}做至哪一步就算哪一步。", "STATEMENT", "QUIET", ()
        yield f"上个月去过哪些地方{verb}，哪次原计划{verb}却没去成？", "QUESTION", "INVENTORY", (ENUM, MISSED)
        yield f"{domain}各阶段分别用了哪些材料？下一次安排好了吗？", "QUESTION", "INVENTORY", (MAPPING, STATUS)


class RecallPlanTests(unittest.TestCase):
    def check_operations(self, text, trigger, *expected):
        plan = planner.plan_recall(text)
        self.assertEqual(plan.intent.trigger, trigger, text)
        self.assertEqual(tuple((op.operation, op.projection, op.cardinality)
                               for op in plan.operations), expected, text)
        self.assertEqual(plan.history_dependency, "REQUIRED", text)
        self.assertEqual(bool(plan.to_request().inventory), trigger == "INVENTORY", text)
        return plan.operations

    def test_topic_and_predicate(self):
        for ref in ("那条", "那份", "那个", "这篇", "那篇", "这条", "这份", "那段", "那回"):
            topic = "年度盘点" + ref
            for action, expected in (("照我平时爱看的顺序说给他听。", RECORD),
                                     ("帮我整理成三点。", RECORD), ("是谁写的？", FIELD)):
                text = topic + "，" + action
                with self.subTest(text=text):
                    op, = self.check_operations(text, "RECALL", expected)
                    self.assertIn("年度盘点", op.target)
                    self.assertEqual(op.source_spans[0][0], 0)
                    self.assertGreater(op.source_spans[-1][1], len(topic))
        self.check_operations("请盘点那份，帮我整理成三点。", "INVENTORY", LIST)
        self.check_operations("部门盘点那条，照我平时爱看的顺序说给他听。", "RECALL", RECORD)
        self.check_operations("年度盘点那份，帮我读一遍。", "RECALL", RECORD)
        self.check_operations("年度盘点那份，是谁整理的？", "RECALL", FIELD)
        self.check_operations("年度盘点那份，按什么顺序写的？", "RECALL", FIELD)
        self.check_operations("《年度盘点》，念给我听。", "RECALL", RECORD)
        self.check_operations("年度盘点那份，帮我整理成三点。上周参加了几次？",
                              "INVENTORY", RECORD, COUNT)

    def test_interval_and_command(self):
        for prefix in ("从", "自", "到", "至", "截至"):
            text = prefix + "昨天盘点结束，到今天盘点收工，相差几天？"
            op, = self.check_operations(text, "RECALL", DURATION)
            self.assertEqual(op.time_window, ("昨天", "今天"))
            self.assertEqual(op.source_spans, ((0, len(text)),))
        self.check_operations("上月底跑完分馆，到今天盘点收工，相隔几天？", "RECALL", DURATION)
        self.check_operations("从上次清点结束到今天汇报，中间隔了几周？", "RECALL", DURATION)
        self.check_operations("到今天请盘点记录，相隔几天？", "INVENTORY", LIST, DURATION)
        self.check_operations("到今天盘点了几次，相隔几天？", "INVENTORY", COUNT, DURATION)

    def test_specification_and_frequency(self):
        for unit in "目 号 档 级 倍 瓦 伏 安 寸 尺 克 毫克 升 毫升 像素 帧 层 排 列 格 节 章 页 版 代 期 成 折 度".split():
            for quantifier in ("几", "多少"):
                text = f"用的{quantifier}{unit}？"
                with self.subTest(text=text):
                    self.assertIsNone(planner.split_count_target(text))
                    self.check_operations(text, "RECALL", FIELD)
        self.check_operations("说明书里写这台机器开几档、拧几号螺丝来着？", "RECALL", FIELD)
        self.check_operations("一共用了几瓦？", "RECALL", FIELD)
        self.check_operations("一共用了几次？", "INVENTORY", COUNT)
        self.check_operations("原文里写的开几档？", "RECALL", LITERAL)
        self.check_operations("那个木工博主那篇修补帖子里，他自己写的是用什么做固定、砂纸用的几目来着？"
                              "我想回他之前先把原文弄准。", "RECALL", FIELD, LITERAL)
        self.check_operations("上次调了几档？后来又调了几次？", "INVENTORY", FIELD, COUNT)
        self.check_operations("上次打了几球？", "INVENTORY", COUNT)
        self.check_operations("帖子里写他调了几次档？", "INVENTORY", COUNT)

    def test_distributive_and_single(self):
        for items in ("早班做的、午班做的、晚班做的", "初选的和复选的", "第一轮与第二轮",
                      "昨天、今天", "我参与的、他参与的", "交给我的和寄给我的"):
            for question in ("，各是哪批？", "分别是哪个？", "，各对应哪件？", "各自是什么？"):
                text = items + question
                with self.subTest(text=text):
                    op, = self.check_operations(text, "INVENTORY", DISTRIBUTED)
                    self.assertEqual(op.group_by, ("STAGE",))
                    self.assertEqual(op.source_spans, ((0, len(text)),))
                    self.assertIn(items, op.target)
        self.check_operations("早班做的、午班做的，是哪批？", "RECALL", FIELD)
        self.check_operations("早班做的，各是哪批？", "RECALL", FIELD)
        self.check_operations("早班做的、午班做的。各是哪批来着？", "RECALL", FIELD)
        self.assertEqual(planner.plan_recall("第一轮、第二轮，各对应一首歌。").intent.trigger, "QUIET")
        ops = self.check_operations("演出后记按排练先后来写。第一轮试演用的、后来改版加的、最后定稿保留的，"
                                    "各是哪首？外地巡演那一栏该写去了哪儿，还是写未成行？",
                                    "INVENTORY", DISTRIBUTED, ("LOOKUP", "PLACE", "SINGLE"), MISSED)
        self.assertEqual(ops[-1].depends_on, ())
        self.assertEqual(ops[-1].lifecycle, ("EXPLICIT_NON_OCCURRENCE",))

    def test_f2_01_contrasts(self):
        for text, act, gate, expected in contrasts():
            with self.subTest(text=text):
                plan = planner.plan_recall(text)
                self.assertEqual(plan.speech_act, act)
                self.assertEqual(plan.history_dependency, "NONE" if gate == "QUIET" else "REQUIRED")
                self.assertEqual(plan.intent.trigger, gate)
                self.assertEqual(tuple((o.operation, o.projection, o.cardinality) for o in plan.operations), expected)
                self.assertEqual(planner.retrieval_intent(plan.to_request()), plan.intent)
                if expected == (ENUM, MISSED):
                    first, second = plan.operations
                    self.assertEqual(first.time_window, ("上个月",))
                    self.assertEqual(first.time_window, second.time_window)
                    self.assertEqual(first.lifecycle, ("COMPLETED",))
                    self.assertEqual(second.lifecycle, ("PLANNED", "EXPLICIT_NON_OCCURRENCE"))
                    self.assertLessEqual(first.source_spans[0][1], second.source_spans[0][0])
                if expected == (MAPPING, STATUS):
                    first, second = plan.operations
                    self.assertEqual(first.group_by, ("STAGE",))
                    self.assertEqual(second.depends_on, ())
                    self.assertEqual(second.lifecycle, ("PLANNED",))
        for text, expected in (
            ("那几天我到访了哪些社区？", (ENUM,)),
            ("我先练几天，练到哪儿算哪儿。", ()),
            ("等了几个小时", (DURATION,)),
            ("我的乐团盘点写好了。", ()),
            ("我正在盘点材料。", ()),
            ("《社区盘点》那份记录念给我听，另外我昨天等了几天？", (RECORD,DURATION)),
            ("我只去了几个地方而已。", ()),
            ("到现在都去过哪些地方，哪次原定到访却没去成", (ENUM,MISSED)),
            ("我想知道等了几天", (DURATION,)),
            ("念给我听《上周去了几次？盘点》那篇记录", (RECORD,)),
            ("我参加了哪些讨论？其中哪次原定发言却没能出席？", (("ENUMERATE","EVENT","DISTINCT_SET"), MISSED)),
        ):
            ops = planner.plan_recall(text).operations
            self.assertEqual(tuple((o.operation,o.projection,o.cardinality) for o in ops),expected,text)
        self.assertEqual(ops[-1].depends_on,(0,))
        independent = planner.plan_recall("上个月到过哪些地方？本月又参加了哪些讨论？")
        self.assertEqual([op.time_window for op in independent.operations], [("上个月",),("本月",)])
        self.assertEqual(planner.plan_recall("上次会议改期了几次？").operations[0].lifecycle,("RESCHEDULED",))
        self.assertEqual(planner.plan_recall("上次会议取消了吗？").operations[0].lifecycle,("CANCELLED",))
        self.assertEqual(planner.plan_recall("我今天有点累，能陪陪我吗？").speech_act,"COMPANION_SUPPORT")
        for text in ("陪我聊聊我平时喜欢什么吧", "我平常爱听什么？", "还记得我上次比赛的经历吗？"):
            self.assertEqual(planner.plan_recall(text).intent.trigger,"RECALL",text)
        self.assertEqual(planner.plan_recall("帮我写一个旅行故事").intent.trigger,"QUIET")
        self.assertEqual(planner.plan_recall("按我以前真实去过的地方写故事").history_dependency,"REQUIRED")

    def service(self):
        folder = TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.now = 1800000000
        with patch.dict(os.environ, PERSONA_MEMORY_RETRIEVAL_ARM="lexical"):
            service = Service(root/"test.db", root/"roles",
                              clock=lambda: datetime.fromtimestamp(self.now, timezone.utc))
        self.addCleanup(service.close)
        self.ctx = dict(**OPEN, role_id="r", session_id="s", turn_id="t", origin="main")
        self.s = service
        self.ledger = LedgerStore.from_store(service.store)
        self.ledger.ingest_span("r",RawSpanInput("seed","old","我去过南岸。",self.now-100,"seed"),**OPEN)

    def rpc(self, method, **payload):
        return self.s.handle(dict(type="request",contract="1.0",request_id="f2",method=method,
                                  context=self.ctx,payload=payload))

    def ok(self, method, **payload):
        result = self.rpc(method,**payload)
        self.assertTrue(result["ok"],result)
        return result["result"]

    def test_f2_02_single_binding(self):
        self.service()
        text = "我去过哪些地方？"
        event = dict(user_event_ref="s/m",recall_backend="ledger")
        cue_args = dict(**event, text=text,recall_mode="hybrid")
        stage, assemble, parse = StageManager.prepare_recall, hybrid_recall.assemble, InventoryQuery.parse
        seen = []

        def at_stage(manager, role, raw, valid, recorded, **kwargs):
            self.assertEqual((valid,recorded),(1800000000,1800000000))
            seen.append(("stage",kwargs["recall_plan"]))
            trace = {}
            result = stage(manager,role,raw,valid,recorded,trace=trace,**kwargs)
            self.assertEqual(trace["plan_digest"],digest)
            return result

        def at_assembly(*args,**kwargs):
            seen.append(("assembly",kwargs["recall_plan"]))
            return assemble(*args,**kwargs)

        def at_inventory(request,*args):
            seen.append(("inventory",request.plan))
            query = parse(request,*args)
            self.assertEqual(query.plan_digest,digest)
            self.assertEqual(query.dimension,"places")
            return query

        with patch.object(planner,"plan_recall",wraps=planner.plan_recall) as build, \
             patch.object(StageManager,"prepare_recall",at_stage), \
             patch.object(hybrid_recall,"assemble",at_assembly), \
             patch.object(InventoryQuery,"parse",side_effect=at_inventory):
            decision = self.ok("ledger.privacy",text=text)
            self.assertEqual(decision["recall_gate"],dict(version=1,intent="INVENTORY"))
            self.assertEqual(decision["history_dependency"],"REQUIRED")
            digest = decision["plan_digest"]
            self.now += 86400
            prepared = self.ok("turn.prepare",user_text=text,recent_public=[],**event)
            binding = self.s.events["r","s","t"]["delivery"]
            self.assertEqual((binding.plan.digest,prepared["plan_digest"]),(digest,digest))
            self.assertEqual(binding.plan.version,1)
            for force in (False,True):
                result = self.ok("ledger.prepare_cue",**cue_args,force_recall=force,plan_digest="untrusted")
                self.assertEqual(result["plan_digest"],digest)
                self.assertEqual(self.ok("ledger.privacy",text=text)["plan_digest"],digest)
                self.assertEqual(result["inventory"]["dimension"],"places")
            self.assertEqual({name for name,_ in seen},{"stage","assembly","inventory"})
            self.assertTrue(all(plan is binding.plan for _,plan in seen))
            for change in (dict(text="我等了几天？"),dict(user_event_ref="other"),dict(valid_at=1),dict(recall_backend="legacy")):
                self.assertFalse(self.rpc("ledger.prepare_cue",**{**cue_args,**change})["ok"])
            # Revoke while a cue is in flight, after assembly but before RPC publication.
            def withdraw_before_return(*args, **kwargs):
                cue = at_stage(*args, **kwargs)
                self.ledger.record_decision("r","DISABLE","seed",self.now,op_id="withdraw")
                return cue

            with patch.object(StageManager,"prepare_recall",withdraw_before_return):
                denied = self.rpc("ledger.prepare_cue",**cue_args)
                self.assertEqual(denied["error"]["code"],"denied")
                self.assertNotIn("result",denied)
            self.assertEqual(self.rpc("ledger.prepare_cue",**cue_args)["error"]["code"],"denied")
            self.assertFalse(self.rpc("ledger.prepare_cue",text=text,recall_mode="hybrid",force_recall=True)["ok"])
            self.assertFalse(self.rpc("turn.prepare",user_text=text,recent_public=[],**event)["ok"])
            self.assertEqual(build.call_count,1)

    def test_f2_03_determinism(self):
        corpus = [row[0] for row in contrasts()]
        baseline = [planner.plan_recall(text).digest for text in corpus]
        elapsed = []
        for _ in range(16):
            for text, digest in zip(corpus,baseline):
                start = perf_counter_ns()
                plan = planner.plan_recall(text)
                elapsed.append((perf_counter_ns()-start)/1e6)
                self.assertEqual(plan.digest,digest)
        p95 = sorted(elapsed)[ceil(.95*len(elapsed))-1]
        print(f"F2-03 {len(elapsed)} independent plans, P95 {p95:.4f} ms")
        self.assertLessEqual(p95,10)

    def test_f2_04_contracts(self):
        self.service()
        text = "上个月去过哪些地方？"
        plan = planner.plan_recall(text)
        with self.assertRaises(FrozenInstanceError):
            plan.operations[0].target = "other"
        with self.assertRaises(FrozenInstanceError):
            plan.digest = "changed"
        self.assertEqual(planner.parse_request(text),plan.to_request())
        self.assertEqual(planner.plan_recall("我准备多练几天",forced=True).intent.trigger,"QUIET")
        self.assertEqual(planner.plan_recall("图册标题是哪几个字？",forced=True).intent.trigger,"RECALL")
        self.assertEqual(InventoryQuery.parse(plan,date(2026,1,1)).window,(date(2025,12,1),date(2025,12,31)))
        trace = {}
        cue = StageManager(self.ledger).prepare_recall("r",text,self.now,self.now,session_id="s",
                                                       trace=trace,force_recall=True,**OPEN)
        self.assertIsInstance(cue,StageCue)
        self.assertEqual(trace["trigger"],"INVENTORY")
        self.assertIsInstance(cue.proof_ids,tuple)
        quiet = "我打算多练几天。"
        decision = self.ok("ledger.privacy",text=quiet)
        self.assertEqual(decision["recall_gate"],dict(version=1,intent="QUIET"))
        event = dict(user_event_ref="s/q",recall_backend="ledger")
        self.ok("turn.prepare",user_text=quiet,recent_public=[],**event)
        with patch.object(StageManager,"prepare_recall",side_effect=AssertionError):
            reply = self.ok("ledger.prepare_cue",text=quiet,recall_mode="hybrid",force_recall=True,**event)
            self.assertEqual((reply["mode"],reply["proof_ids"]),("RECALL_SILENT",[]))
            self.assertEqual(reply["plan_digest"],decision["plan_digest"])
        self.assertTrue(self.ok("ledger.privacy",text=quiet,audience_context="bystander_present")["locked"])
        self.assertFalse(self.rpc("ledger.prepare_cue",text=quiet,recall_mode="hybrid",**event)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
