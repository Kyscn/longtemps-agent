"""Only the embedding HTTP transport is replaced, including in both host children."""
import json, os, sys, time
from pathlib import Path

def offline(event,args):
    if event in ("socket.connect","socket.getaddrinfo","socket.sendto"):
        raise OSError("offline")

sys.addaudithook(offline)
sys.path.insert(0,os.environ["CANDIDATE"])
from resource_limit import EVIDENCE
from persona_memory.retrieval.local_embedding import LocalEmbedding,MODEL,DIM

home=Path(os.environ["AUDIT_DIR"])
pid=str(os.getpid())
(home/("worker-"+pid)).write_text(json.dumps(EVIDENCE))

def fake(self,path,body=None,timeout=1):
    with (home/"requests").open("a") as stream:
        stream.write(pid+" "+path+"\n")
    if path=="/api/tags":
        return {"models":[dict(name=MODEL,digest="fixture")]}
    if (home/"pause").exists():
        (home/("waiting-"+pid)).touch()
        until=time.monotonic()+15
        while (home/"pause").exists() and time.monotonic()<until:
            time.sleep(.01)
    return {"embeddings":[[1.0]+[0.0]*(DIM-1) for _ in body["input"]]}

LocalEmbedding.request=fake
