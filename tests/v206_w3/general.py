"""Independent adversarial examples. Synthetic sources and local deterministic encoders."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"tests"/p) for p in ("v206_w1","v205_w3","v206_bench")]+[str(ROOT)]
import resource_limit
from w3_fixture import Fixture,OPEN
from persona_memory.app.runtime_authority import _key
from persona_memory.app.service import Service
from persona_memory.ledger.recall_request import parse_request,retrieval_intent
from persona_memory.ledger.relations import place_witness
from persona_memory.app.self_facts import mood_question
from worker import execute
from scorer import result,materials,saved


def play(rows,mode=True):
    return execute(dict(rows=[dict(session="studio",at=1790000000+20*i,**x)
                    for i,x in enumerate(rows)],mode=mode,delay=True))["turns"]


class Checks(Fixture):
    def test_1_managed_binding(self):
        for backend in ("ledger","legacy"):
            with TemporaryDirectory() as tmp:
                path=Path(tmp)/"authority.json"
                ticket=dict(runtime_id="boot",global_generation=1,role_generation=0,session_generation=0,turn_generation=0)
                doc=dict(runtime_id="boot",global_generation=1,enabled=True,privacyMode=False,recall_backend=backend,
                    roles={_key("r"):dict(role_generation=0,autoConsolidate=True,localOnlyMode=False)},sessions={},turns={})
                path.write_text(json.dumps(doc))
                c=dict(**OPEN,role_id="r",session_id="room",turn_id="one",origin="main",runtime=ticket)
                with patch.dict(os.environ,LONGTEMPS_AUTH_FILE=str(path),LONGTEMPS_RUNTIME="boot"), \
                     Service(Path(tmp)/"db",Path(tmp)/"roles") as s:
                    def call(method,**payload):
                        return s.handle(dict(type="request",contract="1.0",request_id="example",
                                             method=method,context=c,payload=payload))
                    ref=dict(user_event_ref="input")
                    self.assertEqual(call("ledger.privacy",text="早安")["result"]["recall_gate"]["intent"],"QUIET")
                    with patch("persona_memory.app.conversation.select_public",side_effect=AssertionError), \
                         patch("persona_memory.app.hot_memory.read_snapshot",side_effect=AssertionError):
                        for _ in range(2):
                            answer=call("turn.prepare",**ref,user_text="早安",with_inner_state=True,defer_emotion=True,recent_public=[])
                            self.assertTrue(answer["ok"],answer)
                    call("ledger.privacy",text="")
                    call("ledger.privacy",text="以前装修花了多少钱？")
                    self.assertEqual(s.events["r","room","one"]["delivery"]["intent"],"QUIET")
                    challenge=dict(asked_key="装修",entities=["装修"],scene_cues=["价格"],intent="exact",force_recall=True)
                    with patch("persona_memory.app.conversation.query") as legacy, \
                         patch("persona_memory.app.modes.prepare") as prep, \
                         patch("persona_memory.ledger.StageManager.prepare_recall") as stage:
                        for action in ("memory.query","recall.prepare"):
                            res=call(action,**ref,query=challenge)
                            self.assertTrue(res["ok"] and not any(res["result"].values()))
                        for text in ("早安","以前装修花了多少钱？"):
                            res=call("ledger.prepare_cue",**ref,text=text,recall_mode="hybrid",**challenge)
                            self.assertTrue(not res["ok"] or res["result"]["mode"]=="RECALL_SILENT")
                        for mocked in (legacy,prep,stage):
                            mocked.assert_not_called()
                    self.assertFalse(call("turn.prepare",**ref,user_text="以前装修花了多少钱？",recent_public=[])["ok"])

    def test_1_companion(self):
        for mode in (True,False):
            turns=play([dict(text="风铃挂在蓝棚旁。"),dict(text="今天听到风铃我好难过，陪陪我吧。"),
                        dict(text="我现在不想活了。")],mode)
            self.assertTrue(all(saved(t) for t in turns))
            self.assertNotIn("蓝棚",materials(turns[1]))
            self.assertIn("关怀",materials(turns[-1]))
            self.assertIn("情绪",materials(turns[1]))
        self.assertIsNotNone(mood_question("你今天心情怎么样？"))
        self.assertEqual(retrieval_intent(parse_request("我好难过，之前我把风铃放在哪里了？")).trigger,"RECALL")

    def test_2_attribution(self):
        self.put("a","我把风铃收在走廊里。")
        self.put("b","我姐姐把风铃放在壁炉边。")
        self.assertEqual(self.ask("风铃，我姐姐自己放哪儿？").proof_ids,("b",))
        self.assertFalse(self.ask("风铃，我姨妈放在哪儿？").proof_ids)
        self.assertEqual(self.ask("风铃，我本人放在哪儿？").proof_ids,("a",))

    def test_3_changes(self):
        self.put("a","曲林的航标灯起初我放在南墙边。")
        self.put("b","更正，航标灯移到厨房里。",session="room")
        self.put("c","撤回刚才的更正，航标灯还在南墙边。",session="next")
        self.assertEqual(self.ask("最早曲林的航标灯我放在哪里？").proof_ids,("a",))
        self.assertEqual(set(self.ask("曲林的航标灯改过什么？").proof_ids),{"a","b","c"})
        self.assertEqual(self.ask("撤回后曲林的航标灯留在哪里？").proof_ids,("c",))
        self.put("d","更正，它改放在前台。",session="last")
        self.assertNotIn("前台",self.ask("曲林的航标灯如今我放哪里？").text)
        self.hide("c")
        self.assertNotIn("c",self.ask("曲林的航标灯如今我放哪里？").proof_ids)

    def test_3_different_people(self):
        self.put("a","我把雨鞋放在露台边。")
        self.put("b","我姐姐把雨鞋放在餐桌下。")
        self.put("c","更正，雨鞋移到东墙边。",session="other")
        self.assertNotIn("东墙",self.ask("雨鞋，我姐姐自己放在哪里？").text)

    def test_3_ambiguous_owner(self):
        self.put("first","范宁的星图起初我放在门口。")
        self.put("second","阿森的星图起初我放在库房里。")
        self.put("change","更正，星图挪到看台边。",session="other")
        self.assertFalse(self.ask("范宁的星图如今我挪到哪里？").proof_ids)

    def test_4_places(self):
        self.put("same","周三我把素描本放在阶梯旁。")
        self.put("different","周二我把素描本放在草地上。")
        self.assertEqual(self.ask("周三我把素描本放在哪里？").proof_ids,("same",))
        self.assertTrue(place_witness("从哪里出发？","从岛城出发，到北站。"))
        self.assertFalse(place_witness("从哪儿出发？","已经到北站。"))
        self.assertTrue(place_witness("目的地在哪里？","从西仓出发，到北站。"))
        self.assertFalse(place_witness("目的地在哪里？","从西仓出发。"))
        self.assertTrue(place_witness("我在哪借的？","我在阅览室门口借了图册。"))
        self.assertFalse(place_witness("我在哪借的？","我在桥边散步，借了图册。"))
        for x in ("我在想办法。","我在考虑换工作。","在此之前我看过了。"):
            self.assertFalse(place_witness("地点在哪里？",x))

    def test_5_drawer(self):
        rows=[dict(text="我把海螺放在橱窗边。",reply="我建议放在书架旁。")]
        q=dict(text="海螺，你建议放哪儿？")
        trial=play(rows+[q])[-1]
        self.assertIn("助手原文",materials(trial))
        self.assertIn("书架",materials(trial))
        asked=play([dict(text="海螺放哪儿合适？",reply="我建议放在书架旁。"),q])[-1]
        self.assertIn("书架",materials(asked))
        proof=result(asked,"ledger.prepare_cue")
        self.assertEqual(len(proof["proof_ids"]),1)
        self.assertEqual(len(proof["context_ids"]),1)
        for more in ([dict(text="我没采纳。"),dict(text="我后来把海螺放在哪里了？")],
                     [dict(text="海螺我还在想。",reply="我建议放在茶几旁。"),q]):
            self.assertNotIn("书架",materials(play(rows+more)[-1]))
        self.assertNotIn("书架",materials(play([dict(text="海螺和灯罩收好了。",reply="我建议放在书架旁。"),q])[-1]))

    def test_5_revocation(self):
        from persona_memory.ledger.attribution import drawer
        from persona_memory.ledger.disclosure import ReadFrame
        from persona_memory.ledger.claims import ReadPurpose
        with TemporaryDirectory() as tmp,Service(Path(tmp)/"sample",Path(tmp)/"roles") as s:
            c=dict(**OPEN,role_id="r",session_id="s",turn_id="t",origin="main")
            def call(method,**payload):
                out=s.handle(dict(type="request",contract="1.0",request_id="check",method=method,
                                  context=c,payload=payload))
                self.assertTrue(out["ok"],out)
            raw="我把海螺放在橱窗边。"
            call("turn.append",user_event_ref="ref",user_text=raw,assistant_event_ref="reply",public=True,
                 assistant_text="我建议放在书架旁。",completed_at="2026-01-01T00:00:00+00:00",op_id="save")
            call("ledger.ingest_turn",op_id="span",text=raw,created_at=1790000000)
            def replies():
                with s.store._transaction() as db:
                    f=ReadFrame(db,"r",2000000000,2000000000,session_id="s",**OPEN)
                    a=ReadFrame(db,"r",2000000000,2000000000,session_id="s",purpose=ReadPurpose.ASSISTANT,**OPEN)
                    a.reader_user="local-user"
                    return list(drawer(a,{v.turn_id:v for v in f.authorized_spans()},[]))
            self.assertEqual(len(replies()),1)
            call("ledger.forget_entity",op_id="remove",entity_key="海螺",mode="disable")
            self.assertFalse(replies())

    def test_6_tool_conflict(self):
        rows=[dict(text="我把茶巾收在抽斗里。",tool="青苔周刊推荐放在篮筐旁。",reply="我建议放在阳台。")]
        result_turn=play(rows+[dict(text="青苔周刊推荐把茶巾放哪里？")])[-1]
        self.assertIn("篮筐",materials(result_turn))
        self.assertNotRegex(materials(result_turn),"抽斗|阳台")
        self.assertEqual(result(result_turn,"ledger.prepare_cue")["evidence_status"],"EXTERNAL_REFERENCE_ONLY")
        self.put("ext","文章写道：“我在山村买了紫砂杯。”")
        self.assertNotIn("紫砂杯",self.ask("我在山村买了什么？").text)

    def test_7_late_and_middle(self):
        rng=random.Random(813)
        for i in range(90):
            self.put(str(i),rng.choice(["晾晒时我把手绢放在石阶边。","我在东亭旁碰到手绢。","阿祥买的画册我放在东亭旁。"]))
        self.put("goal","阿祥寄来的手绢我收在角柜里。")
        q="阿祥寄来的手绢我放在哪里？"
        self.assertEqual(self.ask(q).proof_ids,("goal",))
        for i in range(90):
            self.put("later"+str(i),"擦窗时手绢掉到西墙边。")
        self.assertEqual(self.ask(q).proof_ids,("goal",))

    def test_8_semantic(self):
        self.put("t","测距仪藏于阁楼内。")
        self.put("d","花盆摆在厨房里。")
        q="上回比对宽度的那件工具被我搁哪儿了？"
        def encoder(batch):
            return [[1.,0.] if s==q or "测距仪" in s else [0.,1.] for s in batch]
        self.assertEqual(parse_request(q).requested_fields,{"place"})
        from persona_memory.ledger.hybrid_recall import _tokens
        self.assertFalse(_tokens(q) & _tokens("测距仪藏于阁楼内。"))
        self.db.sync_index("r",encoder,"controlled")
        self.assertEqual(self.ask(q,embedder=encoder,model_space="controlled").proof_ids,("t",))
        def fail(_):
            raise TimeoutError
        self.assertFalse(self.ask(q,embedder=fail,model_space="controlled").proof_ids)
        self.assertEqual(self.trace["retrieval_status"],"DEGRADED_LEXICAL")
        self.assertFalse(self.ask("我把旧皮箱移到哪里？",embedder=lambda xs:[[1.,0.]]*len(xs),model_space="controlled").proof_ids)
        for description in ("量长度","比划尺寸"):
            self.assertNotIn("size",parse_request("之前"+description+"的那玩意儿放哪里？").requested_fields)

    def test_9_fields_and_budget(self):
        self.put("f","蓝釉瓶九点在古董店买的。")
        q="蓝釉瓶几点在哪买的，价格多少？"
        cue=self.ask(q,field_status=True)
        self.assertEqual(cue.evidence_status,"INCOMPLETE_EVIDENCE")
        self.assertIn("价格",cue.text)
        self.assertNotIn("未确认字段为地点",cue.text)
        self.assertLessEqual(len(cue.text.encode()),600)
        self.assertFalse(self.ask(q,field_status=True,byte_budget=10).proof_ids)
        subprocess.run(["node","tests/v206_w3/guard.mjs"],check=True,timeout=30)


if __name__=="__main__":
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Checks)
    names=[t._testMethodName for t in suite]
    outcome=unittest.TextTestRunner(verbosity=2).run(suite)
    if not outcome.wasSuccessful():
        sys.exit(1)
    print(json.dumps({i:[n[7:] for n in names if int(n[5])==i] for i in range(1,10)}))
