"""One mapping from model and coverage state to the legacy wire status."""
from dataclasses import asdict, dataclass, replace


@dataclass(frozen=True)
class VectorCoverage:
    eligible: int
    available: int
    pending: int

    def __post_init__(self):
        if not 0 <= self.available <= self.eligible or self.pending != self.eligible-self.available:
            raise ValueError("invalid vector coverage")


EMPTY = VectorCoverage(0, 0, 0)


def coverage(conn, role, space, expected_epoch=None):
    from persona_memory.store.ledger_index import LedgerIndex
    if expected_epoch is None:
        mark=conn.execute("SELECT value FROM idx_meta WHERE key=?",("role_epoch:"+role,)).fetchone()
        expected_epoch=mark[0] if mark else ""
    trusted=LedgerIndex.trusted(conn,role,expected_epoch)
    if trusted!=expected_epoch:
        expected_epoch=None
    n, k = conn.execute("""SELECT count(*),count(v.span_id) FROM indexed_spans s
        LEFT JOIN span_vectors v ON s.role=v.role AND s.span_id=v.span_id AND s.auth_epoch=v.auth_epoch
        AND s.text_hash=v.text_hash AND v.model_space=? AND length(v.norm_vec_blob)=8*v.dims AND v.dims>0
        AND typeof(v.norm_vec_blob)='blob' AND typeof(v.dims)='integer' AND s.auth_epoch=?
        WHERE s.role=? AND s.restricted_audience=0""", (space,expected_epoch,role)).fetchone()
    return VectorCoverage(n,k,n-k)


def status(trace, counts, provider, *, online=False, invalid=False, evidence=None):
    blocked = provider=="POLICY_DISABLED"
    freshness = ("INVALID" if blocked or invalid else "FRESH" if not counts.pending else
                 "PARTIAL" if counts.available else "COLD")
    degraded = provider!="HEALTHY" or invalid or online and freshness=="COLD"
    trace.update(provider_status=provider,index_freshness=freshness,vector_coverage=asdict(counts),
                 evidence_status=evidence,retrieval_status="POLICY_BLOCKED" if blocked else
                 "DEGRADED_LEXICAL" if degraded else "OK")


def blocked(trace, cue=None):
    trace.clear()
    trace.update(query_embed_calls=0,passage_embed_calls=0,index_rebuilt=False,ranking=[])
    status(trace,EMPTY,"POLICY_DISABLED",evidence=cue.evidence_status if cue else None)
    return finish(cue,trace) if cue else trace


def finish(cue, trace):
    trace["evidence_status"]=cue.evidence_status
    return replace(cue,provider_status=trace["provider_status"],index_freshness=trace["index_freshness"],
                   vector_coverage=VectorCoverage(**trace["vector_coverage"]),retrieval_status=trace["retrieval_status"])
