"""Adversarial cases for coverage, proof identity, delivery and snapshot retries."""
from contextlib import contextmanager
from pathlib import Path
import json
import sys
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"tests"/p) for p in ("v206_w1","v205_w4")]+[str(ROOT)]
import resource_limit
from generate import generate
from scale import Encoder, OPEN
from persona_memory.ledger import LedgerStore,RawSpanInput,StageManager
from persona_memory.ledger import inventory
from persona_memory.ledger.annotations import content_hash,coverage_key
from persona_memory.app.common import change
from persona_memory.app.extract_retry import fingerprint

Q="我在青台做丙丁去了几处？"
POS="我在青台的南岸做完了丙丁。"
AT=1800000000


@contextmanager
def setup(lines):
    with LedgerStore(":memory:") as db:
        for i,line in enumerate(lines):
            db.ingest_span("r",RawSpanInput(str(i),"s"+str(i),line,AT+i,str(i)),**OPEN)
        yield db


def ask(db,q=Q,**kwargs):
    trace={}
    cue=StageManager(db).prepare_recall("r",q,AT+100,AT+100,session_id="out",trace=trace,**OPEN,**kwargs)
    assert cue.inventory and set(cue.inventory)==set("version dimension state count members delivery_complete clipped".split()),(q,cue)
    assert len(trace["inventory"]["certificate"])==11
    return cue


def verify(cue,state,names=None):
    v=cue.inventory
    assert v["state"]==state and (names is None or names==v["members"] and len(names)==v["count"]),(state,names,cue)
    assert all(label in cue.text for label in v["members"])
    assert (v["count"]==0)==(state=="Unresolved")
    return dict(state=state,count=v["count"],bytes=len(cue.text.encode()),clipped=v["clipped"])


def stamp(db,state,i=0):
    store=db.store
    conn=store._db
    row=conn.execute("SELECT content_hash FROM v2_raw_spans WHERE turn_id=?",(str(i),)).fetchone()
    data=dict(kind="annotation_coverage",turn_id=str(i),state=state,permission_version=0,
              extract_fingerprint=fingerprint(),source_refs=["ref-"+str(i)],source_hash=row[0],event_ids=[],
              covered_intervals=[],unresolved_intervals=[])
    epoch=store._epoch(conn,"r")
    store.commit(dict(role_id="r",origin="worker",at="2026-12-01T12:00:00+00:00"),
                 dict(op_id="coverage-"+str(epoch),expected_epoch=epoch,changes=[change("batches",coverage_key(str(i)),data)]))


def examples():
    result={}
    for length,cases in generate():
        for n,(lines,q,state,names) in enumerate(cases,1):
            with setup(lines) as db:
                cue=ask(db,q)
                result[f"B{n:02}/{length}"]=verify(cue,state,names)
                if n in (1,9):
                    assert cue.text.count(lines[0])==1 and cue.proof_ids==("0",)
    return result


def coverage():
    out={}
    for i,state in enumerate(["REJECTED","QUARANTINED","PARTIAL","STALE","PENDING"],1):
        with setup([POS]) as db:
            stamp(db,state)
            out[f"C{i:02}"]=verify(ask(db,"按整理结果"+Q if state=="PENDING" else Q),"LowerBound",["南岸"])
    with setup([POS,"今天挺开心。"]) as db:
        out["C06"]=verify(ask(db),"ExactCount",["南岸"])
        stamp(db,"PENDING",1)
        out["C07"]=verify(ask(db),"ExactCount",["南岸"])
        out["C08"]=verify(ask(db,"按整理结果"+Q),"LowerBound",["南岸"])
    with setup([POS,"我还在西岸做过丙丁。"]) as db:
        db.record_decision("r","DISABLE","1",AT+4,op_id="withdraw")
        cue=ask(db)
        assert "西岸" not in str(cue)
        out["C09"]=verify(cue,"LowerBound",["南岸"])
    with setup([POS]) as db:
        original=inventory.deliver_places
        observed=[]
        def race(*args):
            cue=original(*args)
            if not observed:
                assert not db.store._db.in_transaction
                stamp(db,"QUARANTINED")
                args[-1]["abandoned"]=True
            observed.append(cue.inventory["state"])
            return cue
        trace={}
        with patch.object(inventory,"deliver_places",race):
            cue=StageManager(db).prepare_recall("r",Q,AT+100,AT+100,session_id="out",trace=trace,**OPEN)
        assert observed==["ExactCount","LowerBound"] and "abandoned" not in str(trace)
        out["C10"]=verify(cue,"LowerBound",["南岸"])
    with setup([POS]) as db:
        enc=Encoder()
        out["C11"]=verify(ask(db,embedder=enc,online_query_only=True),"LowerBound",["南岸"])
        db.sync_index("r",enc)
        out["C12"]=verify(ask(db,embedder=enc,online_query_only=True),"ExactCount",["南岸"])
        with db.ledger_index.connection(write=True) as conn:
            conn.execute("UPDATE span_vectors SET text_hash='expired'")
        out["C13"]=verify(ask(db,embedder=enc,online_query_only=True),"LowerBound",["南岸"])
    for i,other in enumerate(["有回做丙丁连时间和地名都忘光了。","我在青台的北岸做完了丙丁，地点残缺。",
                               "我把丙丁的行程取消了。"],14):
        with setup([POS,other]) as db:
            out[f"C{i:02}"]=verify(ask(db),"LowerBound",["南岸"])
    mixed=POS[:-1]+"，另有一处做过丙丁，地名没记清。"
    with setup([mixed]) as db:
        cue=ask(db)
        assert mixed in cue.text
        out["C14"]["same_sentence"]=verify(cue,"LowerBound",["南岸"])
    with setup([POS,POS.replace("青台","远洲").replace("南岸","北岸")]) as db:
        out["C06"]["tail_scope"]=verify(ask(db,"我做丙丁去了几处，在青台"),"ExactCount",["南岸"])
    return out


def budget():
    out={}
    for n in (2,3,4,8,16,1):
        lines=[f"我在青台的第{i}岸做完了丙丁，"+"风"*({8:23,16:35,1:512}.get(n,2))+"。" for i in range(n)]
        with setup(lines) as db:
            base=ask(db,byte_budget=600)
            elastic=ask(db,byte_budget=600,max_elastic_budget=1500)
            if n in (2,3,4):
                assert base==elastic
                out[f"D{n-1:02}"]=verify(elastic,"ExactCount",[f"第{i}岸" for i in range(n)])
            elif n==8:
                assert 900<=len(elastic.text.encode())<=1500 and base.inventory["clipped"]
                out["D04"]=verify(elastic,"ExactCount",[f"第{i}岸" for i in range(n)])
            else:
                assert elastic.inventory["clipped"] and elastic.evidence_status=="INCOMPLETE_EVIDENCE"
                out["D05" if n>1 else "D06"]=verify(elastic,"LowerBound" if n>1 else "Unresolved")
            assert len(elastic.text.encode())<=1500 and all(lines[int(i)] in elastic.text for i in elastic.proof_ids)
            if n==16:
                prev=0
                for b in (0,32,100,255,400,600,710,900,1050,1500):
                    cue=ask(db,byte_budget=b)
                    assert len(cue.text.encode())<=b and cue.inventory["count"]>=prev
                    prev=cue.inventory["count"]
                out["D07"]=prev
    with setup([POS]) as db:
        zero=ask(db,byte_budget=0,max_elastic_budget=1500)
        assert not zero.text and not zero.proof_ids
        out["D08"]=verify(zero,"Unresolved")
    return out


if __name__=="__main__":
    print(json.dumps(dict(B=examples(),C=coverage(),D=budget())))
