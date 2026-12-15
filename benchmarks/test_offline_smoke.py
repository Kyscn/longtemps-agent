"""Offline integration tests with a native worker and a synthetic tool transport."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from types import SimpleNamespace

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
from benchmark_host import LocalEmbedding, grounding
from benchmark_io import JUDGE, Ledger, StopRun, pairs, raw, read
from benchmark_report import report
from longmemeval_runner import ARMS, run_question


class FixtureEmbedding(LocalEmbedding):
    def request(self,path,body=None,timeout=1):
        if path == "/api/tags":
            return {"models":[{"name":"qwen3-embedding:0.6b","digest":"a"*64}]}
        assert path == "/api/embed"
        return {"model":body["model"],"embeddings":[[1.0]+[0.0]*1023 for _ in body["input"]]}


class Smoke(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("LONGTEMPS_SMOKE_TMP"))
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.book = Ledger(self.home,"3.50","",transport=self.transport)
        self.row = dict(question_id="fixture",question_type="single-session-user",question="Where is the notebook?",
            question_date="2023/01/10 (Tue) 12:00",answer="shelf",answer_session_ids=["gold"],
            haystack_session_ids=["gold","background"],haystack_dates=["2023/01/03 (Tue) 12:00","2023/01/04 (Wed) 12:00"],
            haystack_sessions=[
              [dict(role="assistant",content="Let us start with the notebook inventory."),
               dict(role="user",content="I keep my notebook on the shelf. Can you check the order?",has_answer=True),
               dict(role="assistant",content="The notebook inventory includes a blue cover."),
               dict(role="user",content="My favorite bookmark is green."),dict(role="assistant",content="Recorded.")],
              [dict(role="user",content="I own a red bicycle."),dict(role="assistant",content="The bicycle has a white basket.")]])
        self.calls = []
        self.fail = False

    def transport(self,blob):
        req = json.loads(blob)
        self.assertIs(req["enable_thinking"],False)
        calls = []
        if "tools" in req:
            self.assertEqual(req["tools"][0]["function"]["name"],"return_json_object")
            items = json.loads(req["messages"][1]["content"])["writable"]
            proposals = []
            for item in items:
                if not item["text"].strip():
                    continue
                ref = item["ref"]
                self.assertRegex(ref,r"^W\d+$")
                quote = item["text"].split(".")[0]
                proposals.append(dict(action="create",target_id=None,expected_revision=None,reason="literal statement",
                    evidence_refs=[ref],quotes=[dict(ref=ref,quote=quote)],fields=dict(body=quote,kind="fact",
                    event_date=None,owner_role="user",topics=[],entities=[],attributes=[],importance=0.6,trait_matches={})))
                if "?" in item["text"]:
                    import copy
                    mixed = copy.deepcopy(proposals[-1])
                    mixed["fields"]["body"] = mixed["quotes"][0]["quote"] = item["text"]
                    proposals.append(mixed)
            arguments = json.dumps(dict(proposals=proposals))
            calls = [dict(type="function",function=dict(name="return_json_object",arguments=arguments))]
            text = ""
        elif req["model"]==JUDGE:
            self.assertEqual(len(req["messages"]),1)
            self.assertNotIn("extract",req["messages"][0]["content"])
            text = "yes"
        else:
            text = "The shelf."
        self.calls.append(req["model"])
        return raw(dict(model=req["model"],id="synthetic",choices=[dict(message=dict(content=text,tool_calls=calls),
                    finish_reason="tool_calls" if calls else "stop")],usage=dict(prompt_tokens=25,completion_tokens=4)))

    @staticmethod
    def grade(task,q,a,h,abstention):
        return json.dumps([q,a,h])

    def test_three_arms_resume_and_report(self):
        with patch("socket.socket.connect",side_effect=AssertionError("unexpected network")):
            for arm in ARMS:
                run_question(self.row,arm,self.home,self.book,self.grade,FixtureEmbedding)
            before = len(self.calls)
            for arm in ARMS:
                run_question(self.row,arm,self.home,self.book,self.grade,FixtureEmbedding)
            self.assertEqual(len(self.calls),before)
        obj = report(self.home,[self.row],ARMS,"fixture")
        self.assertTrue(obj["complete"])
        self.assertGreater(obj["extract"]["tasks"],0)
        self.assertGreater(obj["extract"]["accepted"],0)
        self.assertEqual(obj["extract"].get("period_false_reject",0),0)
        self.assertTrue(grounding.direct_statement(self.row["haystack_sessions"][0][1]["content"],"I keep my notebook on the shelf."))
        mixed = read(self.home/"fixture-question-mark-rejections.json")
        self.assertTrue(any("Can you check the order?" in w["quote"] for r in mixed for w in r["witnesses"]))
        with closing(sqlite3.connect(self.home/"fixture"/"extract1"/"memory.sqlite3")) as db:
            self.assertTrue(any(json.loads(r[0]).get("body")=="I keep my notebook on the shelf" for r in
                                db.execute("select value from active_docs where key like 'm-%'")))
        self.assertGreater(read(self.home/"fixture"/"extract0"/"packed.json")["vector_cache"]["hits"],0)
        self.assertTrue(any(r["box_ids"] and r["visible_fragments"] for r in obj["memory_receipts"]))
        for m in obj["memory_receipts"]:
            self.assertGreater(m["cards"]["reply"],0)
            self.assertEqual(m["integrity"],"ok")
            self.assertLessEqual(m["main_bytes"],600)
            self.assertLessEqual(m["tail_bytes"],300)
        self.assertEqual(read(self.home/"fixture-report.json")["scores"]["extract0"]["fixture"],True)

    def test_session_resume(self):
        from benchmark_host import extract
        count = 0
        def interrupt(*args):
            nonlocal count
            count += 1
            if count==2:
                raise StopRun("simulated interruption")
            return extract(*args)
        with patch("benchmark_host.extract",side_effect=interrupt),self.assertRaisesRegex(StopRun,"interruption"):
            run_question(self.row,"extract1",self.home,self.book,self.grade,FixtureEmbedding)
        with patch("benchmark_host.extract",wraps=extract) as worker:
            run_question(self.row,"extract1",self.home,self.book,self.grade,FixtureEmbedding)
            self.assertEqual(worker.call_count,1)

    def test_visibility_scopes_share_one_prefix(self):
        from benchmark_host import archive_clock
        self.row["question_date"]="2023/01/03 (Tue) 13:00"
        for arm in ARMS:
            for scope in ("full_archive","question_time"):
                run_question(self.row,arm,self.home,self.book,self.grade,FixtureEmbedding,scope)
        primary = read(self.home/"fixture"/"extract1"/"packed.json")
        secondary = read(self.home/"fixture"/"question_time"/"extract1"/"packed.json")
        self.assertEqual(primary["sessions"],2)
        self.assertEqual(secondary["sessions"],1)
        self.assertEqual(archive_clock(self.row)["future_sessions"],["background"])
        with closing(sqlite3.connect(self.book.path)) as db:
            self.assertEqual(db.execute("select count(*) from calls where kind='extract'").fetchone()[0],2)
        self.assertEqual(primary["clock"]["question_date"],secondary["clock"]["question_date"])

    def test_corrupt_or_wrong_space_cache_recomputes(self):
        run_question(self.row,"extract1",self.home,self.book,self.grade,FixtureEmbedding)
        cache=self.home/"fixture"/"extract1"/"vectors.sqlite3"
        with closing(sqlite3.connect(cache)) as db:
            db.execute("update vectors set checksum='broken'")
            db.execute("update vectors set doc_schema_version=2 where text_sha256=(select min(text_sha256) from vectors)")
            db.commit()
        run_question(self.row,"extract0",self.home,self.book,self.grade,FixtureEmbedding)
        rec=read(self.home/"fixture"/"extract0"/"packed.json")
        self.assertEqual(rec["vector_cache"]["hits"],0)
        self.assertGreater(rec["vector_cache"]["invalid"],0)
        self.assertEqual(rec["embedding"]["remaining"],0)

    def test_protocol_resume(self):
        from benchmark_io import bind_protocol
        home = self.home/"bound"
        home.mkdir()
        bind_protocol(home,{"sha256":"one"})
        bind_protocol(home,{"sha256":"one"})
        with self.assertRaisesRegex(StopRun,"signature"):
            bind_protocol(home,{"sha256":"two"})
        (home/"protocol.json").unlink()
        (home/"usage.sqlite3").touch()
        with self.assertRaisesRegex(StopRun,"no protocol"):
            bind_protocol(home,{"sha256":"one"})

    def test_concurrent_cloud_and_duplicate(self):
        import threading
        barrier=threading.Barrier(2,timeout=4)
        def parallel(body):
            barrier.wait()
            return self.transport(body)
        self.book.transport=parallel
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda q:self.book.call(q,"extract0","answer","a",[dict(role="user",content="x")]),["a","b"]))
        self.assertEqual(len(self.calls),2)

    def test_preflight_budget(self):
        self.book.limit = 1
        with self.assertRaisesRegex(StopRun,"budget"):
            self.book.call("q","extract0","answer","label",[dict(role="user",content="fixture")])
        self.assertFalse(self.calls)

    def test_box_provenance_without_public_ids(self):
        from benchmark_host import visible_provenance
        turns = [dict(user_event_ref=f"u{i}",assistant_event_ref=f"a{i}",user_text="The shelf is blue.",
                      assistant_text="The drawer is green.",completed_at=f"2023-01-0{i}T12:00:00+00:00") for i in (1,2)]
        refs = dict(u1="first",a1="first",u2="second",a2="second")
        ids, rows = visible_provenance("用户（2023-01-02）：The shelf is…\n助手：The drawer is green.",turns,[],refs)
        self.assertEqual(ids,{"second"})
        self.assertEqual([r["resolved"] for r in rows],[True,False])

    def test_split_reply_ids_and_literal_offsets(self):
        from benchmark_host import visible_provenance
        text="First aim: one thing. Second aim: another thing."
        turns=[dict(user_event_ref="u",assistant_event_ref="a",user_text="",assistant_text=text,
                    completed_at="2023-01-02T12:00:00+08:00",turn_id="t")]
        cards=[dict(memory_id="reply-second",body="Second aim: another thing.",source={"ref":"a"}),
               dict(memory_id="reply-first",body="First aim: one thing.",source={"ref":"a"})]
        _,rows=visible_provenance("助手（2023-01-02）：Second aim: another…",turns,cards,{"a":"archive"})
        self.assertEqual(rows[0]["source_card_ids"],["reply-second"])
        piece=rows[0]["matches"][0]["source_pieces"][0]
        self.assertEqual(text[piece["turn_start"]:piece["turn_end"]],"Second aim: another")
        self.assertEqual(piece["card_spans"],[(0,len("Second aim: another"))])
        _,ambiguous=visible_provenance("助手：aim:",turns,cards,{"a":"archive"})
        self.assertEqual(ambiguous[0]["source_card_ids"],[])

    def test_atomic_budget_and_cached_receipt(self):
        from benchmark_io import QWEN,price_units
        message = [dict(role="user",content="fixture")]
        payload = raw(dict(model=QWEN,enable_thinking=False,temperature=0,max_tokens=512,messages=message))
        self.book.limit = price_units(QWEN,len(payload)+128+1024,512)
        def send(q):
            try:
                self.book.call(q,"extract0","answer","x",message)
                return q
            except StopRun:
                return None
        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(send,["a","b"]))
        self.assertEqual(results.count(None),1)
        winner = next(x for x in results if x)
        self.assertEqual(send(winner),winner)
        self.assertEqual(len(self.calls),1)

    def test_bare_chat_blocks_probe(self):
        def bare(blob):
            req = json.loads(blob)
            return raw(dict(model=req["model"],choices=[dict(message=dict(content='{"proposals":[]}'),
                            finish_reason="stop")],usage=dict(prompt_tokens=25,completion_tokens=4)))
        self.book.transport = bare
        with self.assertRaisesRegex(StopRun,"bare chat"):
            run_question(self.row,"extract1",self.home,self.book,self.grade,FixtureEmbedding)
        summary = report(self.home,[self.row],ARMS,"probe7")
        self.assertIs(summary["gates"]["G1"],False)
        self.assertFalse(summary["stage2_allowed"])

    def test_campaign_gate_controls_stage_dispatch(self):
        from benchmark_io import save
        from longmemeval_runner import main
        for passing, expected in [(False,["probe7"]),(True,["probe7","locked35","full500"])]:
            save(self.home/"probe7-report.json",{"stage2_allowed":passing})
            args = ["bench","--plan1","--dataset","fixture.json","--out-dir",str(self.home)]
            with patch.object(sys,"argv",args), patch("longmemeval_runner.dataset"), patch(
                    "longmemeval_runner.subprocess.run",return_value=SimpleNamespace(returncode=0)) as dispatch:
                self.assertEqual(main(),0)
            commands = [call.args[0] for call in dispatch.call_args_list]
            self.assertEqual([cmd[cmd.index("--subset")+1] for cmd in commands],expected)
            self.assertEqual(commands[0][commands[0].index("--budget-cny")+1],"3.50")
            if passing:
                self.assertEqual(commands[-1][commands[-1].index("--arms")+1],"extract0")

    def test_ambiguous_transport_never_reissued(self):
        def lost(_):
            raise TimeoutError()
        self.book.transport = lost
        args = ("q","extract0","answer","x",[dict(role="user",content="example")])
        with self.assertRaises(TimeoutError):
            self.book.call(*args)
        self.book.transport = self.transport
        with self.assertRaisesRegex(StopRun,"unsettled"):
            self.book.call(*args)
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
