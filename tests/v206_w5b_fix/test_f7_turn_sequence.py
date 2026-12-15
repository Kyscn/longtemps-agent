"""Transactional counters, physical erasure, competing writers and real exports."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
import subprocess
from contextlib import ExitStack
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/v206_w1")]
import resource_limit
from persona_memory.workspaces.disk import RoleDisk
from persona_memory.app import Service
from persona_memory.ledger import LedgerStore, RawSpanInput
from persona_memory.store.api import Store, StoreError

OPEN=dict(audience_context="private",local_judgment="ok")
AT="2026-01-07T13:10:00+08:00"


def ctx(n,role="r",origin="main",session="s"):
    return dict(**OPEN,role_id=role,session_id=session,turn_id="t"+str(n),origin=origin)


def append(s,n,at=AT,**kwargs):
    c=ctx(n,**kwargs)
    p=dict(user_text="记录"+str(n),assistant_text="收到",user_event_ref="u"+str(n),
           assistant_event_ref="a"+str(n),op_id="append"+str(n),completed_at=at)
    response=s.handle(dict(type="request",contract="1.0",request_id=str(n),method="turn.append",context=c,payload=p))
    assert response["ok"],response
    return response["result"]["turn_ref"]


def body(s,c,key,op=None):
    coll="egg_turns" if c["origin"]=="egg" else "turns"
    epoch=s.current_epoch(c)
    number=s.next_turn_number(c,coll)
    v=dict(**c,turn=number,turn_seq=number,completed=True,completed_at=AT,at=AT,user_text=key,
           assistant_text="test",turn_ref=key,user_event_ref="ref"+key)
    return dict(expected_epoch=epoch,op_id=op or key,request_hash=key,
                changes=[dict(collection=coll,key=key,value=v,operation="upsert",create_turn=True)],
                export_keys=[dict(object_kind="egg_turn" if coll=="egg_turns" else "turn",object_id=key)])


def compete(path,key,op):
    with Store(path) as s:
        c=ctx(key)
        b=body(s,c,key,op)
        print("ready",flush=True)
        input()
        for _ in range(12):
            try:
                return s.commit(c,b)
            except StoreError as exc:
                assert exc.code=="conflict"
                try:
                    cached=s.rpc_receipt(c,op,key)
                except StoreError as err:
                    return err.code
                if cached:
                    return cached
                b=body(s,c,key,op)
        raise AssertionError("retry exhausted")


class Sequence(unittest.TestCase):
    def setUp(self):
        folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path=folder/"store.db"
        self.root=folder/"roles"
        self.reopen()

    def reopen(self):
        if hasattr(self,"s"):
            self.s.close()
        self.s=Service(self.path,self.root)
        self.db=self.s.store
        self.sql=self.db._db

    def tearDown(self):
        self.s.close()

    def add(self,n,expected=None,**kw):
        key=append(self.s,n,**kw)
        role=kw.get("role","r")
        turn=self.db.records(ctx(n,role),"turns")[key]
        self.assertEqual((turn["turn"],turn["turn_seq"]),(expected or n,)*2)
        receipt=json.loads(self.sql.execute("select receipt from operations where role=? and op_id=?",
                                            (role,"append"+str(n))).fetchone()[0])
        self.assertEqual(receipt["revisions"]["turns"][key],1)
        job,path=self.sql.execute("select job_id,new_path from exports where role=? and object_id=?",
                                  (role,key)).fetchone()
        self.assertIn(job,receipt["export_job_ids"])
        self.s.export(role)
        self.assertTrue((RoleDisk(self.root,role).business(path)).is_file(),path)
        return key

    def govern(self,n,action):
        ledger=LedgerStore.from_store(self.db)
        key="t"+str(n)
        ledger.ingest_span("r",RawSpanInput(key,"s","记录"+str(n),1700000000+n,"u"+str(n)),**OPEN)
        ledger.record_decision("r",action,key,1800000000+n,op_id=action+key,
            **({"scope_rule":dict(v=2,forbidden_terms=[])} if action=="SILENT_SCOPE" else {}))

    def test_continuous(self):
        for n in range(1,5): self.add(n)
        self.assertRaises(StoreError,self.db.records,ctx(1),"_turn_sequence")
        rows=self.sql.execute("select key,value from versions where collection='_turn_sequence'").fetchall()
        self.assertEqual([json.loads(v) for k,v in rows],[1,2,3,4])
        self.assertTrue(all(len(k)==64 for k,v in rows))

    def hidden(self,action,start):
        keys=[self.add(i) for i in (1,2,3)]
        for i in range(start,4): self.govern(i,action)
        self.assertFalse(set(keys[start-1:]) & self.db.records(ctx(1),"turns").keys())
        if action=="TOMBSTONE_DELETE":
            for table in ("heads","versions","exports"):
                col="object_id" if table=="exports" else "key"
                self.assertFalse(self.sql.execute(f"select 1 from {table} where {col}=?",(keys[-1],)).fetchone())
        self.add(4)
        if action!="TOMBSTONE_DELETE":
            self.assertRaises(StoreError,self.db.commit,ctx(5),body(self.db,ctx(5),keys[-1]))
            self.assertNotIn(keys[-1],self.db.records(ctx(1),"turns"))

    def test_last_silent(self): self.hidden("SILENT_SCOPE",3)
    def test_many_silent(self): self.hidden("SILENT_SCOPE",2)
    def test_all_silent(self): self.hidden("SILENT_SCOPE",1)
    def test_disable(self): self.hidden("DISABLE",3)
    def test_erase_max(self): self.hidden("TOMBSTONE_DELETE",3)
    def test_erase_all(self): self.hidden("TOMBSTONE_DELETE",1)

    def test_retired_revoked(self):
        key=self.add(1)
        self.db.commit(ctx(2),dict(op_id="retire",expected_epoch=self.db.current_epoch(ctx(1)),
                                changes=[dict(collection="turns",key=key,operation="retire")]))
        self.assertEqual(self.db.records(ctx(1),"turns")[key]["status"],"revoked")
        self.add(2)

    def test_restart(self):
        self.add(1)
        self.govern(1,"TOMBSTONE_DELETE")
        self.reopen()
        self.add(2)

    def test_legacy(self):
        self.assertEqual(self.sql.execute("pragma user_version").fetchone()[0],13)
        for i,(a,b) in enumerate([(2,8),("98",False),(-2,"bad")]):
            self.db.commit(ctx(i),dict(op_id="seed"+str(i),expected_epoch=i,changes=[
                dict(collection="turns",key=str(i),operation="upsert",value=dict(session_id="s",turn=a,turn_seq=b))]))
        self.add(9)
        self.govern(9,"TOMBSTONE_DELETE")
        for table in ("heads","versions"):
            self.sql.execute(f"delete from {table} where collection='_turn_sequence'")
        bound=self.db.next_turn_number(ctx(1),"turns")
        self.assertGreaterEqual(bound,max(9,self.db.current_epoch(ctx(1))+1))
        self.add(10,bound)
        self.add(11,bound+1)

    def parallel(self,keys,ops):
        with ExitStack() as stack:
            jobs=[stack.enter_context(subprocess.Popen([sys.executable,"-B","-X","utf8","-c",
                  "from test_f7_turn_sequence import *;print(json.dumps(compete(*sys.argv[1:])))",
                  self.path,k,op],cwd=Path(__file__).parent,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                  encoding="utf8")) for k,op in zip(keys,ops)]
            for job in jobs:
                stack.callback(job.kill)
            for job in jobs:
                self.assertEqual(job.stdout.readline().strip(),"ready")
            for job in jobs:
                job.stdin.write("\n")
                job.stdin.flush()
            results=[json.loads(job.communicate(timeout=60)[0]) for job in jobs]
            self.assertTrue(all(job.returncode==0 for job in jobs))
        rows=self.db.records(ctx(1),"turns")
        self.assertEqual(sorted(v["turn"] for v in rows.values()),list(range(1,len(set(ops))+1)))
        self.assertEqual(self.sql.execute("select count(distinct new_path) from exports where collection='turns'").fetchone()[0],len(rows))
        self.s.export("r")
        for path, in self.sql.execute("select new_path from exports where collection='turns'"):
            self.assertTrue((RoleDisk(self.root,"r").business(path)).is_file())
        return results

    def test_same_op_same_request(self):
        a,b=self.parallel(["x","x"],["o","o"])
        self.assertEqual(a,b)

    def test_same_op_different_request(self):
        self.assertEqual(self.parallel(["x","y"],["o","o"]).count("conflict"),1)

    def test_competing_ops(self):
        self.parallel("abcd","abcd")

    def test_rollback_retry(self):
        c=ctx(1)
        b=body(self.db,c,"x")
        with patch.object(self.db,"_queue",side_effect=RuntimeError):
            self.assertRaises(RuntimeError,self.db.commit,c,b)
        self.assertIsNone(self.db.rpc_receipt(c,"x","x"))
        self.assertEqual(self.db.next_turn_number(c,"turns"),1)
        self.assertFalse(self.db.records(c,"turns"))
        self.db.commit(c,b)
        bad=body(self.db,c,"y")
        bad["changes"][0]["value"]["turn_seq"]=1
        self.assertRaises(StoreError,self.db.commit,c,bad)
        self.assertEqual(self.db.next_turn_number(c,"turns"),2)

    def test_partitions_month(self):
        self.add(1)
        self.add(2,at=AT.replace("-01-","-02-"))
        self.add(3,1,role="r2")
        self.add(4,1,session="other")
        c=ctx(5,origin="egg")
        self.db.commit(c,body(self.db,c,"egg"))
        self.s.export("r")
        self.assertEqual(self.db.next_turn_number(c,"egg_turns"),2)
        self.assertEqual(self.db.next_turn_number({**ctx(6),"user_id":"someone"},"turns"),3)

    def test_export_collision(self):
        key=self.add(1)
        path=self.sql.execute("select new_path from exports where object_id=?",(key,)).fetchone()[0]
        old=RoleDisk(self.root,"r").business(path)
        data=old.read_bytes()
        c=ctx(2)
        b=body(self.db,c,"foreign")
        with patch("persona_memory.workspaces.layout.relative_path",return_value=path):
            with self.assertRaises(StoreError) as exc: self.db.commit(c,b)
        self.assertEqual(exc.exception.code,"conflict")
        self.assertIsNone(self.db.rpc_receipt(c,"foreign","foreign"))
        self.assertEqual(self.sql.execute("select count(*) from exports where new_path=?",(path,)).fetchone()[0],1)
        self.add(2)
        self.assertEqual(old.read_bytes(),data)

    def update(self,key,value,op="edit"):
        return dict(op_id=op,expected_epoch=self.db.current_epoch(ctx(1)),
                    changes=[dict(collection="turns",key=key,value=value,operation="upsert")],
                    export_keys=[dict(object_kind="turn",object_id=key)])

    def sequence_rows(self):
        return self.sql.execute("SELECT * FROM versions WHERE collection='_turn_sequence'").fetchall()

    def reject(self,c,transaction):
        def snapshot():
            return (self.db.current_epoch(c),self.sequence_rows(),
                    [self.sql.execute("SELECT * FROM "+table).fetchall()
                     for table in ("versions","heads","exports","operations")])
        before=snapshot()
        with self.assertRaises(StoreError) as error:
            self.db.commit(c,transaction)
        self.assertEqual(error.exception.code,"conflict")
        self.assertEqual(snapshot(),before)

    def test_completed_in_place_updates(self):
        key=self.add(1)
        seq=self.sequence_rows()
        for i,change in enumerate([dict(assistant_text="改过的答复"),dict(private=True,public=False),
                                   dict(at=AT.replace("13:","14:")),dict(project_id="archive"),
                                   dict(user_record_public=True),{}]):
            row=self.db.records(ctx(1),"turns")[key]
            row.update(change)
            if not change:
                row.pop("user_record_public")
            self.db.commit(ctx(2,session="admin"),self.update(key,row,"edit"+str(i)))
            actual=self.db.records(ctx(1),"turns")[key]
            self.assertEqual(actual,{**row,"revision":row["revision"]+1})
            self.assertEqual(self.sequence_rows(),seq)
            self.assertEqual(self.db.next_turn_number(ctx(1),"turns"),2)

    def retire(self,key):
        self.db.commit(ctx(2),dict(op_id="retire",expected_epoch=self.db.current_epoch(ctx(2)),
                       changes=[dict(collection="turns",key=key,operation="retire")]))

    def test_retire_restore_same_turn(self):
        key=self.add(1)
        turn=self.db.records(ctx(1),"turns")[key]
        seq=self.sequence_rows()
        self.retire(key)
        self.assertEqual(self.db.records(ctx(1),"turns")[key]["status"],"revoked")
        self.db.commit(ctx(2),self.update(key,turn))
        self.assertEqual(self.db.records(ctx(1),"turns")[key],{**turn,"revision":3})
        self.assertEqual(self.sequence_rows(),seq)
        self.add(2)

    def test_sequence_identity_immutable(self):
        key=self.add(1)
        turn=self.db.records(ctx(1),"turns")[key]
        for field in ("turn","turn_seq","session_id","turn_ref"):
            numeric=field in ("turn","turn_seq")
            for replacement in ([None,2,True] if numeric else [None,"other"]):
                with self.subTest(field=field,replacement=replacement):
                    row=turn.copy()
                    if replacement is None:
                        del row[field]
                    else:
                        row[field]=replacement
                    # Reserve another number first so rollback must undo real writes.
                    tx=body(self.db,ctx(2),"staged")
                    tx["changes"].extend(self.update(key,row)["changes"])
                    self.reject(ctx(2),tx)
        self.add(2)

    def test_create_existing_always_conflicts(self):
        key=self.add(1)
        self.reject(ctx(2),body(self.db,ctx(2),key,"create-live"))
        self.retire(key)
        self.reject(ctx(2),body(self.db,ctx(2),key,"create-retired"))

    def test_hidden_update_without_create(self):
        for n,action in enumerate(("SILENT_SCOPE","DISABLE"),1):
            with self.subTest(action=action):
                key=self.add(n)
                row=self.db.records(ctx(n),"turns")[key]
                self.govern(n,action)
                row["assistant_text"]="覆盖"
                self.reject(ctx(n),self.update(key,row))
                self.assertNotIn(key,self.db.records(ctx(n),"turns"))

    def test_unflagged_create_and_egg_partition(self):
        for i,(origin,collection,number) in enumerate([("main","turns",1),("main","turns",2),
                                                       ("egg","egg_turns",1),("egg","egg_turns",2)],1):
            c=ctx(i,origin=origin)
            tx=body(self.db,c,"item"+str(i))
            item=tx["changes"][0]
            del item["create_turn"]
            self.assertEqual(item["value"]["turn_seq"],number)
            item["value"]["turn_seq"]+=1
            self.reject(c,tx)
            self.assertEqual(self.db.next_turn_number(c,collection),number)
            item["value"]["turn_seq"]=number
            self.db.commit(c,tx)
            self.assertEqual(self.db.next_turn_number(c,collection),number+1)
        self.assertEqual(self.db.next_turn_number(ctx(5),"turns"),3)
