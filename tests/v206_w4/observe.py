"""A real attach / runtime authority / service pair, with offline model transport."""
import json
import os
import subprocess
import sys
from datetime import datetime,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path[:0]=[str(ROOT/"tests/v206_bench"),str(ROOT/"tests/v206_w1"),str(ROOT)]
import resource_limit
import worker
from scorer import materials,result,inventory,source_ids,clipped
from persona_memory.ledger import LedgerStore

cases=[c for c in json.loads((ROOT/"tests/v206_bench/reports/dataset.json").read_text("utf8")) if c["id"].startswith("I")]


def database(service):
    db=service.store._db
    events=list(db.execute("SELECT turn_id,event_id,quote FROM v2_bitemporal_events"))
    states=service.store._records(db,"role-a","batches")
    coverage={v["turn_id"]:v["state"] for v in states.values() if v.get("kind")=="annotation_coverage"}
    assert all(eid.startswith(turn+".ann.") and eid.split(".")[-1].isdecimal() for turn,eid,_ in events)
    return dict(events=len(events),coverage=coverage)


def run(rows,path,withdraw=None,**opts):
    with TemporaryDirectory() as tmp,subprocess.Popen(["node",HERE/"host.mjs"],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,encoding="utf8",bufsize=1) as node:
        def send(value):
            node.stdin.write(json.dumps(value,ensure_ascii=False)+"\n")
            node.stdin.flush()
        send(dict(rows=rows,automatic=path!="off",delay=path=="raw",policy=tmp,**opts))
        policy=json.loads(node.stdout.readline())["authority"]
        clock=[rows[0]["at"]]
        turns=[]
        with patch.dict(os.environ,**policy),worker.Service(Path(tmp)/"main.db",Path(tmp)/"roles",
            clock=lambda:datetime.fromtimestamp(clock[0],timezone.utc)) as s:
            for line in node.stdout:
                msg=json.loads(line)
                if "start" in msg:
                    n=msg["start"]
                    clock[0]=rows[n-1]["at"]
                    if n==len(rows):
                        if withdraw:
                            tid=next(x["context"]["turn_id"] for x in turns[withdraw-1]["calls"]
                                     if x["method"]=="ledger.ingest_turn")
                            LedgerStore.from_store(s.store).record_decision("role-a","DISABLE",tid,clock[0]-1,op_id="withdraw")
                        before=database(s)
                    turns.append(dict(calls=[]))
                elif "rpc" in msg:
                    req=msg["rpc"]
                    res=s.handle(dict(type="request",contract="1.0",request_id="offline",**req))
                    turns[-1]["calls"].append(dict(**req,response=res))
                    worker.vectors.clear()
                    send(res)
                elif "end" in msg:
                    turns[-1].update(msg["end"])
                elif "done" in msg:
                    node.stdin.close()
                    assert node.wait(10)==0 and len(turns)==len(rows)
                    return turns,before
                else:
                    raise RuntimeError(msg)
        raise RuntimeError("unexpected EOF")


def observe(c,path):
    g=c["gold"]
    turns,before=run(c["rows"],path,g.get("revoke"))
    last=turns[-1]
    cue=result(last,"ledger.prepare_cue")
    public=cue.get("inventory") or {}
    scores={}
    for label,budget in (("600B",600),("native",None)):
        w0=inventory(c,last,budget)
        mat=clipped(materials(last),budget)
        proof=cue.get("proof_ids",[])
        ok=(public.get("state")==g["state"] and public.get("count")==len(g["members"])
            and set(public["members"])==set(g["members"]) and all(x in mat for x in g["members"])
            and all(c["rows"][i-1]["text"] in mat for i in g["sources"])
            and set(source_ids(c,g["sources"]))<=set(proof)
            and not set(proof).intersection(source_ids(c,g["forbidden"]))
            and w0["ok"] and not w0["unsupported_exact"] and cue["text"] in mat)
        scores[label]=dict(ok=ok,w0=w0)
    if path=="auto":
        ready=bool(before["events"]) if g["members"] else before["events"]==0
        ready=ready and len(before["coverage"])==len(turns)-1
    else:
        ready=not before["events"] and not before["coverage"]
        if path=="off":
            ready=ready and not any(x["method"]=="job.prepare" for t in turns for x in t["calls"])
    ok=ready and all(v["ok"] for v in scores.values())
    if not ok:
        print(c["id"],path,public,before,materials(last)[:170],[(x["method"],x["response"].get("error"))
            for t in turns for x in t["calls"] if not x["response"]["ok"]][:4],file=sys.stderr)
    return dict(ok=ok,paths=scores,public=public,db=before,answer=last["answers"])


if __name__=="__main__":
    print(json.dumps({c["id"]+"/"+p:observe(c,p) for c in cases[int(sys.argv[1])::int(sys.argv[2])]
                      for p in ("raw","auto","off")},ensure_ascii=False))
