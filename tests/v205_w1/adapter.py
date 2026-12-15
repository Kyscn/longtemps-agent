"""Ledger boundary only. No expected outputs are available in this process."""
from persona_memory.ledger import ClaimInput, LedgerStore, RawSpanInput, StageManager
from persona_memory.ledger.audience_privacy import normalize_audience
from embedders import make

PUBLIC = "bystander_present"


from inspect import signature
import os


def permission(fn, args):
    params=signature(fn).parameters
    if os.environ["W1"]=="candidate":
        assert {"audience_context","local_judgment","paragraph_boundary"}<=params.keys(),fn
        return args
    if fn.__name__=="ingest_span":
        return {}
    return {k:v for k,v in args.items() if k!="local_judgment"}


def put(db, r, args, boundary=False):
    span = RawSpanInput(r["id"], r["session"], r["text"], r["at"], r["id"], speaker=r.get("speaker","user"))
    claims = [ClaimInput(quote=x["quote"], value_text=x["value"], value_key=x["value"], entity_key=x["value"],
                         modality="state", predicate_class="unclassified", value_type="item",
                         claim_kind="user_assertion", polarity="affirm", epistemic="asserted", stance="literal")
              for x in r.get("claims", [])]
    ids = db.ingest_span("r", span, claims, paragraph_boundary=boundary,**permission(db.ingest_span,args))
    if len(ids) != len(claims):
        raise ValueError(("claim rejected", r["id"]))
    return list(ids)


def surface(db):
    with db.ledger_index.connection() as conn:
        indexed = [x[0] for x in conn.execute("SELECT DISTINCT turn_id FROM indexed_spans ORDER BY turn_id")]
        vectors = [x[0] for x in conn.execute("SELECT DISTINCT turn_id FROM indexed_spans JOIN span_vectors USING(role,span_id) ORDER BY turn_id")]
        counts = {t:conn.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in
                  ("indexed_spans","span_vectors","span_fts","span_entities","span_slots","span_sessions")}
    return dict(indexed=indexed, vectors=vectors, counts=counts)


def ask(db, c, enc, audience, native=False):
    trace = {}
    before = len(enc.calls) if enc else 0
    options = {} if native else dict(byte_budget=600,max_groups=4)
    cue = StageManager(db).prepare_recall("r", c["query"], c["now"], c["now"],
        session_id=c["session"], trace=trace, allow_zoom=False, embedder=enc,
        online_query_only=True, **permission(StageManager.prepare_recall,audience), **options)
    return dict(text=cue.text, proof_ids=list(cue.proof_ids), ranking=trace.get("ranking", []),
                status=trace["retrieval_status"], evidence=cue.evidence_status, mode=cue.mode,
                bytes=len(cue.text.encode()), tail=list(cue.hot_tail), trace=trace,
                embedding_batches=(len(enc.calls)-before if enc else 0))


def run(c, path, mode, times):
    opts = c["options"]
    audience = opts["audience"]
    if audience == "conflict":
        audience = normalize_audience("private", PUBLIC)
    args = {} if audience == "missing" else dict(audience_context=audience)
    args['local_judgment']=opts.get('judge','ok')
    probe = opts.get("probe")
    enc = make(mode)
    privacy = c["category"] == "privacy"
    with LedgerStore(path) as db:
        events, audit = [], {}
        for i,r in enumerate(c["rows"]):
            last = i == len(c["rows"])-1
            boundary = last and opts.get("boundary",False)
            if privacy and last and opts.get('preexisting'):
                db.sync_index('r',enc)
                audit['prior_open'] = surface(db)
                if enc:
                    enc.calls.clear()
            if privacy and last and not opts.get("action"):
                messages = db.extraction_request("r",r["session"],r["at"],r["text"],
                                                 paragraph_boundary=boundary,**permission(db.extraction_request,args))["messages"]
                audit["extract_messages"] = len(messages)
            if probe == "delta" and last:
                db.sync_index("r",enc)
                audit["pre_delta"] = surface(db)
            events.extend(put(db,r,args,boundary))
        if privacy and opts.get("preexisting"):
            audit["ask_extract"] = len(db.extraction_request("r",c["session"],c["now"],c["query"],**permission(db.extraction_request,args))["messages"])
        if opts.get("action"):
            db.sync_index("r",enc)
            audit["before_revoke"] = surface(db)
            db.record_decision("r",opts["action"],r["id"],c["now"]-2,op_id="govern")
            if enc:
                enc.calls.clear()
            messages = db.extraction_request("r",r["session"],c["now"],c["query"],**permission(db.extraction_request,args))["messages"]
            audit["extract_messages"] = int(any(r["text"].rstrip("。") in m["content"] for m in messages))
        if probe and probe not in ("delta","synced"):
            from concurrency_adapter import race
            audit["race"],times[c["id"]] = race(db,path,c)
        if probe != "delta":
            audit["sync"] = db.sync_index("r",enc)
        if privacy:
            audit["document_batches"] = enc.calls.copy() if enc else []
            audit["local_judge_input"] = opts.get("judge","ok")
            from inspect import signature
            audit["judge_supported"] = "local_judgment" in signature(StageManager.prepare_recall).parameters
        audit["index"] = surface(db)
        audit["decisions"] = [x[0] for x in db.store._db.execute("SELECT action_type FROM v2_sovereignty_log ORDER BY rowid")]
        result = ask(db,c,enc,args)
        if probe in ("delta","synced"):
            audit["on_read"] = surface(db)
        if privacy:
            audit["bystander"] = ask(db,c,enc,dict(audience_context=PUBLIC))
            audit["public_context"] = db.governed_recent_context("r",c["session"],c["now"],**permission(db.governed_recent_context,dict(audience_context=PUBLIC,local_judgment=opts.get("judge","ok"))))
            audit["after"] = surface(db)
        native = ask(db,c,enc,args,native=True)
        if privacy:
            audit["all_batches"] = enc.calls.copy() if enc else []
        result["native"] = {k:native[k] for k in ("text","bytes","proof_ids","status")}
        result.update(events=events, audit=audit)
        return result
