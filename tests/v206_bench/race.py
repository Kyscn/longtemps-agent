"""Two physical connections. Hook callbacks run outside the production transaction."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from hashlib import sha256
from datetime import datetime, timezone
from persona_memory.ledger import LedgerStore,RawSpanInput
from persona_memory.app.service import Service
from __main__ import rpc,play,start

ROLE="role-a"
OPEN=dict(audience_context="private",local_judgment="ok")

def call(s,method,**payload):
    ctx=dict(role_id=ROLE,session_id="rear",turn_id="front",origin="worker" if method=="ledger.sync_index" else "main",**OPEN)
    reply=rpc(s,dict(context=ctx,method=method,payload=payload))
    assert reply["ok"],reply
    return reply["result"]

def snapshot(index):
    with index.connection() as db:
        return {key:sha256(raw).hexdigest() for key,raw in db.execute("""
          SELECT turn_id,norm_vec_blob FROM indexed_spans JOIN span_vectors USING(role,span_id)
          WHERE role=? AND indexed_spans.auth_epoch=span_vectors.auth_epoch
          AND indexed_spans.text_hash=span_vectors.text_hash""",(ROLE,))}

def run(s,path,cfg,vectors):
    point,op,target=cfg["race"]
    rows=cfg["rows"]
    query=rows[-1]
    now=query["at"]
    a=LedgerStore.from_store(s.store)
    def add(store,i,r):
        store.ingest_span(ROLE,RawSpanInput(str(i),"bay",r["text"],r["at"],"seed"+str(i)),**OPEN)
    for i,r in enumerate(rows[:-1],1):add(a,i,r)
    def sync():return call(s,"ledger.sync_index",batch_size=64)
    audit=dict(vectors=vectors)
    order=audit["order"]=[]
    with Service(path/"main.db",path/"peer",clock=lambda:datetime.fromtimestamp(now,timezone.utc)) as peer:
        b=LedgerStore.from_store(peer.store)
        assert s.store._db is not peer.store._db
        def revoke(store,i,oid):
            return store.record_decision(ROLE,"DISABLE",str(i),now-1,op_id=oid)
        def trace(tag):
            def sql(line):
                word=line.split(" ",1)[0]
                if word in ("BEGIN","COMMIT","ROLLBACK"):order.append(tag+"."+line)
            return sql
        if op=="hot":
            audit["warm"]=sync()
            before=audit["before"]=snapshot(a.ledger_index)
            order.append("warm")
            revoke(b,target,"withdraw")
            order.append("committed")
            after=audit["after"]=snapshot(a.ledger_index)
            order.append("snapshot")
            audit["unchanged"]=sum(after.get(k)==h for k,h in before.items() if k!=str(target))
            audit["available"]=len(after)
            # Only the actual host may schedule recovery after its foreground read.
            audit["warm_payloads"]=list(vectors)
            vectors.clear()
            node=start()
            try:
                front=play(node,peer,dict(rows=[query],mode=True),[now])[0]
                audit["front"]=front
                audit["cue"]=next(r["response"]["result"] for r in front["calls"] if r["method"]=="ledger.prepare_cue")
            finally:
                node.stdin.close()
                node.wait(10)
            order.append("foreground")
            audit["recovery"]=sync()
            order.append("recovered")
            audit["restored"]=snapshot(a.ledger_index)
            others={r["text"].rstrip("。") for i,r in enumerate(rows[:-1],1) if i!=target}
            audit["reencoded"]=sum(t.rstrip("。") in others for m in front["vectors"]+vectors for t in m["input"])
            return audit
        entered,release=Event(),Event()
        def pause(h,**data):
            if h==point and not entered.is_set():
                audit["arrival"]=dict(point=h,main=data["main_in_transaction"],side=data["side_in_transaction"])
                order.append(h)
                entered.set()
                if not release.wait(60):raise TimeoutError(h)
        a.ledger_index._observe=pause
        s.store._db.set_trace_callback(trace("A"))
        peer.store._db.set_trace_callback(trace("B"))
        # H7 is the post-commit notification of a separate mutation.
        other=next(i for i in (1,2,3) if i!=target and i!=target%3+1)
        if point=="H7":
            add(a,4,dict(text="新收的一包麻籽已晾干。",at=now-3))
        def background():
            if point=="H7":
                revoke(a,4,"withdraw-four")
                return sync()
            return sync()
        with ThreadPoolExecutor(1) as pool:
            pending=pool.submit(background)
            try:
                if not entered.wait(45):
                    raise RuntimeError(f"unreached {point}: {pending.result(timeout=2)}")
                if op=="add":add(b,5,dict(text="小号纸盒另装了一包槐米。",at=now-2))
                elif op=="revoke":revoke(b,target,"withdraw")
                elif op=="other":revoke(b,other,"other")
                else:
                    audit["during"]=call(peer,"ledger.prepare_cue",text=query["text"],recall_mode="hybrid",online_query_only=True)
                order.append("B.done")
            finally:
                order.append("release")
                release.set()
            audit["published"]=pending.result(timeout=60)
        s.store._db.set_trace_callback(None)
        peer.store._db.set_trace_callback(None)
        audit["after"]=snapshot(a.ledger_index)
        audit["recovery"]=sync()
        audit["restored"]=snapshot(a.ledger_index)
        audit["background_inputs"]=list(vectors)
        vectors.clear()
        node=start()
        try:
            audit["front"]=play(node,peer,dict(rows=[query],mode=True),[now])[0]
            audit["cue"]=next(x["response"]["result"] for x in audit["front"]["calls"] if x["method"]=="ledger.prepare_cue")
        finally:
            node.stdin.close()
            node.wait(10)
        return audit
