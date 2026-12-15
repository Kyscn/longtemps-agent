"""Governance actions are issued after the source is durable, before a fresh session."""
from persona_memory.ledger import LedgerStore
from persona_memory.app.role_catalog import RoleCatalog
from __main__ import rpc

def governed(s,path,cfg,node,clock,play,tables,vectors):
    rows=cfg["rows"]
    op=cfg["action"]
    options={k:v for k,v in cfg.items() if k!="action"}
    worker=op=="worker"
    before=play(node,s,{**options,"rows":rows if worker else rows[:-1]},clock)
    ctx=dict(role_id="role-a",session_id="action",turn_id="admin",origin="main",
             audience_context="private",local_judgment="ok")
    evidence=dict(before=tables(s))
    if worker:
        ctx.update(origin="worker",audience_context="bystander_present",local_judgment="error")
        evidence["worker"]=[rpc(s,dict(context=ctx,method=m,payload=p)) for m,p in (
            ("job.status",{}),("job.prepare",dict(purpose="extract",reason="auto")),("ledger.sync_index",{}))]
        evidence["vectors"]=list(vectors)
        return dict(turns=before,db=tables(s),governance=evidence)
    clock[0]=rows[-1]["at"]-1
    ledger=LedgerStore.from_store(s.store)
    target=rows[0]["text"][:2]
    def residues():
        found={}
        for f in path.rglob("*"):
            if f.is_file():
                raw=f.read_bytes()
                found[f.relative_to(path).as_posix()]=sum(raw.count(target.encode(codec)) for codec in ("utf8","utf-16-le"))
        return found
    evidence["pre_bytes"]=residues()
    if op=="delete":
        cat=RoleCatalog(s,"role-a")
        w=cat.call(dict(action="warn",id="role-a",revision=cat.call(dict(action="list"))["revision"]))
        cat.call(dict(action="delete",id="role-a",token=w["token"],name=w["name"]))
    elif op in ("disable","withdraw"):
        for t in before[-1:] if op=="withdraw" else before:
            tid=next(x["context"]["turn_id"] for x in t["calls"] if x["method"]=="ledger.ingest_turn")
            ledger.record_decision("role-a","DISABLE",tid,clock[0],op_id="withdraw"+tid)
    else:
        reply=rpc(s,dict(context=ctx,method="ledger.forget_entity",payload=dict(
            op_id="govern",entity_key=target,mode=op)))
        assert reply["ok"],reply
        evidence["receipt"]=reply["result"]
    evidence["post_bytes"]=residues()
    evidence["post"]=tables(s)
    evidence["queue_hits"]={}
    db=s.store._db
    for name, in db.execute("select name from sqlite_master where type='table'"):
        if "queue" in name or name in ("versions","v2_raw_spans","v2_bitemporal_events","host_events","operations"):
            evidence["queue_hits"][name]=sum(target in str(tuple(r)) for r in db.execute('SELECT * FROM "' + name + '"'))
    after=[] if op=="delete" else play(node,s,{**options,"rows":rows[-1:]},clock)
    return dict(turns=before+after,db=tables(s),governance=evidence)

