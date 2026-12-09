"""Bilateral retrieval properties with synthetic memories, real fusion and public serialization."""
import copy
import random
import sqlite3
import unittest
from contextlib import closing

from persona_memory.retrieval.lexical import terms
from persona_memory.retrieval.material import compact_block, deterministic_count, literal_parts, literal_window, serialize_public_item
from persona_memory.retrieval.query import build_query
from persona_memory.retrieval.relevance import fuse
from persona_memory.retrieval.selection import select

ASOF="2026-10-01T12:00:00+00:00"
BASE=dict(intent="exact",query_text="amber spindle",natural_recall=True,prefetch_eligible=True)


def card(key,speaker,body,bm=1.0,date="2026-06-01",**extra):
    memory=dict(memory_id=key,role_id="r",revision=1,status="current",storage="active",kind="fact",
                body=body,source={"ref":"ref-"+key,"speaker":speaker,"at":date+"T12:00:00+00:00"},
                speaker=speaker,evidence_refs=["ref-"+key],**extra)
    return dict(memory=memory,score=dict(tier="P1",raw=75,current=True),bm25=bm)


def select_rows(rows,cosines=None,*,spec=None,provider="ollama",phase="tool",seen=(),budget=None,**options):
    spec={**BASE,**(spec or {})}
    if cosines is None:cosines={r["memory"]["memory_id"]:.8 for r in rows}
    hits=fuse(spec,rows,cosines,provider)
    opts=dict(role_id="r",session_id="s",turn_id="q",at=ASOF,phase=phase,mode="main",hybrid_hits=hits,**options)
    return select(spec,rows,[],seen,dict(max_items=4,max_tokens=600) if budget is None else budget,opts)


def ids(result):
    return [r["memory_id"] for r in result["seen_updates"]]


def fts(rows,query):
    """Use corpus-level FTS5 scores so injection and query-shell tests also exercise lexical ranking."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("create virtual table docs using fts5(id unindexed,words)")
        db.executemany("insert into docs values(?,?)",[(r["memory"]["memory_id"]," ".join(terms(r["memory"]["body"]))) for r in rows])
        scores=dict(db.execute("select id,-bm25(docs) from docs where docs match ?",
                               (" OR ".join('"'+t+'"' for t in terms(query)),)))
    return [{**r,"bm25":scores.get(r["memory"]["memory_id"],0)} for r in rows]


class SelectionInvariants(unittest.TestCase):
    def test_I1_user_witness_is_hard_filter(self):
        rows=[card("u","user","The amber spindle is in storage.",2),
              card("a","assistant","The spindle is here.",8),card("t","third_party","The spindle is there.",8),
              card("mismatch","user","The spindle was mentioned.",8,assistant_record=True)]
        result=select_rows(rows,spec={"requires_user_witness":True})
        self.assertEqual(ids(result),["u"])
        self.assertTrue(all(x["speaker"]=="user" for x in result["public_items"]))

    def test_I2_strong_other_survives_many_long_users(self):
        rows=[card(f"u{i}","user","Amber spindle. "+"长句。" * 70,8) for i in range(8)]
        rows.append(card("a","assistant","An amber spindle was delivered.",5))
        r=select_rows(rows)
        self.assertIn("a",ids(r))
        self.assertEqual(ids(r)[0],"u0")
        self.assertEqual(r["seen_updates"][ids(r).index("a")]["lane"],"other")

    def test_I3_user_survives_five_hundred_long_assistant_cards(self):
        rows=[card(f"a{i:03}","assistant","Amber spindle. "+"rivet "*53+"end",8) for i in range(500)]
        rows.append(card("u","user","The amber spindle was collected.",4))
        r=select_rows(rows)
        self.assertIn("u",ids(r));self.assertTrue(ids(r)[0].startswith("a"))
        self.assertLessEqual(r["token_count"],600)

    def test_I4_swapping_all_speaker_labels_preserves_relative_order(self):
        rows=[card(k,s,"amber spindle "+k,n) for k,s,n in (("z","assistant",10),("m","user",9),("t","user",8),("b","assistant",7))]
        similarity={"z":.85,"m":.84,"t":.83,"b":.82}
        expected=ids(select_rows(rows,similarity))
        self.assertEqual(expected[0],"z")
        flipped=copy.deepcopy(rows)
        for r in flipped:
            m=r["memory"];m["speaker"]=m["source"]["speaker"]=("assistant" if m["speaker"]=="user" else "user")
        self.assertEqual(ids(select_rows(flipped,similarity)),expected)

    def test_I5_unrelated_injection_does_not_change_core(self):
        base=[card("a","assistant","Amber spindle on the trolley."),card("b","user","Amber spindle blueprint.")]
        noise=[card(f"n{i}","assistant","Cloudless horizon at noon.") for i in range(200)]
        def run(rows):
            cos={r["memory"]["memory_id"]:(.82 if r in base else .08) for r in rows}
            return ids(select_rows(fts(rows,BASE["query_text"]),cos))
        self.assertEqual(run(base),run(base+noise))
        self.assertEqual(set(run(base)),{"a","b"})

    def test_I6_question_shell_preserves_strong_target(self):
        for topic,prefix,distractor in (("copper lantern","Could you remind me about the ","linen napkins"),
                                        ("琥珀纺锤","能不能提醒我一下，","月台木椅")):
            rows=[card("core","assistant",topic+"。"+topic),card("other","user",distractor)]
            orders=[]
            for q in (topic+"?",prefix+topic+"?"):
                spec=build_query(q)
                rows_scored=fts(rows,q)
                result=select_rows(rows_scored,{"core":.86,"other":.09},spec=spec)
                core=next(t for t in result["trace"]["candidates"] if t["memory_id"]=="core")
                self.assertEqual(core["relevance_tier"],2)
                orders.append(ids(result))
            self.assertEqual(orders,[["core"],["core"]])

    def test_I7_updates_retain_both_dates_and_speakers(self):
        rows=[card("six","user","I store the spindle upstairs.",date="2026-06-07",event_date="2026-06-06"),
              card("eight","assistant","The spindle moved downstairs.",date="2026-08-12",event_date="2026-08-11")]
        r=select_rows(rows)
        self.assertEqual({(x["speaker"],x["spoken_date"],x["date"]) for x in r["public_items"]},
                         {("user","2026-06-07","2026-06-06"),("assistant","2026-08-12","2026-08-11")})

    def test_I8_water_filling_is_literal_bounded_and_lossless_when_possible(self):
        # Use source bytes exactly as supplied, including a long single English sentence.
        a=("cold " * 27+"Amber spindle is copper. "+"quiet " * 40)[:335]+"."
        u=("calm " * 15+"Amber spindle is bronze. "+"still " * 32)[:232]+"."
        self.assertEqual((len(a.encode()),len(u.encode())),(336,233))
        rows=[card("a","assistant",a),card("u","user",u)]
        both=select_rows(rows)
        self.assertEqual(set(ids(both)),{"a","u"})
        for key,item in zip(ids(both),both["public_items"]):
            body=literal_parts(item)[1]
            self.assertIn(body,{"a":a,"u":u}[key]);self.assertIn("Amber spindle",body)
        single=select_rows(rows[:1])["public_items"][0]
        self.assertEqual(single["text"],"〔助手发言〕"+a)
        self.assertEqual(both["token_count"],deterministic_count(compact_block(both["public_items"])))
        rng=random.Random(1129)
        for n in range(1,9):
            rows=[card(str(i),rng.choice(["assistant","user","third_party"]),"稻草。" * rng.randrange(2,85)+"琥珀纺锤就在台上。"+"竹叶。" * rng.randrange(3,45)) for i in range(n)]
            for limit in (120,320,600):
                r=select_rows(rows,spec={"query_text":"琥珀纺锤"},budget={"max_items":4,"max_tokens":limit})
                self.assertLessEqual(len(ids(r)),4);self.assertLessEqual(r["token_count"],limit)
                self.assertEqual(r["token_count"],len(compact_block(r["public_items"]).encode()))
                for k,item in zip(ids(r),r["public_items"]):
                    value=literal_parts(item)[1]
                    self.assertIn(value,rows[int(k)]["memory"]["body"])
                    self.assertIn("琥珀",value)

    def test_I8_provider_degradation_keeps_multiple_tiers_and_weak_has_no_floor(self):
        rows=[card("strong","assistant","amber spindle",10),card("marginal","user","amber",2),
              card("single","user","spindle",0)]
        for provider,expected in (("ollama",[2,2,1]),("character-ngrams",[2,1,1])):
            r=select_rows(rows,provider=provider)
            by={t["memory_id"]:t for t in r["trace"]["candidates"]}
            self.assertEqual([by[r["memory"]["memory_id"]]["relevance_tier"] for r in rows],expected)
            self.assertTrue(by["marginal"]["lex_hit"] and by["marginal"]["sem_hit"])
            self.assertEqual(by["single"]["lex_hit"],False)
        # No floor for a weak user, even when all strong candidates are assistant records.
        records=[card(str(i),"assistant","amber spool",5) for i in range(4)]+[card("weak","user","amber",0)]
        self.assertNotIn("weak",ids(select_rows(records)))

    def test_I8_sentence_context_and_word_boundaries(self):
        original="Unrelated paragraph. Dr. Lin checked 3.14 kg. Amber spindle arrived. Further comments. Extra details."
        item={"text":"〔用户发言〕"+original,"speaker":"user","date":"2026-05-11"}
        goal="Dr. Lin checked 3.14 kg. Amber spindle arrived."
        limit=len(serialize_public_item({**item,"text":"〔用户发言〕"+goal}).encode())
        self.assertEqual(literal_window(item,original,set(terms("amber spindle")),limit,deterministic_count)["text"],"〔用户发言〕"+goal)
        body="red wool "*30+"spindle "+"burnished "*28
        item={"text":body,"speaker":"user"}
        value=literal_window(item,body,{"spindle"},85,deterministic_count)["text"]
        self.assertIn("spindle",value);self.assertIn(" "+value+" "," "+body+" ")

    def test_I8_indivisible_anchor_returns_unused_space_to_other_lane(self):
        word = "x"*310
        rows=[card("fixed","assistant",word),card("user","user","短文。"*36+"主轴在仓库。"+"记录。"*22)]
        r=select_rows(rows,spec={"query_text":word+" 主轴"})
        self.assertEqual(set(ids(r)),{"fixed","user"})
        self.assertIn(word, r["public_items"][ids(r).index("fixed")]["text"])
        self.assertTrue(any("主轴" in x["text"] for x in r["public_items"]))
        # A first-ranked word that cannot possibly fit must not exclude a feasible card.
        rows[0]["memory"]["body"]="z"*730
        r=select_rows(rows,spec={"query_text":"主轴"})
        self.assertEqual(ids(r),["user"])

    def test_structured_tier_and_mmr_tier_precede_raw_rrf(self):
        rows=[card("plan","user","A saved work plan.",0),card("both","user","amber spindle",8)]
        rows[0]["working_plan"]=True
        r=select_rows(rows,{"plan":0,"both":.8},spec={"working_plan_query":True})
        self.assertEqual(ids(r)[0],"plan")
        self.assertEqual(r["trace"]["candidates"][0]["relevance_tier"],3)
        rows=[card("first","user","amber on paper"),card("both","user","amber in a tin"),
              card("weak","assistant","amber on a card")]
        signals={key:dict(rrf=rrf,direct_rrf=rrf,provider="ollama",lex_hit=True,sem_hit=sem)
                 for key,rrf,sem in (("first",.032,True),("both",.011,True),("weak",.016,False))}
        opts=dict(at=ASOF,role_id="r",mode="main",phase="tool",hybrid_hits=signals)
        r=select(BASE,rows,[],[],dict(max_items=2),opts)
        self.assertEqual(ids(r),["first","both"])

    def test_custom_serializer_and_quoted_mode_never_crop_to_manufacture_a_fit(self):
        rows=[card("only","user","amber spindle. "+"wooden peg. "*90)]
        self.assertEqual(ids(select_rows(rows,deep_serializer=lambda m,i:i["text"])),[])
        self.assertEqual(ids(select_rows(rows,spec={"quoted_utterance":"amber spindle"})),[])

    def test_strong_floor_across_prefetch_and_tool_with_legacy_seen(self):
        rows=[card(k,s,"amber spindle "+k,n) for k,s,n in (("a","assistant",9),("b","assistant",8),("u","user",7),("v","user",3))]
        spec={"assistant_recall":True}
        pre=select_rows(rows,spec=spec,phase="prefetch")
        legacy=[{k:v for k,v in x.items() if k!="lane"} for x in pre["seen_updates"]]
        tool=select_rows(rows,spec=spec,seen=legacy,budget={"used_items":2,"used_tokens":pre["token_count"]})
        self.assertEqual(ids(pre),["a","b"]);self.assertEqual(ids(tool)[0],"u")
        self.assertLessEqual(pre["token_count"]+tool["token_count"],600)

    def test_I9a_long_windows_and_short_cards(self):
        for count, short in ((14, False), (1, True)):
            rows=[card(str(i), "assistant" if i%2 else "user",
                       "Amber spindle. "+"Brass keys stay here. "*count+str(i)) for i in range(4)]
            result=select_rows(rows)
            self.assertIn(len(ids(result)), (4,) if short else (2,3))
            for key,item in zip(ids(result),result["public_items"]):
                original=rows[int(key)]["memory"]["body"]
                body=literal_parts(item)[1]
                self.assertIn(body,original)
                if short:self.assertEqual(body,original)
                else:self.assertGreaterEqual(len(body.encode()),120)

    def test_I9b_weak_cards_do_not_shorten_strong_evidence(self):
        rows=[card(k,"user",("Amber spindle. "+"Copper keeps its finish. "*15)[:280]+k,10)
              for k in ("s","w","x")]
        result=select_rows(rows,cosines={"s":.9,"w":.01,"x":.01})
        self.assertLess(len(ids(result)),3)
        self.assertEqual(literal_parts(result["public_items"][ids(result).index("s")])[1],rows[0]["memory"]["body"])

if __name__=="__main__":unittest.main()
