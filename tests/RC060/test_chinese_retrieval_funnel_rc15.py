"""I11 exercises Chinese query boundaries and the two public name-lookup routes."""
import unittest

import test_user_records_rc14 as history
from persona_memory.app.common import change
from persona_memory.retrieval.lexical import entity_hints
from persona_memory.retrieval.material import literal_parts
from persona_memory.retrieval.named_fact import extract_witnessed_names, named_fact_query
from persona_memory.retrieval.query import _names, build_query, prefetchable


class ChineseGrammar(unittest.TestCase):
    def test_I11a_only_single_subject_fields_own_the_lookup(self):
        for text in ("白芷与冬葵的关系是什么？", "梨青和墨蓝之间的联系是什么？",
                     "我现在去练习室的间隔比以前长吗？", "讲师给学徒提供制陶指导的第一条意见是什么？",
                     "旧木架的放置高度更合适吗？"):
            with self.subTest(text=text):
                spec = build_query(text)
                self.assertNotIn("named_fact", named_fact_query(spec))
                self.assertTrue(spec["natural_recall"])
        for text, key in (("请核实漆木托架这次的横档宽度，是多少？", "occasion"),
                          ("漆木托架的存放代号是多少？只报代号。", "strict_field_reply"),
                          ("青绢展厅的编号是什么？", "named_fact")):
            self.assertIn(key, named_fact_query(build_query(text)))

    def test_I11b_named_places_and_grammatical_clauses(self):
        for text in ("我和同事在当地公园散步", "本地书店", "朋友们在附近公园"):
            self.assertEqual(_names(text), [])
        for text, place in (("我和同学在翠堤公园散步", "翠堤公园"), ("清和苑面馆", "清和苑面馆"),
                            ("我去了鹭屿湿地", "鹭屿湿地"), ("鹊浦书店", "鹊浦书店")):
            self.assertEqual(_names(text), [place])
        for text in ("我在想我们讨论的方案。", "在今天之前，我完成了几件作品？",
                     "关于那本手册的内容", "在教研方面感觉有点困惑。",
                     "在雕刻领域指导学徒的方式", "我现在去练习室的次数变多了吗？"):
            self.assertEqual(entity_hints(text), [], text)
        self.assertEqual(entity_hints("说到纱灯编织那次，结果如何？"), ["纱灯编织"])
        self.assertEqual(entity_hints("在绢石检务站做什么？"), ["绢石检务站"])
        self.assertEqual(entity_hints("烟浦那边的领取号呢？"), ["烟浦"])

    def test_I11c_local_references_and_missing_antecedents(self):
        for text in ("我做了几件作品，包括我替邻居亲手修好的那个？",
                     "我从 Mavis 那里取过什么？", "从朋友那里借来的是什么？"):
            spec = build_query(text)
            self.assertFalse(spec.get("reference_unresolved"))
            self.assertTrue(spec.get("natural_recall"))
        for text in ("那家作坊叫什么？", "那家呢？", "上次那个怎么样？",
                     "从伙伴那里回来，那家呢？", "你说的那个呢？", "昨天推荐的那家工坊叫什么？"):
            self.assertTrue(build_query(text).get("reference_unresolved"), text)

    def test_I11d_reminiscence_and_real_periods(self):
        for text in ("我正在回忆以前的对话。第二回用的颜料是什么？", "帮我回顾绘本，最后一张用了几种颜色？"):
            spec = build_query(text)
            self.assertEqual(spec["intent"], "exact")
            self.assertTrue(prefetchable(spec))
        for text in ("上周二做了什么？", "上个月有哪些事？", "最近3天有哪些事？", "上周呢？",
                     "上周做过什么？", "2026-02-30做过什么？", "回顾一下？", "回忆一下"):
            for slots in ({}, {"at":history.AT}):
                spec = build_query(text, slots)
                self.assertEqual(spec["intent"], "period", text)
                self.assertFalse(prefetchable(spec), text)

    def test_I11e_literal_name_boundaries(self):
        self.assertEqual(extract_witnessed_names("我的砚匣取名为「青穗」。", "砚匣", "我"), ["青穗"])
        self.assertEqual(extract_witnessed_names("我的砚匣名叫 Iris-2，已经寄出了。", "砚匣","我"), ["Iris-2"])
        for text in ("队长说：“我的砚匣名叫竹溪。”", "队长写道：“这段仅供示范。我的砚匣叫青穗。”", "如果我的砚匣叫青穗，就很好。",
                     "我的砚匣不叫青穗。", "朋友的砚匣叫青穗。", "我的砚匣叫什么名字？",
                     "我的砚匣叫" + "X"*25 + "。"):
            self.assertEqual(extract_witnessed_names(text,"砚匣","我"),[],text)


class ChineseRetrieval(unittest.TestCase):
    def setUp(self):
        self.f = history.UserRecords()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def ask(self, text, direct=True, **context):
        self.f.n += 1
        ref = "ask-" + str(self.f.n)
        c = dict(self.f.ctx, **{"session_id":ref, "turn_id":ref, **context})
        prep = self.f.rpc("turn.prepare",c,dict(user_event_ref=ref,user_text=text,recent_public=[],allow_direct_answer=direct))
        query = self.f.rpc("memory.query",c,dict(user_event_ref=ref,query={}))
        return prep, query

    def test_I11a_generic_field_recalls_body_and_keeps_identifier_lock(self):
        ref,_ = self.f.append("墨禾工坊以手工编织闻名，曾给附近居民修过旧帆。")
        self.f.append("霜田工坊的来历是由冬季集市改建的。")
        prep,query = self.ask("墨禾工坊的来历是什么？")
        self.assertNotIn("冬季集市", str(prep["public_items"]+query["public_items"]))
        self.assertTrue(any("手工编织" in i["text"] for i in prep["public_items"]+query["public_items"]))
        for text in ("墨禾工坊的取件代号是什么？","墨禾工坊这次的取件代号是什么？"):
            a,b = self.ask(text)
            self.assertFalse(a["public_items"] + b["public_items"])
            self.assertNotIn("手工编织",str((a.get("verified_answer"), b.get("verified_answer"))))

    def test_I11b_other_named_venue_and_small_talk_stay_empty(self):
        self.f.append("我在杉汀工务所借过一把木柄锉刀。")
        for text in ("在榆洲工务所做过什么？", "下午好！", "今天风景真美。", "下班看到橘色晚霞。", "我刚下班，抬头看到橘色晚霞。"):
            a,b = self.ask(text)
            self.assertFalse(a["public_items"]+b["public_items"],text)
            if "？" not in text:self.assertEqual(build_query(text)["intent"], "open")

    def test_I11e_raw_and_legacy_field_routes_and_dedup(self):
        body = "顺便说一句，我的墨盒叫 Cobalt-7，一直放在窗边。"
        ref,_ = self.f.append(body)
        raw = self.f.raw(ref)[0]["memory_id"]
        question = "我的墨盒叫什么名字？"
        for expected in (raw,"formal"):
            if expected == "formal":
                self.f.formal(ref,body,expected)
                m = self.f.all_heads()[expected]
                self.f.save([change("memories",expected,{**m,"speaker":None,"entities":["墨盒"]})])
            before = self.f.all_heads()
            for direct in (True,False):
                a,b = self.ask(question,direct)
                found = a if direct else b
                self.assertEqual(found["verified_answer"]["value"],"Cobalt-7")
                self.assertEqual(found["verified_answer"]["memory_ids"],[expected])
                self.assertEqual(b["verified_answer"]["status"],"found")
                items = a["public_items"]+b["public_items"]
                self.assertEqual(len(items),1)
                self.assertIn(literal_parts(items[0])[1],body)
                self.assertIn("Cobalt-7",items[0]["text"])
            self.assertEqual(self.f.all_heads(),before)

    def test_I11e_no_answer_for_wrong_subject_owner_report_or_scope(self):
        self.f.append("我的墨盒叫花岗岩，放在右边。")
        self.f.append("师傅说：“我的瓷灯叫萤舟。”")
        for text,scope in (("我的笔架叫什么名字？",{}),("你的墨盒叫什么名字？",{}),
                           ("我的瓷灯叫什么名字？",{}),("我的墨盒叫什么名字？",{"project_id":"else"}),
                           ("我的墨盒叫什么名字？",{"user_id":"else"})):
            for result in self.ask(text,**scope):
                self.assertEqual(result["verified_answer"]["status"],"unverified")
                self.assertFalse(result["public_items"])
                self.assertNotIn("花岗岩",str(result))
                self.assertNotIn("萤舟",str(result))

    def test_I11e_two_values_clarify_and_corrupt_attribute_blocks_fallback(self):
        self.f.append("我的丝绢取名为绛雪，准备装裱。")
        self.f.append("我的丝绢取名为灰雀，准备展出。")
        for result in self.ask("我的丝绢叫什么名字？"):
            self.assertEqual(result["verified_answer"]["status"],"clarify")
            self.assertFalse(result["public_items"])
        text = "我的石笛叫雨汀，我的陶铃叫秋影。"
        ref,_ = self.f.append(text)
        key = self.f.formal(ref,text)
        m = self.f.all_heads()[key]
        attr = dict(subject="石笛",key="name",value="秋影",polarity="affirmed",evidence=ref)
        self.f.save([change("memories",key,{**m,"attributes":[attr],"entities":["石笛"]})])
        for result in self.ask("我的石笛叫什么名字？"):
            self.assertEqual(result["verified_answer"]["status"],"unverified")
            self.assertFalse(result["public_items"])
            self.assertNotIn("秋影",str(result))
            self.assertNotIn("雨汀",str(result))

    def test_I11e_feedback_and_retirement_hide_literal_name(self):
        for i,action in enumerate(("mute","wrong","revoke","correct")):
            subject = ("陶埙","铜尺","石磬","檀扇")[i]
            body = f"我的{subject}叫临汐，已经收在箱子里。"
            ref,_ = self.f.append(body)
            key = self.f.formal(ref,body,"item-"+str(i))
            if action in ("mute","wrong"):
                self.f.save([change("feedback","f-"+key,{"target":key,"user_id":"u",action:True})])
            else:
                head = self.f.all_heads()[key]
                update = ({"status":"revoked"} if action=="revoke" else
                          {"body":"这件东西已经更名。","action_history":[{"action":"correct","user_event_ref":"new"}]})
                self.f.save([change("memories",key,{**head,**update})])
            for result in self.ask(f"我的{subject}叫什么名字？"):
                self.assertEqual(result["verified_answer"]["status"],"unverified")
                self.assertFalse(result["public_items"])
                self.assertNotIn("临汐",str(result))
