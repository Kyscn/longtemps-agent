"""Service adapters for the governed ledger. Durable mutations share the RPC receipt transaction."""
import json
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime

from . import ClaimInput, Cue, Evidence, LedgerStore, RawSpanInput, StageManager
from .audience_privacy import permissions, audience_privacy
from .disclosure import PER_HUB_CAP, READ_CAP
from .lexicon import capture_allowed


def graph_payload(ledger, role, valid, recorded, cap, seeds=None, *, session_id=None, audience_context=None,local_judgment="ok",paragraph_boundary=False):
    cap = max(1, min(READ_CAP, int(cap)))
    graph = ledger.project_star_graph(role, valid, recorded, seed_entities=seeds,
                                      read_cap=cap, v2_only=True, session_id=session_id, audience_context=audience_context,
                                      local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
    return dict(nodes=[asdict(n) for n in graph.nodes], links=[asdict(e) for e in graph.links],
                graph_hash=graph.watermark, read_cap=cap, per_hub_cap=PER_HUB_CAP, contract_version=2)


class _TransactionStore:
    borrowed_transaction=True
    """Lend public ledger methods the transaction that also writes the operation receipt."""
    def __init__(self, db, index):
        self.db = db
        self.ledger_index = index

    def _transaction(self, write=False):
        return nullcontext(self.db)


def claim_input(record):
    fields = dict(record)
    fields["cues"] = tuple(Cue(**cue) for cue in fields.get("cues", ()))
    fields["evidence"] = tuple(Evidence(**edge) for edge in fields.get("evidence", ()))
    return ClaimInput(**fields)


def recall_gate(db, c, text, *, plan=None, anchor=None):
    from .recall_request import plan_recall
    from .span_recall import needs_recall
    from .barrier import ReadFrame
    plan = plan or plan_recall(text)
    request = plan.to_request()
    intent = plan.intent
    if intent.trigger != "VERIFY":
        return intent.trigger
    now = anchor if anchor is not None else int(datetime.fromisoformat(c["at"]).timestamp())
    frame = ReadFrame.for_utterance(db, c["role_id"], now, now, text, for_query=True,
        session_id=c["session_id"], audience_context=c["audience_context"],
        local_judgment=c["local_judgment"], paragraph_boundary=c["paragraph_boundary"])
    return "RECALL" if frame and needs_recall(request, frame, intent) else "QUIET"


def dispatch(store, method, c, p, *, audience_context=None,local_judgment="ok",paragraph_boundary=False,_authorized=None):
    ledger = LedgerStore.from_store(store)
    ledger._authorized=_authorized
    ledger.reader_user=c.get('user_id')
    role, session = c["role_id"], c["session_id"]
    now = int(datetime.fromisoformat(c["at"]).timestamp())
    valid, recorded = p.get("valid_at", now), p.get("recorded_at", now)
    # Only context grants access. Optional call-site restrictions cannot authorize a request.
    from .audience_privacy import normalize_audience, normalize_local_judgment, check_boundary
    check_boundary(paragraph_boundary)
    auth=permissions(c,p)
    if audience_context is not None:
        auth["audience_context"]=normalize_audience(auth["audience_context"],audience_context)
    auth["local_judgment"]=normalize_local_judgment(auth["local_judgment"],local_judgment)
    if method=="ledger.append_annotation":
        from .annotations import supplement
        return supplement(store,c,p)
    if method=="ledger.privacy":
        with ledger._transaction() as db:
            view=audience_privacy(db,role,2**63-1,session)
            locked=(auth["audience_context"]!="private" or auth["local_judgment"]!="ok"
                    or not capture_allowed(p["text"]) or view.restricts_current(
                        session,p["text"],paragraph_boundary=auth["paragraph_boundary"]))
            from ..store.source_governance import version
            epoch=version(db,role)
            gate, summary = "QUIET", dict(plan_digest=None, history_dependency="NONE")
            if not locked and p["text"]:
                if bind := c.get("_plan_for_turn"):
                    binding = bind(db, {**c,**auth}, p["text"], p.get("user_event_ref"))
                    gate, summary = binding.intent, binding.summary()
                else:
                    from .recall_request import plan_recall
                    plan = plan_recall(p["text"])
                    gate = recall_gate(db, {**c,**auth}, p["text"], plan=plan)
                    summary = dict(plan_version=plan.version, plan_digest=plan.digest,
                                   history_dependency=plan.history_dependency)
            return dict(locked=locked,**summary,recall_gate=dict(version=1, intent=gate),restricted_history=session in view.restricted_sessions or bool(epoch),
                        **({"governance":epoch} if getattr(store,"managed",False) else {}),
                        **({"no_capture":True} if not capture_allowed(p["text"]) else {}))
    if method == "ledger.sync_index":
        if auth["audience_context"]!="private" or auth["local_judgment"]!="ok":
            from .index_status import blocked
            return blocked({})
        return ledger.sync_index(role, embedder=getattr(store, "embedder", None),
                                 model_space=getattr(store, "model_space", None),
                                 batch_size=max(1, min(64, int(p.get("batch_size", 32)))))
    if method == "ledger.star_graph":
        return graph_payload(ledger, role, valid, recorded, p.get("read_cap", READ_CAP), p.get("seed_entities"),
                             session_id=session, **auth)
    if method == "ledger.prepare_cue":
        binding = c.get("_delivery")
        if binding:
            valid = recorded = binding.anchor
            if binding.intent == "QUIET":
                return dict(mode="RECALL_SILENT",text="",proof_ids=[],**binding.summary())
        stage = StageManager(ledger)
        if p.get("recall_mode") == "hybrid":
            cue = stage.prepare_recall(role, p["text"], valid, recorded, session_id=session,
                    field_status=True, recall_plan=binding.plan if binding else None,
                    topic=p.get("topic"), slot_key=p.get("slot_key"), allow_zoom=p.get("allow_zoom") is True,
                    online_query_only=p.get("online_query_only") is True, model_space=getattr(store,"model_space",None),
                    max_groups=p.get("max_groups", 4), byte_budget=p.get("byte_budget", 600),
                    embedder=getattr(store,"embedder",None),**auth,
                    allow_external=p.get("allow_external",True) is True,max_elastic_budget=p.get("max_elastic_budget",p.get("elastic_budget")),
                    strict_condition_filter=p.get("strict_condition_filter") is True,
                    force_recall=p.get("force_recall") is True, lang=p.get("lang", "zh"), read_only=True)
            return {**asdict(cue), **(binding.summary() if binding else {})}
        cue = stage.prepare(role, p["text"], valid, recorded, session_id=session,
                topic=p.get("topic"), slot_key=p.get("slot_key"), allow_zoom=p.get("allow_zoom") is True, read_only=True,
                **auth)
        return asdict(cue)

    op = p["op_id"]
    if not isinstance(op, str) or not op:
        raise ValueError("missing operation")
    if method in ("ledger.ingest_turn","ledger.record_external_tool") and p.get("auth_status","allowed") != "allowed":
        raise ValueError("source lacks authorization")
    if method in ("ledger.ingest_turn","ledger.record_external_tool") and not capture_allowed(p["text"]):
        return dict(recorded=False, diverted=True)

    from persona_memory.store.index_coordination import retry_busy
    result=retry_busy(_write)(ledger,store,method,c,p,_authorized,role,session,op,auth,now)
    if result.pop("in_progress",False):
        from ..store.source_erasure import finish_entity
        finish_entity(store,role,op)
        with store._transaction(True) as db:
            db.execute("UPDATE operations SET receipt=? WHERE role=? AND op_id=?",
                       (json.dumps({k:v for k,v in result.items() if k!="entity_key"}),role,op))
    return result


def _write(ledger,store,method,c,p,_authorized,role,session,op,auth,now):
    with ledger._transaction(True) as db:
        if _authorized and not _authorized():
            raise PermissionError("permission changed")
        old = db.execute("SELECT request_hash,receipt FROM operations WHERE role=? AND op_id=?", (role, op)).fetchone()
        if old:
            if old[0] != c["request_hash"]:
                from persona_memory.app.common import Problem
                raise Problem("conflict","operation conflict")
            result = json.loads(old[1])
            if method == "ledger.forget_entity":
                result["entity_key"] = p["entity_key"]
            return result
        writer = LedgerStore.from_store(_TransactionStore(db,store.ledger_index))
        at = p.get("created_at", now)
        if method == "ledger.forget_entity":
            result = writer.forget_entity(role, p["entity_key"], aliases=p.get("aliases", ()), mode=p.get("mode", "tombstone"),
                                          created_at=at, op_id=op, reason_text=p.get("reason_text"))
        else:
            external = method == "ledger.record_external_tool"
            domain = p.get("source_domain", "external_web" if external else "personal")
            speaker = p.get("speaker", "external" if external else "user")
            turn = p.get("turn_id", c["turn_id"])
            span = RawSpanInput(turn, session, p["text"], at, op, speaker, domain)
            if external:
                if p.get("claims"):
                    raise ValueError("external annotations forbidden")
                writer.ingest_external_span(role, span, **{**auth,"paragraph_boundary":False})
            else:
                if domain != "personal" or speaker not in ("user", "assistant"):
                    raise ValueError("invalid personal source")
                if speaker == "assistant" and "parent_turn_id" in p:
                    parent = p["parent_turn_id"]
                    if (parent != c["turn_id"] or turn != parent + "/assistant" or
                            not db.execute("""SELECT 1 FROM v2_raw_spans WHERE role=? AND session_id=?
                                AND turn_id=? AND speaker='user' AND source_domain='personal'
                                AND auth_status='allowed'""", (role, session, parent)).fetchone() or
                            parent not in audience_privacy(db, role, 2**63-1).turns):
                        raise PermissionError("restricted parent missing")
                    writer._derived = True
                writer.ingest_span(role, span, tuple(claim_input(row) for row in p.get("claims", ())),
                                   **{**auth,"paragraph_boundary":auth["paragraph_boundary"] and speaker=="user"})
            exists = db.execute("SELECT 1 FROM v2_raw_spans WHERE role=? AND turn_id=? AND op_id=?",
                                (role, turn, op)).fetchone()
            result = dict(recorded=bool(exists), turn_id=turn, source_domain=domain)
        if method=="ledger.forget_entity" and result["mode"]=="tombstone":
            result["in_progress"]=True
        receipt = {k: v for k, v in result.items() if k != "entity_key"}
        db.execute("INSERT INTO operations VALUES (?,?,?,?,?)",
                   (role, op, c["request_hash"], c["request_hash"], json.dumps(receipt)))
        return result
