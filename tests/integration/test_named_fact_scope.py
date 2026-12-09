import tempfile
import unittest
from pathlib import Path

from persona_memory.app.demo import Story, context, creation
from persona_memory.retrieval.api import build_query
from persona_memory.retrieval.named_fact import named_fact_query


class NamedFactScopeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.s = Story(Path(folder.name))
        self.addCleanup(self.s.service.close)

    def write(self, session, owner, field, value, *, user="local-user"):
        ctx = dict(context(session), project_id=session, user_id=user)
        text = f"{owner}这次{field}是 {value}。"
        ref = session + "/source"
        self.s.append(ctx, ref, text, "好。")
        self.s.worker["user_id"] = user
        self.s.extract(session, [creation(ref, text, "fact", text, [(owner,field,value)], entities=[owner])])

    def ask(self, ctx, text):
        return self.s.rpc("turn.prepare",ctx,{"user_text":text,"user_event_ref":ctx["turn_id"],
                                               "recent_public":[], "allow_direct_answer":True})

    def test_verification_prefix_and_question_tail_form_one_field_lookup(self):
        owner, field = "榉木织架", "经线张力"
        self.write("atelier", owner, field, "17")
        for i, text in enumerate([
                "我想核实榉木织架这次的经线张力，是多少？",
                "请帮我核对一下，榉木织架这次的经线张力, 是多少?",
                "核实一下：榉木织架这次的经线张力是多少？"]):
            with self.subTest(text=text):
                ctx = context(f"lookup-{i}")
                self.s.prepare(ctx, ctx["turn_id"], text)
                receipt = self.s.rpc("memory.query", ctx, {"user_event_ref": ctx["turn_id"], "query": {}})
                item, = receipt["public_items"]
                self.assertIn(owner, item["text"])
                self.assertIn("17", item["text"])
                self.assertLessEqual(receipt["budget"]["used_tokens"], 600)

    def test_comma_tail_preserves_answer_lock_format_and_ambiguous_names(self):
        self.write("workshop", "杉木卡尺", "量程代号", "0083")
        question = "帮我核实，卡尺这次的量程代号，是多少？"
        locked = self.ask(context("one"), question + "只报代号。")
        self.assertEqual(locked["exact_answer"], "0083")
        self.assertTrue(locked["verified_answer"]["strict"])
        self.write("lab", "铁木卡尺", "量程代号", "0089")
        for direct in (True, False):
            ctx = context("two-" + str(direct))
            req = {"user_text":question, "user_event_ref":ctx["turn_id"], "recent_public":[],
                   "allow_direct_answer":direct}
            receipt = self.s.rpc("turn.prepare", ctx, req)
            if not direct:
                receipt = self.s.rpc("memory.query", ctx, {"user_event_ref":ctx["turn_id"], "query":{}})
            self.assertEqual(receipt["verified_answer"]["status"], "clarify")
            self.assertIn("杉木卡尺", receipt["verified_answer"]["content"])
            self.assertIn("铁木卡尺", receipt["verified_answer"]["content"])
            self.assertEqual(receipt["public_items"], [])
            self.assertNotIn("0083", str(receipt))
            self.assertNotIn("0089", str(receipt))

    def test_declaratives_and_additional_actions_do_not_become_a_single_field_question(self):
        self.write("shed", "柳枝绕线器", "绕向代号", "0081")
        for i, text in enumerate((
                "今天天气不错。", "绕线器的纹路真好看呢。",
                "我想核实柳枝绕线器这次的绕向代号，等开工时再说。",
                "柳枝绕线器的绕向代号是什么？再算一下周长。",
                "柳枝绕线器这次的绕向代号，是多少，另一个装置的预算呢？")):
            with self.subTest(text=text):
                self.assertNotIn("named_fact", named_fact_query(build_query(text)))
                result = self.ask(context(f"ordinary-{i}"), text)
                self.assertNotIn("exact_answer", result)
                self.assertEqual(result["public_items"], [])

    def test_spoken_names_remain_bound_to_the_right_object_without_a_tool_call(self):
        ctx = dict(context("story"), project_id="storybook")
        text = "有一只可爱的小猫咪，叫做“咕噜”。还有一只可爱的小狗狗，叫做“呼呼”。"
        self.s.append(ctx, "pair", text, "另一个名字叫灯芯。")
        self.s.extract("story", [creation("pair", text, "fact", text,
                           [("小猫咪", "name", "咕噜"), ("小狗狗", "名字", "呼呼")], entities=["小猫咪", "小狗狗"])])
        for i, (project, question, value) in enumerate([
            ("storybook", "有一只可爱的小猫咪叫什么", "咕噜"),
            ("elsewhere", "那只小狗狗的名字是什么？", "呼呼"),
            ("elsewhere", "你还记得那只小猫咪叫什么名字吗？", "咕噜"),
        ]):
            result = self.ask(dict(context("new" + str(i)), project_id=project), question)
            self.assertEqual(result["verified_answer"]["value"], value)
            self.assertNotIn("灯芯", str(result))
        guest = self.ask(dict(context("guest"), user_id="guest"), "小猫咪叫什么？")
        self.assertNotIn("咕噜", str(guest))

    def test_two_subjects_with_one_description_require_clarification_before_location_ranking(self):
        for sid, color, value in [("east", "红色", "远帆"), ("west", "蓝色", "晚潮")]:
            text = f"{color}的帆船取名为「{value}」。"
            ctx = dict(context(sid), project_id=sid)
            self.s.append(ctx, sid, text, "好。")
            self.s.extract(sid, [creation(sid, text, "fact", text, [("帆船","名称",value)], entities=["帆船"])])
        ctx = dict(context("other"), project_id="east")
        prep = self.ask(ctx, "那艘帆船叫啥？")
        self.assertEqual(prep["verified_answer"]["status"], "clarify")
        result = self.s.rpc("memory.query", ctx, {"user_event_ref":ctx["turn_id"], "query":{}})
        self.assertEqual(result["verified_answer"]["status"], "clarify")
        for value in ("远帆", "晚潮"):
            self.assertNotIn(value, str(result))
        self.assertEqual(self.ask(context("color"), "蓝色的帆船叫什么名字？")["verified_answer"]["value"], "晚潮")
        self.assertNotIn("晚潮", str(self.ask(context("missing"), "绿色的帆船叫什么名字？")))

    def test_one_source_with_two_names_does_not_authenticate_swapped_values(self):
        ctx = context("animals")
        text = "松鼠叫沙沙，小鹿叫露露。"
        self.s.append(ctx, "animals", text, "收到。")
        self.s.extract("animals", [creation("animals", text, "fact", text, [("松鼠","name","露露")],
                                            entities=["松鼠"])])
        ctx = context("wrong")
        self.assertNotIn("露露", str(self.ask(ctx, "那只松鼠叫什么？")))
        result = self.s.rpc("memory.query", ctx, {"user_event_ref":ctx["turn_id"], "query":{}})
        self.assertFalse(result["public_items"])

    def test_quoted_third_party_name_is_not_the_users_own_assertion(self):
        text = "队长说：“渡船名叫竹影。”"
        self.s.append(context("quote"), "quote", text, "收到。")
        self.s.extract("quote", [creation("quote",text,"fact",text,[("渡船","name","竹影")],entities=["渡船"])])
        out = self.ask(context("recall"), "那艘渡船叫什么？")
        self.assertEqual(out["verified_answer"]["status"], "unverified")
        self.assertNotIn("竹影", str(out))

    def test_missing_names_reach_the_frontend_as_unknown_and_creative_requests_are_left_open(self):
        q = "有一只可爱的小猫咪叫什么"
        ctx = context("empty")
        self.assertEqual(self.ask(ctx, q)["verified_answer"]["status"], "unverified")
        queried = self.s.rpc("memory.query", ctx, {"user_event_ref":ctx["turn_id"], "query":{}})
        self.assertEqual(queried["verified_answer"]["status"], "unverified")
        for i, text in enumerate(["给猫起个名字。", "你觉得小猫应该叫什么名字？", "你叫什么名字？"]):
            self.assertNotIn("verified_answer", self.ask(context("other" + str(i)), text))

    def test_muting_or_revoking_one_name_hides_it_without_hiding_the_other_animal(self):
        for sid, subject, value in [("park","小鹦鹉","折枝"), ("pond","小乌龟","湖石")]:
            text = f"{subject}名叫「{value}」。"
            self.s.append(context(sid), sid, text, "收到。")
            self.s.extract(sid, [creation(sid,text,"fact",text,[(subject,"name",value)],entities=[subject])])
        q = "那只小鹦鹉叫什么来着？"
        ctx = context("before")
        value = self.ask(ctx,q)["verified_answer"]["value"]
        self.s.rpc("turn.append",ctx,{"op_id":"save-basis","user_event_ref":ctx["turn_id"], "user_text":q,
                   "assistant_event_ref":"a", "assistant_message_id":"reply","assistant_text":value,
                   "completed_at":self.s.at.isoformat()})
        panel = {"session":"before","message":"reply"}
        item, = self.s.rpc("reply.basis",self.s.worker,panel)["items"]
        self.s.rpc("reply.basis",self.s.worker,{**panel,"target":item["target"],"action":"mute"})
        ctx = context("after")
        out = self.ask(ctx,q)
        self.assertEqual(out["verified_answer"]["status"],"unverified")
        self.assertNotIn(value, str(out))
        result = self.s.rpc("memory.query",ctx,{"user_event_ref":ctx["turn_id"],"query":{}})
        self.assertNotIn(value,str(result))
        self.assertEqual(self.ask(context("turtle"),"小乌龟叫什么？")["verified_answer"]["value"],"湖石")
        ctx, erase = context("erase"), "请撤回小乌龟的那条记忆。"
        self.s.prepare(ctx, "erase", erase)
        receipt = self.s.rpc("memory.action",ctx,{"op_id":"erase-name","user_event_ref":"erase",
                                                  "action":"revoke","target_hint":"小乌龟"})
        self.assertEqual(receipt["state"],"ready")
        self.s.append(ctx,"erase",erase,"收到。")
        after = self.ask(context("withdrawn"), "小乌龟叫什么？")
        self.assertEqual(after["verified_answer"]["status"], "unverified")
        self.assertNotIn("湖石", str(after))

    def test_ambiguity_precedes_field_scope_and_limit(self):
        self.write("east","春汀纸铺","领取号","0059")
        self.write("west","白鹭纸铺","架位","西侧")
        question = "纸铺这次的领取号是什么？"
        ctx = dict(context("here"), project_id="east")
        spec = named_fact_query(build_query(question))
        rows, names = self.s.service.store.named_fact_candidates(ctx,spec,self.s.at.isoformat(),1)
        self.assertEqual(rows,[])
        self.assertEqual(set(names),{"春汀纸铺","白鹭纸铺"})
        prep = self.ask(ctx, question)
        answer = prep["verified_answer"]
        self.assertEqual(answer["status"],"clarify")
        self.assertNotIn("0059",str(prep))
        lookup = self.s.rpc("memory.query",ctx,{"user_event_ref":ctx["turn_id"],
                            "query":{"asked_subject":"春汀纸铺","entities":["春汀纸铺"]}})
        self.assertEqual(lookup["verified_answer"],answer)
        self.assertNotIn("0059",str(lookup))
        self.s.append(ctx,ctx["turn_id"],question,answer["content"])
        self.assertEqual(self.ask(dict(context("here",2),project_id="east"),
                                  "春汀纸铺。")["verified_answer"]["value"],"0059")
        self.assertNotIn("verified_answer", self.ask(context("unrelated"),"春汀纸铺。"))

    def test_same_number_does_not_resolve_owner_or_disclose_another_users_shop(self):
        self.write("a","星桥纸铺","领取号","0091")
        self.write("b","山塘纸铺","领取号","0091")
        self.write("c","江湾纸铺","领取号","0183",user="other")
        q = "纸铺这次的领取号是什么？"
        ours = self.ask(dict(context("main"),project_id="a"),q)
        self.assertEqual(ours["verified_answer"]["status"],"clarify")
        for term in ("0091","0183","江湾"):
            self.assertNotIn(term,str(ours))
        theirs = self.ask(dict(context("different"),user_id="other"),q)
        fact = theirs["verified_answer"]
        self.assertEqual((fact["subject"],fact["value"]),("江湾纸铺","0183"))

    def test_other_batch_and_other_sentence_cannot_supply_the_value(self):
        ctx = dict(context("old"),project_id="past")
        owner, ref = "朝露票房", "old/1"
        text = "朝露票房这次领取号是 0018。下次请再问我。"
        self.s.append(ctx,ref,text,"好。")
        self.s.extract("old",[creation(ref,text,"fact",text,[(owner,"领取号","0018")],entities=[owner])])
        valid = self.ask(context("current"),"票房这次的领取号是多少？")
        self.assertEqual(valid["exact_answer"],"朝露票房的领取号是「0018」。")
        unknown = self.ask(context("future"),"票房下次的领取号是多少？")
        self.assertEqual(unknown["verified_answer"]["status"],"unverified")
        self.assertNotIn("0018",str(unknown))
        previous = self.ask(context("previous"),"还记得上次票房的领取号吗？")
        self.assertEqual(previous["verified_answer"]["status"],"unverified")
        source = self.ask(context("quote"),"票房这次领取号是哪次聊天里我说的？原话是什么？")
        record, = source["verified_answer"]["records"]
        self.assertEqual(record["user_sentence"],"朝露票房这次领取号是 0018。")
