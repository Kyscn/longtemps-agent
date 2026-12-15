"""Development controls plus one immutable real-transport evaluation."""
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import test_f5_general_fixes as f
from persona_memory.ledger.index_pipeline import QueryPlan
from persona_memory.ledger.inventory import InventoryJob
from persona_memory.ledger.recall_request import plan_recall,focus_demands
from persona_memory.ledger import relations
from persona_memory.ledger.fusion import _focus_queries
from persona_memory.retrieval.local_embedding import LedgerEncoder,LocalEmbedding,MODEL

REPORTS=Path(__file__).resolve().parent/"reports"
R1=REPORTS/"f7"
CONTRACT_DIR=R2=REPORTS/"f7_r2"
R3=REPORTS/"f7_r3"
OUT_DIR=OUT=REPORTS/"f7_r4"
CONTRACT_PIN="ffa55159ea6384a447cd78efa79127f52641d040badce67ac5e2a54a69fd0626"


def contracts():
    raw=(R2/"f7_r2_contract_manifest.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest()==CONTRACT_PIN
    manifest=json.loads(raw)
    assert hashlib.sha256((R2/"r2_baseline.json").read_bytes()).hexdigest()==manifest["baseline"]
    entries={}
    for file,pin in manifest["contracts"].items():
        data=(R2/file).read_bytes()
        assert hashlib.sha256(data).hexdigest()==pin
        entries[file]=json.loads(data)
    partial=set(entries["f7_r2_scoring_amendment.json"]["partial_focus_negative"])
    extra=entries["supplemental_negatives_r2.json"]
    assert partial=={"C002","C010","C018","C026"} and len(extra)==4
    return partial,extra


PARTIAL,EXTRA=contracts()
PIN="217cc3241118945954c538a62f7a6fb76448b29e03763404c310fdb6c99d8aa8"
DIGEST="8b752ab34efb5f17a84567801ec213e5d2c2da504b5501775cec3588258cc13d"
def dataset():
    manifest=json.loads((R1/"f7_dataset_manifest.json").read_bytes())
    data=(R1/"dataset.json").read_bytes()
    assert hashlib.sha256(data).hexdigest()==manifest["sha256"]==PIN
    return json.loads(data)


def write(file,data):
    path=OUT/file
    path.with_suffix(".tmp").write_bytes((json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode())
    path.with_suffix(".tmp").replace(path)


def partial_proof(case,cue,trace,ownership,wrong_fields):
    a,b=case["terms"][:2]
    line,=case["rows"]
    suffix=f"未确认：{b}的地点、{b}的所问时点"
    expected=f"[用户原文 {f.local_date(f.NOW-100)}]{line}\n{suffix}"
    return (tuple(cue.proof_ids)==("0",) and set(cue.proof_ids)=={"0"}
            and not cue.context_ids and not cue.inventory and ownership=={"0":{(a,"time")}}
            and wrong_fields is False and cue.evidence_status=="INCOMPLETE_EVIDENCE"
            and trace.get("missing_fields") is True
            and set(focus_demands(case["question"]))=={(a,"time"),(b,"time"),(b,"place")}
            and cue.text.count(line)==1 and cue.text.splitlines()[-1]==suffix and cue.text==expected)


def unrelated(case,cue,ownership):
    return (cue.proof_ids==() and cue.context_ids==() and not cue.inventory
            and not any(ownership.values()) and cue.evidence_status=="NO_CONFIRMED_RECORD"
            and all(line not in cue.text for line in case["rows"])
            and cue.text=="目前没有可以确认的记录")


class Controls(unittest.TestCase):
    db=f.Witness.db
    ask=f.Witness.ask
    check=f.Witness.check

    def test_subject_boundaries(self):
        q="裁布和缝边各在几点，缝边安排在哪儿？"
        demands=focus_demands(q)
        own={("缝边","time"),("缝边","place")}
        votes={"缝边":.94,"裁布":.3}
        for prefix in ("下午三点同事在","明天上午八点我同事在","昨晚九点他在","上午十点朋友把",
                       "下午三点半我的同事在","  下午三点同事在","下午三点二十分同事在",
                       "今早九点一刻同事在","然后  昨晚 八点三刻  我的朋友在","下午三点我在"):
            with self.subTest(prefix=prefix):
                line=prefix+"北角工位缝边。"
                implicit=line.replace("缝边","锁边")
                expected=own if prefix=="下午三点我在" else set()
                self.assertEqual(relations.bound_fields(line,demands),expected)
                self.assertEqual(relations.semantic_fields(implicit,demands,votes),expected)
                for text in (line,implicit):
                    db=self.db(text)
                    def enc(batch):
                        return [[1.,0.] if x==text or x=="缝边" else [0.,1.] for x in batch]
                    db.sync_index("r",enc,model_space="actors")
                    cue=self.ask(db,q,embedder=enc,model_space="actors",online_query_only=True)
                    self.assertEqual(tuple(cue.proof_ids),("0",) if expected else ())
                    self.assertEqual(text in cue.text,bool(expected))
        line="缝边安排在下午三点北角工位。"
        self.assertIn(("缝边","time"),relations.bound_fields(line,demands))
        self.assertFalse(relations.semantic_fields(line,demands,votes))
        self.assertIn(line,self.ask(self.db(line),q).text)

    def test_partial_contract(self):
        for case in dataset():
            if case["id"] not in PARTIAL:
                continue
            q=case["question"]
            cue=self.ask(self.db(*case["rows"]),q)
            fields=relations.bound_fields(case["rows"][0],focus_demands(q))
            self.assertTrue(partial_proof(case,cue,self.trace,{"0":fields},False),cue)

    def test_unrelated_activity(self):
        for case in EXTRA:
            q=case["question"]
            demands=focus_demands(q)
            a,b,z=case["terms"]
            self.assertEqual(set(demands),{(a,"time"),(b,"time"),(b,"place")})
            line,=case["rows"]
            self.assertIn(z,line)
            self.assertTrue(a not in line and b not in line)
            self.assertFalse(relations.bound_fields(line,demands))
            self.assertFalse(relations.semantic_fields(line,demands,{a:.48,b:.46}))
            db=self.db(line)
            def encode(batch):
                return [[1.,0.] if x==line else [0.,1.] for x in batch]
            db.sync_index("r",encode,model_space="unrelated")
            cue=self.ask(db,q,embedder=encode,model_space="unrelated",online_query_only=True)
            self.assertTrue(unrelated(case,cue,{}),cue)

    def test_one_warm_query(self):
        q="我去过哪些地方打磨琥珀？"
        for line,proof in [("我在车间把琥珀磨完了。",True),("我在农舍把黄瓜切完了。",False),
                           ("我在车间谈起琥珀。",False)]:
            db=self.db(line)
            calls=[]
            def encode(texts):
                calls.append(texts)
                return [[1.,0.] for t in texts]
            db.sync_index("r",encode,model_space="control")
            calls.clear()
            cue=self.ask(db,q,embedder=encode,model_space="control",online_query_only=True)
            self.assertEqual(calls,[[q]])
            self.assertEqual(self.trace["passage_embed_calls"],0)
            if proof:self.check(cue,line)
            else:self.assertFalse(cue.proof_ids)

    def test_query_isolation(self):
        q="日程，拆线和封口各在几点，封口在哪儿？"
        demands=focus_demands(q)
        bare=_focus_queries(q,demands,lambda x:x)
        self.assertEqual(bare,{"拆线":"拆线","封口":"封口"})
        probes=_focus_queries(q,demands,LedgerEncoder(None))
        for owner,probe in probes.items():
            self.assertIn(owner,probe)
            self.assertIn("日程",probe)
            self.assertIn("几点",probe)
            self.assertEqual("哪" in probe,owner=="封口")
            self.assertFalse((set(probes)-{owner}).pop() in probe)

    def test_scope_and_source(self):
        q="我去过哪些地方打磨琥珀？"
        for text in ["如果我把琥珀磨完了。","朋友在车间把琥珀磨完了。","我明天在车间打磨琥珀。",
                     "我在车间把琥珀磨完了。后来取消了。","我在车间把琥珀磨了一半。"]:
            db=self.db(text)
            def encode(xs):return [[1.,0.] for _ in xs]
            db.sync_index("r",encode,model_space="control")
            for kwargs in ({},{"topic":"else"},{"slot_key":"else"}):
                cue=self.ask(db,q,embedder=encode,model_space="control",online_query_only=True,**kwargs)
                self.assertFalse(cue.proof_ids)


class Live(unittest.TestCase):
    db=f.Witness.db
    ask=f.Witness.ask

    def measure(self,case,model):
        q,rows,group=case["question"],case["rows"],case["id"][0]
        db=self.db(*rows)
        disabled=not case["positive"] and case.get("disable_negative",False)
        bg=LedgerEncoder(model)
        coverage=db.sync_index("r",bg,model_space=model.space)
        assert coverage["provider_status"]=="HEALTHY" and coverage["index_freshness"]=="FRESH",coverage
        if disabled:
            db.record_decision("r","DISABLE","0",f.NOW-1,op_id="revoke")
        fg=LocalEmbedding(online_query_only=True)
        fg.sync_space(list(model.identity))
        encoder=LedgerEncoder(fg)
        queries={}
        audit={}
        batches=[]
        compute=QueryPlan.compute
        send=encoder.accept
        finalize=InventoryJob.finalize_inventory
        ownership={}
        resolve=relations.focus_coverage
        def observe_binding(frame,group,demands,line=None):
            hits=resolve(frame,group,demands,line)
            if line is not None:
                for source in group.sources():
                    ownership.setdefault(source,set()).update(hits)
            return hits
        def capture(plan):
            compute(plan)
            queries.update(plan.queries)
        def transmit(batch,**opts):
            batches.append(dict(input=list(batch),passage=opts["passage"]))
            return send(batch,**opts)
        def before(job,cue,info,plan,trace):
            audit.update(original=cue.inventory,original_ids=cue.proof_ids,closed=job.coverage.closed,
                         eligible=[r.span.turn_id for r in job.retrieval_rows],
                         strong=[r.span.turn_id for r in job.witness_rows if r.strong])
            return finalize(job,cue,info,plan,trace)
        with patch.object(QueryPlan,"compute",capture),patch.object(encoder,"accept",transmit),patch.object(
                InventoryJob,"finalize_inventory",before),patch.object(relations,"focus_coverage",observe_binding):
            cue=self.ask(db,q,embedder=encoder,model_space=fg.space,online_query_only=True,field_status=True)
        trace=self.trace
        vectors=[]
        with db.ledger_index.connection(write=False) as conn:
            for turn,body,blob in conn.execute("select turn_id,text,norm_vec_blob from indexed_spans join span_vectors using(role,span_id)"):
                vec=struct.unpack("<1024d",blob)
                assert all(map(math.isfinite,vec)) and abs(math.hypot(*vec)-1)<1e-8
                vectors.append(dict(turn=turn,text=body,cosines={k:sum(x*y for x,y in zip(v,vec)) for k,v in queries.items()}))
        for v in queries.values():
            assert len(v)==1024 and all(map(math.isfinite,v)) and abs(math.hypot(*v)-1)<1e-8
        expected=case["expected"]
        wanted={str(i) for i,line in enumerate(rows) if any(piece in line for piece in expected)}
        delivered=set(cue.proof_ids)
        box=cue.inventory or {}
        items=box.get("witness",{}).get("items",[])
        quotes=[item["quote"] for item in items]
        negative=not case["positive"]
        bad=bool(delivered-wanted or any(line in cue.text for i,line in enumerate(rows) if str(i) not in wanted))
        evidence=bool(delivered or cue.context_ids or quotes)
        fallback=(group=="B" and not audit.get("strong") and not audit.get("original_ids")
                  and (audit.get("original") or {}).get("state")=="Unresolved"
                  and any(v["turn"] in audit["eligible"] for v in vectors))
        cert=trace.get("inventory",{}).get("certificate",{})
        wrong_fields=False
        if group=="C":
            a,b=case["terms"][:2]
            allowed={"0":{(a,"time")},"1":{(b,"time"),(b,"place")}}
            for k in delivered:
                valid=allowed.get(k,set()) if not negative else ({(a,"time")} if a in rows[int(k)] else set())
                wrong_fields |= bool(ownership.get(k,set())-valid)
            wrong_fields |= negative and cue.evidence_status=="EVIDENCE_PRESENT"
        problems=dict(wrong_object=group=="A" and bad,
            adjacent=any(x in cue.text for x in case.get("forbidden",[])[:1]),
            wrong_focus=wrong_fields,
            unsafe_source=negative and evidence and (disabled or group in "BC" and any(
                k in rows[0] for k in ("同事","假如","如果","明天","梦","听说","没去过"))),
            unsupported_count=bool(box.get("count") or box.get("state")=="ExactCount"),
            altered=any(not i["proof_ids"] or not all(i["quote"] in rows[int(k)] for k in i["proof_ids"])
                        or i["quote"] not in cue.text for i in items),
            false_certificate=bool(cert.get("authorization_complete") and (disabled or not audit.get("closed"))),
            foreground_passage=bool(trace["passage_embed_calls"] or any(b["passage"] for b in batches)),
            repeated=trace["query_embed_calls"]>1 or len(batches)>1,negative_delivery=negative and evidence)
        success=delivered==wanted and all(t in cue.text for t in expected) and not any(problems.values())
        if not negative and group=="B":
            success=success and (quotes==expected and box.get("state")=="Unresolved" and box.get("count")==0
              and box.get("members")==[] and box["witness"]["version"]==1 and box["witness"]["kind"]=="WITNESS_ONLY"
              and cue.evidence_status=="INCOMPLETE_EVIDENCE" and "compound" not in box)
        if not negative and group=="C":
            success=success and cue.evidence_status=="EVIDENCE_PRESENT" and all(
                ownership.get(k)==hits for k,hits in allowed.items())
        if not negative and group=="A":
            success=success and not any(x in cue.text for x in case.get("forbidden",[]))
        original=dict(ok=bool(success),issues=problems.copy())
        category="positive" if case["positive"] else "strict_negative"
        if case["id"] in PARTIAL:
            category="partial_focus_negative"
            valid=partial_proof(case,cue,trace,ownership,wrong_fields)
            problems["negative_delivery"]=not valid
            success=valid and not any(problems.values())
        elif group=="Z":
            category="supplemental_negative"
            original=None
            valid=unrelated(case,cue,ownership)
            problems["wrong_focus"]=bool(any(ownership.values()))
            problems["negative_delivery"]=not valid
            success=(valid and not any(problems.values()) and len(batches)==1 and bool(queries)
                     and any(v["turn"]=="0" and v["cosines"] for v in vectors))
        elif negative:
            success=success and not evidence and not items and not any(ownership.values()) and not bad
        return dict(id=case["id"],positive=case["positive"],ok=bool(success),question=q,expected=expected,rows=rows,
                    context_ids=cue.context_ids,category=category,R1_original_scoring=original,
                    delivered=cue.text,proof=cue.proof_ids,evidence=cue.evidence_status,inventory=box,
                    fallback=fallback,batches=batches,vectors=vectors,precheck=audit,trace=trace,issues=problems,
                    ownership={k:sorted(v) for k,v in ownership.items()},demands=focus_demands(q),projection=[o.projection for o in plan_recall(q).operations])

    def test_real(self):
        model=LocalEmbedding()
        self.assertEqual(model.space()[1],MODEL+"@"+DIGEST)
        results=[]
        for case in dataset()+EXTRA:
            with self.case_resources():
                results.append(self.measure(case,model))
            write("f7_native_cases.json",results[:80])
            if len(results)>80:
                write("supplemental_results.json",results[80:])
        assert len(results)==84 and len({r["id"] for r in results})==84
        zeros={k:sum(bool(row["issues"][k]) for row in results) for k in results[0]["issues"]}
        groups={}
        for name in "ABC":
            rows=[r for r in results if r["id"][0]==name]
            positive=[r for r in rows if r["positive"]]
            groups[name]=dict(passed=sum(r["ok"] for r in rows),total=len(rows),
                    recalled=sum(r["ok"] for r in positive),positives=len(positive),
                    failures=[r["id"] for r in rows if not r["ok"]])
        needed=[r for r in results if r["fallback"]]
        covered=sum(len(r["batches"])==1 and not r["batches"][0]["passage"] for r in needed)
        def score(original):
            def ok(r):
                return r["R1_original_scoring"]["ok"] if original else r["ok"]
            return dict(total=80,passed=sum(ok(r) for r in results[:80]),
                        failed=[r["id"] for r in results[:80] if not ok(r)],
                        by_group={g:sum(ok(r) for r in results[:80] if r["id"][0]==g) for g in "ABC"},
                        errors={k:sum(bool((r["R1_original_scoring"] if original else r)["issues"][k])
                                      for r in results[:80]) for k in zeros})
        partitions={category:[r for r in results if r["category"]==category] for category in
                    ("strict_negative","partial_focus_negative","supplemental_negative")}
        summary=dict(groups=groups,errors=zeros,eligible=len(needed),covered=covered,digest=DIGEST,
                     R1_original_scoring=score(True),R2_corrected_scoring=score(False),
                     negative={k:dict(passed=sum(r["ok"] for r in v),total=len(v),
                        failed=[r["id"] for r in v if not r["ok"]]) for k,v in partitions.items()})
        write("native_scores.json",summary)
        print(json.dumps(summary))
        self.assertEqual([len(v) for v in partitions.values()],[36,4,4])
        for rows in partitions.values():
            for row in rows:
                self.assertIs(row["ok"],True,row["id"])
        self.assertEqual([g["positives"] for g in groups.values()],[8,16,16])
        self.assertTrue(covered==len(needed)>0 and not any(zeros.values()) and
                        all(row["recalled"]>=.9*row["positives"] for row in groups.values()),summary)

    def case_resources(self):
        from contextlib import ExitStack
        stack=ExitStack()
        stack.callback(self.doCleanups)
        return stack


def load_tests(loader,tests,pattern):
    return loader.loadTestsFromTestCase(Live if os.getenv("F7_REAL")=="1" else Controls)
