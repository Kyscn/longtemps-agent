"""Exercise authorized dialogue ordering and the final foreground slot & byte allocator."""
import unittest

import test_user_records_rc14 as public_rpc
from test_rc17_compact_delivery import compare_wire
from test_selection_invariants import BASE, card, ids, select_rows
from persona_memory.app.common import change
from persona_memory.retrieval.adjacency import asking_seed, find_pairs, session_slot_key
from persona_memory.retrieval.selection import select


def sourced(key, speaker, body, session, turn, score=1):
    row = card(key, speaker, body, score)
    mem = row["memory"]
    mem["source"].update(session_id=session, turn_id=turn)
    mem["user_record" if speaker == "user" else "assistant_record"] = True
    return row


class Adjacent(unittest.TestCase):
    def setUp(self):
        self.host = public_rpc.UserRecords()
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)
        self.ctx = self.host.ctx

    def order(self):
        return self.host.store.dialogue_turn_order(self.ctx, {"s"})

    def prepare_rows(self):
        query = {**BASE, "query_text":"amber spindle"}
        return self.host.store.active_candidates(self.ctx, query, self.ctx["at"])

    def pair(self, rows, seed, spec=None):
        return find_pairs(rows, {seed:{"rrf":.8}}, spec or BASE, self.ctx, self.host.store.dialogue_turn_order)

    def append_three(self):
        self.host.append("I just opened the workshop for today.", answer="Would you like to visit the weaving exhibit?")
        self.host.append("I would love to go together tomorrow morning.")
        self.host.append("I had a different plan for Thursday afternoon.")
        rows = self.prepare_rows()
        def pick(turn, speaker):
            return next(r["memory"]["memory_id"] for r in rows if r["memory"]["source"]["turn_id"]==turn and r["memory"]["source"]["speaker"]==speaker)
        return rows, pick("1","assistant"), pick("2","user"), pick("3","user")

    def test_assistant_to_next_user_and_answer_first_when_only_one_slot(self):
        rows, seed, answer, later = self.append_three()
        pairs=self.pair(rows,seed)
        self.assertEqual(pairs,{answer:seed})
        opts={**self.ctx, "phase":"tool","mode":"main", "adjacent_pairs":pairs,
              "hybrid_hits":{seed:{"rrf":.8,"lex_hit":True,"sem_hit":True,"provider":"ollama"}}}
        for cap in (1,2):
            result=select(BASE,rows,[],[],{"max_items":cap,"max_tokens":600},opts)
            self.assertEqual(ids(result),[answer,seed][:cap])
            self.assertEqual([r["speaker"] for r in result["public_items"]],["user","assistant"][:cap])
            self.assertTrue(all("spoken_date" in r for r in result["public_items"]))
            trace={r["memory_id"]:r for r in result["trace"]["candidates"]}
            self.assertEqual(trace[answer]["adjacent_answer_of"],seed)
            self.assertGreaterEqual(trace[answer]["relevance_tier"],trace[seed]["relevance_tier"])
        result=select(BASE,rows,[],[],{"max_items":4,"max_tokens":139},opts)
        self.assertIn(answer,ids(result));self.assertNotIn(seed,ids(result))

    def test_user_to_same_turn_assistant_and_user_witness(self):
        self.host.append("Would you be able to explain the process for sizing the threads in my weaving project?",
                         answer="I suggest soaking the threads in the starch bath and letting them dry.")
        rows=self.prepare_rows()
        seed=next(r["memory"]["memory_id"] for r in rows if r["memory"].get("user_record"))
        ans=next(r["memory"]["memory_id"] for r in rows if r["memory"].get("assistant_record"))
        self.assertEqual(self.pair(rows,seed),{ans:seed})
        self.assertEqual(self.pair(rows,seed,{**BASE,"requires_user_witness":True}),{})
        actual=self.host.store.active_candidates(self.ctx,{**BASE,"requires_user_witness":True},self.ctx["at"])
        self.assertNotIn(ans,[r["memory"]["memory_id"] for r in actual])

    def test_muted_middle_turn_cannot_be_skipped(self):
        before,seed,answer,later=self.append_three()
        self.host.save([change("feedback","muted",dict(target=answer,user_id="u",mute=True))])
        rows=self.prepare_rows()
        self.assertIn(later,[r["memory"]["memory_id"] for r in rows])
        self.assertNotIn(answer,[r["memory"]["memory_id"] for r in rows])
        self.assertFalse(self.pair(rows,seed))

    def test_private_middle_can_never_bridge_to_later(self):
        rows,seed,answer,later=self.append_three()
        key,turn=next((key,t) for key,t in self.host.store.records(self.ctx,"turns").items() if t["turn_id"]=="2")
        for flags in ({"local_only":True},{"private":True},{"sensitive":True},{"public":False},{"user_record_public":False},
                      {"project_id":"another-studio"},{"status":"revoked"}):
            with self.subTest(flags=flags):
                self.host.save([change("turns",key,{**turn,**flags})])
                self.assertIsNone(self.order()[("s","1")])
                self.assertFalse(self.pair(rows,seed))
        for k in ("sensitive","private","local_only"):
            corrupted=[{**r,"memory":{**r["memory"],k:True}} if r["memory"]["memory_id"]==answer else r for r in rows]
            self.host.save([change("turns",key,turn)])
            self.assertFalse(self.pair(corrupted,seed))

    def test_future_and_out_of_order_clock_ties(self):
        rows,seed,answer,later=self.append_three()
        ctx={**self.ctx,"at":"2026-10-01T11:59:59+00:00"}
        self.assertFalse(find_pairs(rows,{seed:{"rrf":1}},BASE,ctx,self.host.store.dialogue_turn_order))
        for key,t in self.host.store.records(self.ctx,"turns").items():
            t={**t,"at":"2026-10-01T12:00:00."+{"1":"000000","2":"000001","3":"000002"}[t["turn_id"]]+"+00:00"}
            self.host.save([change("turns",key,t)])
        self.assertIsNone(self.order()[("s","1")])
        newer={**self.ctx,"at":"2026-10-01T12:00:00.000001+00:00"}
        self.assertEqual(self.host.store.dialogue_turn_order(newer,{"s"})[("s","1")],("s","2"))


class SessionSlots(unittest.TestCase):
    def pool(self, other=None):
        rows=[sourced(k,"user",body,"studio",k,n) for k,body,n in (
              ("a","Remember the spindle handle.",9),("b","I recorded the shaft material.",8),
              ("c","The flywheel has a smooth rim.",7),("d","The thread travels along the hook.",6))]
        if other:
            rows.append(sourced("e","user","The other workshop has another spindle.",other,"a",4))
        return rows

    def test_third_and_fourth_slot_let_another_grounded_session_in(self):
        rows=self.pool("loft")
        chosen=ids(select_rows(rows,{k:.95-i*.002 for i,k in enumerate("abcde")}))
        self.assertIn("e",chosen[:3]);self.assertEqual(len(chosen),4)

    def test_weak_extension_yields_second_slot(self):
        rows=self.pool("loft")
        rows[1]=sourced("b","assistant","I suggest looking at the wooden shaft.","studio","b",8)
        rows=[rows[0],rows[1],rows[-1]]
        chosen=ids(select_rows(rows,{"a":.96,"b":.95,"e":.93}))
        self.assertEqual(chosen[:2],["a","e"])

    def test_single_session_can_fill_all_four_and_archive_is_exempt(self):
        for sid in ("studio","archive",""):
            rows=self.pool()
            for r in rows:r["memory"]["source"]["session_id"]=sid
            self.assertEqual(len(ids(select_rows(rows))),4)
            self.assertEqual(session_slot_key(rows[0]["memory"]),sid if sid=="studio" else None)

    def test_topic_change_after_an_independent_statement_is_not_an_asking_seed(self):
        self.assertFalse(asking_seed({"body":"I finally repaired the broken handle on the shuttle today. Can you recommend a new lamp?"}))
        self.assertTrue(asking_seed({"body":"That sounds great! Would you like to see the loom?"}))

    def test_independent_rate_evidence_from_weaker_channel_survives_the_box(self):
        q="Do I practice weaving more frequently than I did previously?"
        rows=[sourced("first","user","I practice weaving twice a week.","one","t1",9),
              sourced("advice","assistant","I suggest a weaving practice journal each week.","one","t2",8),
              sourced("echo","assistant","A short weaving break may also help.","one","t3",7),
              sourced("new","user","I practice weaving four times a week.","two","t1",0)]
        out=select_rows(rows,{"first":.95,"advice":.92,"echo":.89,"new":.94},spec={"query_text":q})
        self.assertIn("new",ids(out)[:3])
        self.assertTrue(any("four times" in item["text"] for item in out["public_items"]))

    def test_twenty_cross_runtime_goldens(self):
        rows=compare_wire()
        self.assertEqual(len(rows),20)
        self.assertTrue(all(r["identical"] and r["host_bytes"]<=600 for r in rows))

