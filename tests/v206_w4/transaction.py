"""Store-level transaction probes, including a fault after all version writes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
import json
import os
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"tests"/p) for p in ("v206_w1","v206_w2")]+[str(ROOT)]
import resource_limit
import probes
from persona_memory.app.service import Service
from persona_memory.app.common import change
from persona_memory.app.extract_retry import fingerprint
from persona_memory.app.runtime_authority import _key
from persona_memory.ledger import LedgerStore,RawSpanInput,StageManager
from persona_memory.ledger.annotations import content_hash
from persona_memory.store.index_coordination import metrics

C=dict(role_id="r",session_id="s",turn_id="worker",user_id="local-user",origin="worker",
       at=datetime.fromtimestamp(20000,timezone.utc).isoformat(),**probes.OPEN)
LINE="我在青台的南岸做完了丙丁"
MARK="Erasure647214"


def seed(store,n=1,**fields):
    rows=store._db.execute("SELECT turn_id,full_text FROM v2_raw_spans ORDER BY rowid").fetchall()
    assert len(rows)==n
    changes=[]
    writable={}
    for t,text in rows:
        ref="ref-"+t
        writable[ref]=content_hash(text)
        changes.append(change("evidence",ref,dict(ref=ref,session_id="s",user_id=C["user_id"],turn_id=t,
                             origin="main",speaker="user",at=C["at"],text=text)))
    job=dict(purpose="extract",source_refs=list(writable),expected_epoch=1,job_id="extract",role_id="r",
             messages=[{},dict(content=json.dumps(dict(writable=[dict(ref="ref-"+t,text=text,session_id="s",
             at=C["at"]) for t,text in rows],overlap=[],candidates=[],policy={})))])
    row=dict(purpose="extract",status="prepared",session_id="s",batch_id="batch",worker_user=C["user_id"],
             worker_session="s",source_refs=list(writable),writable_hashes=writable,permission_version=0,
             extract_fingerprint=fingerprint(),job=job,**fields)
    changes.append(change("batches","extract",row))
    store.commit(C,dict(op_id="seed",expected_epoch=0,changes=changes))


def rpc(s,op="supplement",*,ctx=C,job="extract",**kwargs):
    item=dict(source_ref="ref-1",quote=LINE,action="丙丁",place="南岸")
    return s.handle(dict(type="request",contract="1.0",request_id="test",method="ledger.append_annotation",
        context=ctx,payload=dict(op_id=op,job_id=job,annotations=[{**item,**kwargs}])))


def checks():
    out={}
    def mark(n,ok):
        assert ok,n
        out["A%02d"%n]=True
    def fixture(tmp,text=LINE+"。",**kwargs):
        s=Service(Path(tmp)/"main.db",Path(tmp)/"roles")
        db=LedgerStore.from_store(s.store)
        db.ingest_span("r",RawSpanInput("1","s",text,1,"put",**kwargs),**probes.OPEN)
        seed(s.store)
        return s
    with TemporaryDirectory() as tmp,fixture(tmp) as s:
        db=s.store._db
        first=rpc(s)
        mark(1,first["ok"] and first==rpc(s))
        mark(2,rpc(s,place="西岸")["error"]["code"]=="conflict")
        with ThreadPoolExecutor(3) as pool:
            calls=list(pool.map(lambda n:rpc(s,str(n)),range(8)))
        mark(3,all(x["ok"] for x in calls) and db.execute("SELECT count(*) FROM v2_bitemporal_events").fetchone()[0]==1)
        mark(4,all(not rpc(s,"fault",**{k:v})["ok"] for k,v in (
             ("action","伪"),("place","青台"),("object","青台"),("scope","南岸"),("time_surface","昨天"),
             ("speaker","user"),("role","r"),("manual",True),("event_id","fake"),("source_ref","readonly"))))
        mark(5,all(not rpc(s,"cross",ctx={**C,k:v})["ok"] for k,v in (
             ("origin","main"),("role_id","other"),("user_id","other"),("session_id","other"),("manual",True)))
             and not rpc(s,"cross",job="unknown")["ok"])
        ledger=LedgerStore.from_store(s.store)
        ledger.record_decision("r","DISABLE","1",20001,op_id="hide")
        blocked=not rpc(s,"hidden")["ok"]
        ledger.revoke_decision("r",1,20002,op_id="restore")
        mark(6,blocked and not rpc(s,"restored")["ok"])
    with TemporaryDirectory() as tmp,fixture(tmp,LINE+"。"+LINE+"。") as s:
        mark(7,not rpc(s)["ok"] and rpc(s,left_anchor="。")["ok"] and
             s.store._db.execute("SELECT char_start FROM v2_bitemporal_events").fetchone()[0]==len(LINE)+1)
    with TemporaryDirectory() as tmp,fixture(tmp,"旁人说『"+LINE+"』。") as s:
        mark(8,not rpc(s)["ok"])
    with TemporaryDirectory() as tmp,fixture(tmp,speaker="assistant") as s:
        mark(9,not rpc(s)["ok"])
    with TemporaryDirectory() as tmp,fixture(tmp,speaker="external",source_domain="external_web") as s:
        mark(10,not rpc(s)["ok"])
    with TemporaryDirectory() as tmp,fixture(tmp) as s:
        db=s.store._db
        def abort(*args):
            assert db.execute("SELECT count(*) FROM v2_bitemporal_events").fetchone()[0]==1
            assert db.execute("SELECT count(*) FROM heads WHERE collection='memories'").fetchone()[0]==1
            raise ValueError("late abort")
        payload=dict(job_id="extract",op_id="complete",output=dict(proposals=[dict(
            action="create",target_id=None,expected_revision=None,evidence_refs=["ref-1"],
            quotes=[dict(ref="ref-1",quote=LINE+"。")],reason="原话",fields=dict(body=LINE+"。",kind="fact",
            owner_role="user",entities=[],topics=[],attributes=[],importance=1,trait_matches={},event_date=None))]))
        def finish():
            return s.handle(dict(type="request",contract="1.0",request_id="t",method="job.complete",context=C,payload=payload))
        with patch.object(s.store,"_queue",side_effect=abort) as fault:
            bad=finish()
        assert fault.called,(bad,fault.called)
        mark(11,not bad["ok"] and not db.execute("SELECT 1 FROM v2_bitemporal_events").fetchone() and
             not db.execute("SELECT 1 FROM operations WHERE op_id='complete'").fetchone() and
             not db.execute("SELECT 1 FROM heads WHERE collection='memories'").fetchone() and
             s.store._current(db,"r","batches","extract")["status"]=="prepared")
        reply=finish()
        mark(12,reply["ok"] and reply==finish() and db.execute("SELECT count(*) FROM v2_cue_links").fetchone()[0]>0)
    with TemporaryDirectory() as tmp:
        path=Path(tmp)/"authority.json"
        ticket=dict(runtime_id="session",global_generation=1,role_generation=0,session_generation=0,turn_generation=0)
        doc=dict(runtime_id="session",global_generation=1,privacyMode=False,enabled=True,sessions={},turns={},
                 roles={_key("r"):dict(role_generation=0,localOnlyMode=False,autoConsolidate=False)})
        path.write_text(json.dumps(doc))
        with patch.dict(os.environ,LONGTEMPS_AUTH_FILE=str(path),LONGTEMPS_RUNTIME="session"),fixture(tmp) as s:
            c={**C,"runtime":ticket}
            mark(13,not rpc(s,ctx=c)["ok"] and not rpc(s,ctx={**c,"manual":True})["ok"])
            doc["manual"]={_key("r","s","worker"):"issued"}
            path.write_text(json.dumps(doc))
            c.update(manual=True,manual_ticket="issued")
            mark(14,not rpc(s,ctx=c)["ok"])
            row=s.store._current(s.store._db,"r","batches","extract")
            row.update(manual=True,manual_run="requested",authority=json.dumps(ticket,sort_keys=True))
            row["job"]["expected_epoch"]=2
            s.store.commit(C,dict(op_id="manual",expected_epoch=1,changes=[change("batches","extract",row)]))
            mark(15,rpc(s,ctx=c)["ok"])
            doc["global_generation"]+=1
            path.write_text(json.dumps(doc))
            mark(16,not rpc(s,"stale",ctx=c)["ok"])
    return out


def performance():
    with probes.pair() as (a,b,path):
        probes.scale.populate(a,10000)
        seed(a.store,10000)
        enc=probes.scale.Encoder()
        assert probes.sync(a,enc)["published"]==10000
        before=probes.snap(a)
        enc.calls.clear()
        with a.ledger_index.send_gate.hold(),patch.object(a.ledger_index,"renew_annotations",
                wraps=a.ledger_index.renew_annotations) as renew:
            a.store.commit(C,dict(op_id="bulk",expected_epoch=1,changes=[],annotation_request=dict(job_id="extract")))
        assert renew.call_count==1 and probes.snap(b)==before and not enc.calls
        assert a.store._db.execute("SELECT count(DISTINCT turn_id) FROM v2_bitemporal_events").fetchone()[0]==10000
        diag=probes.stats()
        with metrics(diag):
            start=perf_counter()
            probes.decide(b,"10000")
            ms=(perf_counter()-start)*1000
        after=probes.snap(a)
        assert len(after)==9999 and after=={k:v for k,v in before.items() if k[0]!="10000"}
        assert probes.sync(a,enc)["published"]==0 and not enc.calls
        print("annotated revoke",ms,file=sys.stderr,flush=True)
        assert ms<=350,(ms,diag)
        return dict(ms=ms,metrics=diag,unchanged=len(after),reencoded=len(enc.calls))


def erasure():
    from persona_memory.app.role_catalog import RoleCatalog
    result={}
    for action in ("DISABLE","SILENT_SCOPE","TOMBSTONE_DELETE","role"):
        with TemporaryDirectory() as tmp,Service(Path(tmp)/"main.db",Path(tmp)/"roles") as s:
            ledger=LedgerStore.from_store(s.store)
            probes.add(ledger,1,LINE+MARK+"。")
            seed(s.store)
            assert rpc(s,quote=LINE+MARK,action="丙丁"+MARK)["ok"]
            probes.sync(ledger)
            db=s.store._db
            if action=="role":
                cat=RoleCatalog(s,"r")
                w=cat.call(dict(action="warn",id="r",revision=cat.call(dict(action="list"))["revision"]))
                cat.call(dict(action="delete",id="r",token=w["token"],name=w["name"]))
            else:
                probes.decide(ledger,"1",action)
            retained=action in ("DISABLE","SILENT_SCOPE")
            for table in ("v2_bitemporal_events","v2_cue_links","v2_raw_spans"):
                assert bool(db.execute("SELECT 1 FROM "+table).fetchone())==retained,(action,table)
            assert bool(db.execute("SELECT 1 FROM versions WHERE value LIKE '%annotation_coverage%'").fetchone())==retained
            if retained:
                cue=StageManager(ledger).prepare_recall("r","我在青台做丙丁"+MARK+"去了几处？",21000,21000,
                                                        session_id="s",**probes.OPEN)
                assert not cue.proof_ids and MARK not in cue.text
            else:
                for path in Path(tmp).rglob("*"):
                    if path.is_file():
                        assert all(MARK.encode(enc) not in path.read_bytes() for enc in ("utf8","utf-16-le")),path
            result[action]=dict(retained=retained,exposed=False)
    return result


if __name__=="__main__":
    if "performance" in sys.argv:
        print(json.dumps(performance()))
    else:
        print(json.dumps(dict(A=checks(),erasure=erasure())))
