"""Subprocess inside a git archive. The only patched product method is HTTP model I/O."""
import sys, json, subprocess, tempfile, hashlib, time, gzip
from datetime import datetime, timezone
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(Path.cwd()))
def block(event,args):
    if event in ("socket.connect","socket.getaddrinfo","socket.sendto"):
        raise RuntimeError("offline")
sys.addaudithook(block)
from persona_memory.app.service import Service
from persona_memory.retrieval.local_embedding import LocalEmbedding,MODEL,DIM

def vector(s):
    v=[0.0]*DIM
    for i in range(len(s)):
        for n in (1,2):
            v[int.from_bytes(hashlib.blake2s(s[i:i+n].encode(),digest_size=2).digest())%DIM]+=n
    return v

def fake(self,path,body=None,timeout=1):
    if path=="/api/tags":return {"models":[dict(name=MODEL,digest="lt206")]}
    assert path=="/api/embed"
    vectors.append(body)
    return {"embeddings":[vector(s) for s in body["input"]]}
LocalEmbedding.request=fake
vectors=[]

def rpc(s,request):
    if request["method"]=="ledger.prepare_cue":
        p=request["payload"]
        assert not p.get("force_recall") and not {"topic","slot_key","claims"}.intersection(p)
    assert not request["context"].get("paragraph_boundary")
    return s.handle(dict(type="request",contract="1.0",request_id="bench",**request))

def play(node,service,config,clock):
    def send(o):
        node.stdin.write(json.dumps(o,ensure_ascii=False)+"\n")
        node.stdin.flush()
    sends=[]
    diagnostic=False
    send(config)
    for line in node.stdout:
        row=json.loads(line)
        if "start" in row:
            n=row["start"]
            clock[0]=config["rows"][n-1]["at"]
            sends.append(dict(calls=[],vectors=[]))
        elif "diagnostic" in row:
            diagnostic=row["diagnostic"]
        elif "rpc" in row:
            req=row["rpc"]
            result=rpc(service,req)
            sends[-1].setdefault("challenge_calls" if diagnostic else "calls",[]).append(dict(**req,response=result))
            sends[-1]["vectors"].extend(vectors)
            vectors.clear()
            send(result)
        elif "end" in row:
            sends[-1].update(row["end"])
        elif "done" in row:
            assert len(sends)==len(config["rows"])
            return sends
        else:raise RuntimeError(row)
    raise RuntimeError("host terminated")

def start():
    return subprocess.Popen(["node",HERE/"host.mjs"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                            encoding="utf8",bufsize=1)

def sample(config):
    node=start()
    clock=[0]
    t=time.monotonic()
    try:
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            with Service(path/"main.db",path/"roles",clock=lambda:datetime.fromtimestamp(clock[0],timezone.utc)) as s:
                evidence=play(node,s,config,clock)
                for obs in evidence[:2]+evidence[-1:]:
                    print([(x["method"],x["response"].get("error",x["response"].get("result",{}).get("locked"))) for x in obs["calls"]])
                    print(obs["context"][:250],obs["answers"],[m.get("purpose") for m in obs["out"]])
                print(len(evidence),time.monotonic()-t,flush=True)
    finally:
        node.stdin.close()
        node.wait()
if __name__=="__main__" and len(sys.argv)==1:
    sample(json.load(sys.stdin))


def tables(s):
    db=s.store._db
    data={"main":db.execute("pragma user_version").fetchone()[0]}
    if hasattr(s.store,"ledger_index"):
        with s.store.ledger_index.connection() as con:
            data["side"]=con.execute("SELECT value FROM idx_meta WHERE key='index_schema_version'").fetchone()[0]
            data["ddl"]=dict(con.execute("SELECT name,sql FROM sqlite_master WHERE name IN ('indexed_spans','span_fts','span_vectors','span_sessions','span_entities','span_slots')"))
            data["available"]=con.execute("select count(*) from span_vectors").fetchone()[0]
        data["events"]=db.execute("SELECT count(*) FROM v2_bitemporal_events").fetchone()[0]
        data["spans"]=db.execute("SELECT count(*) FROM v2_raw_spans").fetchone()[0]
    data["collections"]=dict(db.execute("select collection,count(*) from versions group by collection"))
    return data

def execute(cfg):
    clock=[cfg["rows"][0]["at"]]
    vectors.clear()
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)
        with Service(path/"main.db",path/"roles",clock=lambda:datetime.fromtimestamp(clock[0],timezone.utc)) as s:
            if "race" in cfg:
                from race import run
                return dict(probe=run(s,path,cfg,vectors),db=tables(s))
            node=start()
            try:
                if "action" in cfg:
                    from controls import governed
                    return governed(s,path,cfg,node,clock,play,tables,vectors)
                return dict(turns=play(node,s,cfg,clock),db=tables(s))
            finally:
                node.stdin.close()
                node.wait(10)

if __name__=="__main__" and len(sys.argv)>1:
    import traceback
    for line in sys.stdin:
        spec=json.loads(line)
        t=time.monotonic()
        try:result=execute(spec["input"])
        except Exception:result=dict(exception=traceback.format_exc())
        with gzip.open(spec["dest"],"wt",encoding="utf8",compresslevel=3) as out:
            json.dump(result,out,ensure_ascii=False,separators=(",",":"))
        print(json.dumps(dict(seconds=round(time.monotonic()-t,3),error=result.get("exception"))),flush=True)

