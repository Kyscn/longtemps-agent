import json
import unittest

import test_fast_route_and_hot_memory as fast
import test_network_retrieval_rc5 as base
from persona_memory.app.assistant_records import chunks
from persona_memory.app.common import change
from persona_memory.app.role_catalog import RoleCatalog, _role_tables
from persona_memory.retrieval.query import build_query
from persona_memory.retrieval.material import render


class RevisionNine(unittest.TestCase):
    setUp = base.PublicRetrieval.setUp
    open_service = fast.FastMemoryTests.open_service
    rpc = fast.FastMemoryTests.rpc
    prepare = fast.FastMemoryTests.prepare
    finish = fast.FastMemoryTests.finish
    memory = base.PublicRetrieval.memory
    write = base.PublicRetrieval.write
    flag = base.PublicRetrieval.flag

    def observe(self, ref, question):
        ctx, result = self.prepare(ref, question, session_id=ref)
        return ctx, {"question":question, "items":result["public_items"], "trace":self.fg.last_trace}

    def test_open_advice_and_silence(self):
        self.memory("instrument","我挑吉他时喜欢轻薄的琴颈。",kind="preference")
        self.memory("mobile","我买手机配件更看重防滑。",kind="preference")
        probes=[]
        for index,(q,word) in enumerate([("关于挑选新吉他，有什么建议吗？","琴颈"),
                ("你能为我推荐一些实用的手机配件吗？","防滑"),
                ("你好呀。",None),("请编一首关于吉他的诗。",None),("假如我有吉他，该怎么选？",None)]):
            _, hit=self.observe("probe-"+str(index),q)
            probes.append(hit)
            if word:
                self.assertIn(word,str(hit["items"]))
                self.assertNotEqual(hit["trace"].get("decision"),"not_recognized_open_question")
            else:
                self.assertFalse(hit["items"])
        print("RC9_ADVICE",json.dumps(probes,ensure_ascii=False))

    def test_named_field_without_attributes_in_both_phases(self):
        self.memory("bio","林嘉的国籍是法国。")
        self.memory("other","方安的国籍是英国。")
        c, hit=self.observe("bio-pre","林嘉的国籍是什么？")
        self.assertIn("法国",str(hit["items"]))
        self.assertNotIn("英国",str(hit["items"]))
        c={**self.ctx,"turn_id":"bio-tool","session_id":"tool"}
        # Register a fresh real user event without spending any material on prefetch.
        self.fg.register(self.fg.context(c,"turn.prepare"),dict(user_event_ref="bio-tool",user_text="林嘉的国籍是什么？"))
        result=self.rpc(self.fg,"memory.query",c,user_event_ref="bio-tool",query={})
        self.assertIn("法国",str(result["public_items"]))
        print("RC9_FIELD",json.dumps({"prefetch":hit,"tool":result,"trace":self.fg.last_trace},ensure_ascii=False))

    def test_days_come_from_separate_sources(self):
        detail={"grade":2,"field_keys":["body"]}
        for text,stamp in [("我今天刚去完活动。","2022-03-09"),("我把旧运动鞋放床下。","2023-01-10"),
                           ("我把旧运动鞋放鞋架。","2023-04-15")]:
            row={"body":text,"source":{"speaker":"user","at":stamp+"T12:00:00+08:00"}}
            item,_=render(row,detail,{},[])
            self.assertEqual(item["spoken_date"],stamp)
            self.assertNotIn("date",item)
            self.assertNotIn("event_date",row)
        item,_=render({"body":"静态说明","event_date":"2022-02-30"},detail,{},[])
        self.assertFalse({"date","spoken_date"}&item.keys())

    def test_assistant_transcript_witness_and_lifecycle(self):
        question="练琴时手指如何放松？"
        ctx,_=self.prepare("advice",question)
        answer="我推荐先用空弦练习，再慢慢加入左手指法。"
        payload=dict(op_id="append-advice",user_event_ref="advice",user_text=question,public=True,
                     assistant_event_ref="advice-reply",assistant_text=answer,completed_at=self.now)
        committed=self.rpc(self.fg,"turn.append",ctx,**payload)
        rows=self.fg.store.records(ctx,"memories")
        self.assertEqual(len(rows),1)
        mid,card=next(iter(rows.items()))
        self.assertEqual((card["owner_role"],card["speaker"],card["source"]["speaker"]),("assistant",)*3)
        self.assertEqual(card["evidence_refs"],["advice-reply"])
        self.assertNotIn("advice-reply",self.fg.store.records(ctx,"evidence"))
        self.assertNotIn("entry_role",card)
        self.assertTrue(self.rpc(self.fg,"turn.append",ctx,**payload)["duplicate"])
        _,hit=self.observe("recall","你上次给我推荐了什么？")
        self.assertEqual(hit["items"][0]["text"],"〔助手发言〕"+answer)
        self.assertEqual(hit["items"][0]["spoken_date"],self.now[:10])
        q="我亲口说过什么？"
        self.assertTrue(build_query(q)["requires_user_witness"])
        _,witness=self.observe("witness",q)
        self.assertEqual(witness["items"],[])
        masks={}
        for n,target in enumerate((mid,"advice","advice-reply",committed["turn_ref"])):
            self.write([self.flag(target,mute=True)])
            _,v=self.observe("muted-"+str(n),"你上次给我推荐了什么？")
            self.assertFalse(v["items"])
            masks[target]=len(v["items"])
            self.write([self.flag(target,mute=False)])
        _,result=self.prepare("record-other","你上次给我推荐了什么？",project_id="unrelated")
        self.assertFalse(result["public_items"])
        witness_spec=build_query("我亲口说过什么？")
        candidates=self.fg.store.active_candidates(ctx,{**witness_spec,"natural_recall":True},self.now)
        self.assertNotIn(mid,[r["memory"]["memory_id"] for r in candidates])
        for tag,key in [("memories",mid),("turns",committed["turn_ref"])]:
            value=self.fg.store.records(ctx,tag)[key]
            self.write([{"collection":tag,"key":key,"operation":"retire","value":{}}])
            _,retired=self.observe("revoke-"+tag,"你上次给我推荐了什么？")
            self.assertFalse(retired["items"])
            masks["revoked-"+tag]=len(retired["items"])
            self.write([change(tag,key,value)])
        cat=RoleCatalog(self.fg,ctx["role_id"])
        warn=cat.call(dict(action="warn",id=ctx["role_id"],revision=cat.call({"action":"list"})["revision"]))
        cat.call(dict(action="delete",id=ctx["role_id"],token=warn["token"],name=warn["name"]))
        with self.fg.store._transaction() as db:
            counts={t:db.execute('SELECT count(*) FROM "'+t+'" WHERE role=?',(ctx["role_id"],)).fetchone()[0]
                    for t in _role_tables(db)}
            self.assertFalse(any(counts.values()))
        print("RC9_ASSISTANT",json.dumps({"card":card,"recall":hit,"user_witness":witness,"mute":masks,
                                           "role_rows_after_delete":counts},ensure_ascii=False))

    def test_rc12_chunk_budget_drawer_and_user_slot(self):
        words="我把包装材料放在库房东边的蓝柜。"
        self.memory("supply",words,source={"speaker":"user"})
        reply=" ".join(f"{i}. 包装材料可以分成几种规格；给每个储物格贴上标签，再按编号取用。" for i in range(18))
        ctx={**self.ctx,"turn_id":"long-advice"}
        self.rpc(self.fg,"turn.append",ctx,op_id="long-advice",user_event_ref="long-question",
                 user_text="如何存放包装材料？",assistant_event_ref="long-answer",
                 assistant_text=reply,completed_at=self.now,public=True)
        cards=[m for m in self.fg.store.records(ctx,"memories").values() if m.get("assistant_record")]
        self.assertEqual(len(cards),4)
        self.assertTrue(all(m["body"] in reply and len(m["body"].encode())<=336 for m in cards))
        with self.fg.store._transaction() as db:
            self.assertEqual(db.execute("SELECT assistant_text FROM assistant_speech_drawer WHERE assistant_event_ref=?",
                                        ("long-answer",)).fetchone()[0],reply)
        _,hit=self.observe("ordinary-supply","以前聊过的包装材料放在哪里？")
        self.assertTrue(any(words in r["text"] for r in hit["items"]),hit["items"])
        self.assertLessEqual(sum(r.get("speaker")=="assistant" for r in hit["items"]),1)
        self.assertEqual(list(chunks("## OK!")),[])
        self.assertEqual(list(chunks("每层都要贴好标签。最后记下日期。")),["每层都要贴好标签。最后记下日期。"])

    def test_prior_advice_without_a_repeated_recommendation_verb(self):
        for i,answer in enumerate(("先看目录，把相同主题的书摆在一排。","先把书脊朝外，然后给每一层贴上分类标签。")):
            ref="shelf-"+str(i)
            self.now="2026-12-0"+str(2+i)+"T12:00:00+08:00"
            self.rpc(self.fg,"turn.append",{**self.ctx,"turn_id":ref},op_id=ref,user_event_ref=ref,
                     user_text="整理书架有什么建议？",assistant_event_ref=ref+"-a",assistant_text=answer,
                     completed_at=self.now,public=True)
        _,hit=self.observe("later-shelf","你上次给我推荐了什么？")
        self.assertEqual([v["text"] for v in hit["items"]],["〔助手发言〕"+answer])

    def test_substantive_public_replies_only(self):
        for index,(reply,options) in enumerate([("你好呀。",{}),("眼下没有核实到可以确认的信息。",{}),
            ("我推荐先用空弦练习再加入左手指法。",{"public":False}),
            ("我推荐先用空弦练习再加入左手指法。",{"sensitive":True})]):
            ref="excluded-"+str(index)
            self.rpc(self.fg,"turn.append",{**self.ctx,"turn_id":ref},op_id=ref,user_event_ref=ref,
                     user_text="怎么练？",assistant_event_ref=ref+"-a",assistant_text=reply,completed_at=self.now,**{"public":True,**options})
        self.assertFalse(self.fg.store.records(self.ctx,"memories"))
        text="中🙂"*120+"。第二段也有具体建议。"
        pieces=list(chunks(text))
        self.assertEqual("".join(pieces),text)
        self.assertTrue(all(len(p.encode())<=336 for p in pieces))
