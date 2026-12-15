"""Legacy API. Use the release SQLite index for lexical hits."""
from datetime import datetime, timezone
from persona_memory.store.api import Store
from persona_memory.store.index import CandidatePool, candidate_rows, write_index
from contextlib import closing
from persona_memory.policy.api import score
from persona_memory.retrieval.api import build_query, select
from embedders import make


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def convert(r):
    at = stamp(r["at"])
    return dict(memory_id=r["id"], role_id="r", revision=1, status="current", storage="active",
                kind="event", kind_status="resolved", importance=.8, pinned=False,
                body=r["text"], source=dict(session_id=r["session"], speaker=r.get("speaker","user")),
                event_date=at[:10], first_user_evidence_at=at, topics=[], attributes=[],
                entities=[x["value"] for x in r.get("claims",[])], evidence_refs=[r["id"]])


def run(c, path, mode, times):
    now = stamp(c["now"])
    spec = build_query(c["query"], {"at":now}, [])
    memories = [convert(r) for r in c["rows"]]
    policy = {"variant":"pure_decay"}
    with closing(Store(path)) as store, store._transaction(True) as db:
        for m in memories:
            write_index(db,"r",m["memory_id"],m,None,{})
        pool = CandidatePool(db,"active","r",now)
        candidates = candidate_rows(db,"active","r",spec,now,12,policy,pool=pool)
        vector_pool = [dict(memory=m,score=score(m,policy,now)) for m in memories if pool.permits(m)]
    encoder = make(mode)
    opts = dict(role_id="r", session_id=c["session"], turn_id="ask", at=now, phase="tool", mode="main",
                vector_enabled=bool(encoder), vector_provider=encoder)
    if encoder:
        opts["vector_pool"] = vector_pool

    def select_once(budget):
        try:
            out = select(spec, candidates, [], [], budget, opts)
        except TimeoutError:
            if mode != "failing":
                raise
            return dict(text="", proof_ids=[], ranking=[], status="uncaught_timeout", public_items=[], bytes=0)
        trace = out["trace"]
        rank = [[r["memory_id"]] for r in trace["candidates"] if r["grade"] > 0]
        return dict(text="\n".join(item["text"] for item in out["public_items"]),
                    proof_ids=[r["memory_id"] for r in out["seen_updates"]],
                    ranking=rank, candidates=[[x["memory_id"], x["grade"], x.get("vector_similarity")]
                                             for x in trace["candidates"]],
                    public_items=out["public_items"], bytes=out["token_count"],
                    status="selected" if out["public_items"] else "empty")
    core = select_once(dict(max_tokens=600, max_items=4))
    native = select_once({})
    core["lexical"] = {row["memory"]["memory_id"]: row["matched_fields"] for row in candidates if row["matched_fields"]}
    core["native"] = {k:native[k] for k in ("text","bytes","proof_ids","status")}
    core["embedding_batches"] = len(encoder.calls)//2 if encoder else 0
    return core
