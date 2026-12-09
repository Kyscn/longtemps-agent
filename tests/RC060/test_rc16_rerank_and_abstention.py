"""Independent behavioral cases for literal evidence, ranking and missing referents."""
from pathlib import Path
import unittest

from persona_memory.retrieval.answer_value import (
    evolving, mentions, non_answering, query_anchors, unmatched, warning_line)
from persona_memory.retrieval.material import deterministic_count, literal_window, serialize_public_item
from test_selection_invariants import card, ids, select_rows


class Reranking(unittest.TestCase):
    def window(self, body, words, size, counter=deterministic_count):
        original = {"text":body,"speaker":"user"}
        result = literal_window(original, body, set(words), size, counter)
        self.assertIn(result["text"],body)
        self.assertLessEqual(counter(serialize_public_item(result)),size)
        return result["text"]

    def test_I12a_substantive_answer_beats_query_echo(self):
        text = "Did the new ceramic glaze pass inspection? The glaze passed. An unrelated delivery came later."
        size = len(serialize_public_item({"text":"The glaze passed.","speaker":"user"}).encode())
        self.assertEqual(self.window(text,["did","the","new","ceramic","glaze","inspection"],size),"The glaze passed.")

    def test_I12a_dense_literal_words_values_and_custom_counter(self):
        text = "Glaze "+"and the "*18+"ceramic glaze yield: 37.5% at inspection."
        result = self.window(text,["the","and","ceramic","glaze","yield","at"],75)
        self.assertIn("ceramic glaze yield: 37.5%",result)
        self.assertFalse(result.rstrip().endswith(" at"))
        text = "日期 "+"木片"*30+"烘焙温度在2025年11月9日确定。"
        result = self.window(text,["烘焙","温度","的","在"],47,len)
        self.assertIn("烘焙温度",result)
        self.assertIn("2025年11月9日",result)

    def test_I12b_non_answering_soft_floor_and_original_question(self):
        row = {"user_record":True,"body":"Please write a cheerful verse"}
        self.assertTrue(non_answering(row,"How did the poem end?"))
        self.assertFalse(non_answering(row,"What did I ask?"))
        self.assertFalse(non_answering({**row,"body":"Write down the 52 cm length."},"Where is it?"))
        self.assertTrue(non_answering({"body":"早安！你需要帮助吗？"},"那块木头呢？"))
        self.assertFalse(non_answering({"body":"需要木头吗？木头在门外。"},"木头呢？"))
        query = {"query_text":"Where is the ceramic glaze?"}
        rows = [card("ask","assistant","Where is the ceramic glaze?",9),
                card("u","user","I keep the ceramic glaze on the shelf.",8)]
        self.assertEqual(ids(select_rows(rows,spec=query,budget={"max_items":1,"max_tokens":600})),["u"])
        self.assertEqual(ids(select_rows(rows[:1],spec=query)),["ask"])
        value=next(t for t in select_rows(rows,spec=query)["trace"]["candidates"] if t["memory_id"]=="ask")
        self.assertFalse(value["lane_floor_eligible"])

    def test_I12c_current_same_subject_and_cross_date(self):
        rows=[card("old","user","The kiln holds 40 bowls.",4,date="2026-05-02"),
              card("new","user","The kiln holds 46 bowls.",4,date="2026-08-02"),
              card("off","user","Tickets for a lecture are available.",0,date="2026-09-01")]
        r=select_rows(rows,{"old":.85,"new":.849,"off":.1},spec={"query_text":"How many bowls does the kiln hold now?"})
        self.assertEqual(ids(r)[:2],["new","old"])
        from types import SimpleNamespace
        left,right=(SimpleNamespace(memory=row["memory"],rel_tier=2) for row in rows[:2])
        self.assertTrue(evolving(left,right))
        right.rel_tier=1
        self.assertFalse(evolving(left,right))

    def test_I12d_anchor_shapes_plural_presence_and_empty(self):
        self.assertEqual(query_anchors("Where did I leave my BlueJot?"),("BlueJot",))
        self.assertEqual(query_anchors("我把 Norwick 的钥匙放哪里了？"),("Norwick",))
        self.assertEqual(query_anchors("How many polished marbles did I bring?"),("marbles",))
        self.assertEqual(query_anchors("我的陶罐叫什么名字？"),("陶罐",))
        self.assertFalse(query_anchors("How many days did I spend there on Monday?"))
        self.assertFalse(query_anchors("我的职业是什么？"))
        self.assertTrue(mentions("marbles","One marble rolled away."))
        self.assertFalse(mentions("marble","marblewood"))
        q="What color is my kettle?"
        self.assertEqual(unmatched(q,[]),[])
        self.assertEqual(unmatched(q,[{"text":"One pot."}]),["kettle"])
        self.assertEqual(unmatched(q,[{"text":"One pot."}],"Kettles are red."),[])
        self.assertTrue(warning_line(q,["kettle"]).startswith("Note:"))
        self.assertTrue(warning_line("我的陶罐呢？",["陶罐"]).startswith("注意："))

    def test_I12d_warning_refits_same_cards_and_public_literal(self):
        rows=[card("a","user","The ceramic glaze is purple. "+"orange "*35,5),
              card("b","assistant","The ceramic glaze is blue. "+"yellow "*34,5)]
        spec={"query_text":"Where is the ceramic glaze from Norwick?"}
        short=select_rows(rows,spec=spec)
        found=select_rows(rows,spec=spec,anchor_background="Norwick pottery")
        self.assertEqual(ids(short),ids(found))
        self.assertEqual(short["unmatched_anchors"],["Norwick"])
        self.assertFalse(found.get("unmatched_anchors"))
        for row,item in zip(short["seen_updates"],short["public_items"]):
            source=next(r["memory"]["body"] for r in rows if r["memory"]["memory_id"]==row["memory_id"])
            self.assertIn(item["text"].removeprefix("〔助手发言〕"),source)

    def test_I12d_neighboring_identifier_keeps_literal_source(self):
        from persona_memory.retrieval.answer_value import identifier_context
        raw="My canoe's name is Cirrus, and she is easy to steer. I keep her in the shed."
        q="What is the name of my dinghy?"
        result=identifier_context(q,raw)
        self.assertIn(result,raw)
        self.assertTrue(result.strip())
        self.assertNotIn("Cirrus",result)
        self.assertEqual(identifier_context("Where is my dinghy?",raw),raw)
        self.assertTrue(mentions("canoes","The canoe's sail was patched."))
        self.assertFalse(query_anchors("How many days ago did we meet?"))
        self.assertFalse(query_anchors('Did “The Silver Boat” discuss Rapid Folding (RF)?'))

    def test_I12c_independent_measurements_in_one_session(self):
        from types import SimpleNamespace
        rows=[card("x","user","The kiln takes 43 minutes."),card("y","user","The kiln takes 49 minutes.")]
        for c in rows:c["memory"]["source"]["session_id"]="studio"
        pair=[SimpleNamespace(memory=c["memory"],rel_tier=2) for c in rows]
        self.assertTrue(evolving(*pair))
        pair[1].memory["source"]=pair[0].memory["source"]
        pair[1].memory["evidence_refs"]=pair[0].memory["evidence_refs"]
        self.assertFalse(evolving(*pair))

    def test_I12a_named_section_includes_following_value(self):
        body="Overview:\nThe loom is on the left.\nMeasurements:\n18 mm across the shuttle.\nBackground:\n"+"history "*60
        result=self.window(body,["measurements","loom"],78)
        self.assertIn("Measurements:\n18 mm",result)

    def test_I12c_distinct_user_value_precedes_same_turn_acknowledgement(self):
        rows=[card("old","user","I counted 13 ceramic bowls on the shelf.",12),
              card("echo","assistant","You counted 13 ceramic bowls on the shelf.",9),
              card("new","user","I now count 19 ceramic bowls on the shelf.",5,date="2026-07-03")]
        for position,row in enumerate(rows):
            m=row["memory"]
            m["source"].update(session_id="studio",turn_id="first" if position<2 else "next")
            m["source"][m["speaker"]+"_event_ref"]=m["source"]["ref"]
        opts={"spec":{"query_text":"How many ceramic bowls are on my shelf?"}}
        scores={"old":.91,"echo":.90,"new":.54}
        found=ids(select_rows(rows,scores,**opts))
        self.assertEqual(found[:2],["old","new"])
        rows[1]["memory"]["source"]["turn_id"]="independent"
        self.assertIn("echo",ids(select_rows(rows,scores,**opts))[:2])

    def test_I12c_historical_frequency_requires_an_interval(self):
        from persona_memory.retrieval.answer_value import measurements
        q="How often did I swim previously?"
        self.assertFalse(measurements(q,"I plan to swim this Sunday.")[1])
        self.assertTrue(measurements(q,"I swim weekly.")[1])
        self.assertTrue(measurements(q,"I swim on Tuesdays and Thursdays.")[1])

    def test_I12a_dense_minimum_cannot_cut_the_winning_sentence_at_the_copula(self):
        from persona_memory.retrieval.lexical import terms
        answer="乔师傅的工艺是用两层青釉交错覆盖。"
        text="乔师傅刚开了新窑。"+"窗边总有新陶器。"*8+answer+"旁边还有刚出炉的瓦片。"*8
        item={"text":text,"speaker":"user"}
        value=literal_window(item,text,set(terms("乔师傅的工艺是什么？")),220,deterministic_count,minimum_only=True,min_body_bytes=120)
        self.assertIn(answer,value["text"])
        self.assertIn(value["text"],text)
        self.assertGreaterEqual(len(value["text"].encode()),120)

    def test_I12_rules_do_not_embed_benchmark_examples(self):
        root=Path(__file__).resolve().parents[2]
        for name in ("answer_value.py","selection.py","material.py"):
            code=(root/"persona_memory/retrieval"/name).read_text("utf8")
            for token in ("352ab8bd","eaca4986","Shinjuku","Harajuku","iPad","football","baseball","HAMT","20%","赵丽","梁欣","蔡秀英","头衔"):
                self.assertNotIn(token,code)
