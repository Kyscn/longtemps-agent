"""INSERT-only, permission-bound extraction inside the owning store transaction."""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json

from ..app.common import change, digest, require, stable_id
from ..app import extract_retry, runtime_authority
from ..store.ledger_index import auth_epoch, require_live
from ..store.source_governance import version
from . import inventory_grammar as grammar
from .disclosure import ReadFrame
from .lexicon import scope
from .store import _advance
from .writer import insert_named


def content_hash(text):
    return sha256(text.encode()).hexdigest()


def coverage_key(turn):
    return stable_id("coverage",turn)


def bind_job(row, c):
    writable=json.loads(row["job"]["messages"][1]["content"])["writable"]
    row.update(permission_version=c.get("governance",0),
               writable_hashes={w["ref"]:content_hash(w["text"]) for w in writable},
               manual=bool(c.get("manual") and row.get("manual_run")))


def pending_coverage(store,c,reg):
    changes=[]
    role=c["role_id"]
    with store._transaction() as db:
        for ref,source_hash in reg["writable_hashes"].items():
            ev=store._current(db,role,"evidence",ref,live_only=True) or {}
            turn=ev.get("turn_id")
            if not turn or not db.execute("SELECT 1 FROM v2_raw_spans WHERE role=? AND turn_id=? AND content_hash=?",
                                          (role,turn,source_hash)).fetchone():
                continue
            key=coverage_key(turn)
            prior=store._current(db,role,"batches",key)
            if prior and prior.get("state") not in ("UNPROCESSED","PENDING"):
                continue
            changes.append(change("batches",key,dict(kind="annotation_coverage",turn_id=turn,
                source_refs=[ref],source_hash=source_hash,extract_fingerprint=reg["extract_fingerprint"],
                state="PENDING",event_ids=[],covered_intervals=[],unresolved_intervals=[[0,len(ev["text"])]],
                permission_version=reg["permission_version"])))
    return changes


def check_job(db,store,c,key):
    role=c["role_id"]
    require_live(db,role)
    reg=store._current(db,role,"batches",key,live_only=True) or {}
    require(c["origin"]=="worker" and reg.get("purpose")=="extract"
            and reg.get("status") in ("prepared","complete")
            and reg["worker_user"]==c["user_id"] and reg["worker_session"]==c["session_id"]
            and reg.get("authority")==runtime_authority.generation()
            and reg.get("manual",False)==bool(c.get("manual"))
            and (not c.get("manual") or reg.get("manual_run"))
            and reg.get("extract_fingerprint")==extract_retry.fingerprint()
            and reg.get("permission_version")==version(db,role)==c.get("governance",0),
            "整理任务授权已失效","denied")
    return reg


def insert_event(db,role,raw,f,stamp,permission):
    text=raw["full_text"]
    turn=raw["turn_id"]
    quote=text[f.start:f.end]
    value=f.place or f.patient
    identity=[role,turn,raw["content_hash"],asdict(f),[]]
    eid=turn+".ann."+str(int(digest(identity),16))
    existing=list(db.execute("""SELECT event_id, predicate, entity_key, modality, polarity FROM v2_bitemporal_events
        WHERE role=? AND turn_id=? AND char_start=? AND char_end=?""",(role,turn,f.start,f.end)))
    if existing:
        if any(tuple(r[1:])!=(f.action,value,"occurred","affirm") for r in existing):
            return None,False
        return existing[0][0],False
    row=dict(role=role,event_id=eid,turn_id=turn,char_start=f.start,char_end=f.end,quote=quote,
             modality="occurred",subject="self",predicate=f.action,entity_key=value,value_text=value,
             valid_from=raw["created_at"],valid_to=2**63-1,recorded_from=stamp,source_domain="personal",
             speaker="user",created_version=permission,op_id=raw["op_id"],contract_version=2,
             claim_kind="user_assertion",polarity="affirm",epistemic="asserted",stance="literal",
             predicate_class="unclassified",slot_owner="self",scope_key=scope(text,raw["session_id"]),
             value_key=value,update_intent="assert",time_precision="unknown")
    insert_named(db,"v2_bitemporal_events",row)
    db.executemany("INSERT INTO v2_cue_links VALUES(?,?,?,?,?)",
                   [(role,eid,k,v,"detail") for k,v in (("entity",value),("activity",f.action)) if v in quote])
    return eid,True


def append_annotations_tx(db,store,c,request):
    """The caller owns send_gate, BEGIN IMMEDIATE, version writes and the receipt."""
    role=c["role_id"]
    reg=check_job(db,store,c,request["job_id"])
    explicit=request.get("supplement",False)
    items=request.get("annotations",[])
    require(isinstance(items,list) and len(items)<=128 and (items or not explicit),"无效注解")
    grouped=defaultdict(list)
    for item in items:
        require(isinstance(item,dict) and item.get("source_ref") in reg["writable_hashes"],"来源不在任务内","denied")
        grouped[item["source_ref"]].append(item)
    now=int(datetime.fromisoformat(c["at"]).timestamp())
    before=auth_epoch(db,role)
    changes=[]
    inserted=0
    frames={}
    for ref in grouped if explicit else reg["source_refs"]:
        ev=store._current(db,role,"evidence",ref,live_only=True) or {}
        turn=ev.get("turn_id")
        raw=db.execute("SELECT * FROM v2_raw_spans WHERE role=? AND turn_id=?",(role,turn)).fetchone()
        if not raw and not explicit and not grouped.get(ref):
            # Legacy imports have no v2 source. Never synthesize a raw span for them.
            continue
        require(raw and ev["speaker"]=="user" and ev["origin"]=="main" and ev["user_id"]==c["user_id"]
                and ev["session_id"]==raw["session_id"]==reg["session_id"] and raw["speaker"]=="user"
                and raw["source_domain"]=="personal" and raw["auth_status"]=="allowed"
                and raw["content_hash"]==content_hash(raw["full_text"])==content_hash(ev["text"])
                ==reg["writable_hashes"][ref],"来源不匹配","denied")
        sid=raw["session_id"]
        if sid not in frames:
            frames[sid]=ReadFrame(db,role,now,2**63-1,session_id=sid,audience_context="private")
        view=frames[sid]
        text=raw["full_text"]
        require(not view._raw_masked(turn,text) and not view.hidden.get(turn)
                and not any(d["target_turn_id"]==turn and d["action_type"] in ("DISABLE","TOMBSTONE_DELETE","CORRECTION")
                            for d in view.governance),"来源已受限","denied")
        candidates=list(grammar.occurrences(text))
        conflict=False
        verified=set()
        for item in grouped.get(ref,()):
            action=item.get("action")
            proposed=list(candidates)
            if isinstance(action,str) and action and action in text:
                for frame in grammar.occurrences(text,action):
                    if frame.action==action and frame not in proposed:
                        proposed.append(frame)
            try:
                checked=grammar.validate(text,item,proposed)
                verified.add(checked)
                if checked not in candidates:
                    candidates.append(checked)
            except (KeyError,ValueError):
                if explicit:
                    raise ValueError("invalid annotation") from None
                conflict=True
        covered=[]
        ids=[]
        pending=request.get("state")
        rejected=ref in request.get("rejected",())
        if not pending and not rejected:
            for f in candidates:
                if explicit and f not in verified:
                    continue
                eid,new=insert_event(db,role,raw,f,now,reg["permission_version"])
                if not eid:
                    require(not explicit,"矛盾注解","conflict")
                    conflict=True
                    continue
                inserted+=new
                ids.append(eid)
                covered.append([f.start,f.end])
        partial=grammar.damaged(text) or conflict or len(covered)!=len(candidates)
        rejected=rejected and not (grammar.unsafe(text) and not candidates)
        state=pending or ("REJECTED" if rejected else "PARTIAL" if partial else
                          "COMPLETE" if ids else "NO_EVENT")
        if explicit:
            prior=store._current(db,role,"batches",coverage_key(turn)) or {}
            if prior.get("state") in ("REJECTED","QUARANTINED") or prior.get("conflict"):
                raise ValueError("requires full revalidation")
            if prior.get("state")=="COMPLETE" and not set(ids)-set(prior["event_ids"]):
                continue
        row=dict(kind="annotation_coverage",turn_id=turn,source_refs=[ref],source_hash=raw["content_hash"],
                 extract_fingerprint=reg["extract_fingerprint"],permission_version=reg["permission_version"],
                 state=state,event_ids=ids,covered_intervals=covered,conflict=conflict,
                 unresolved_intervals=[] if state in ("COMPLETE","NO_EVENT") else [[0,len(text)]])
        changes.append(change("batches",coverage_key(turn),row))
    if inserted:
        _advance(db,role,inserted,now)
        store.ledger_index.renew_annotations(db,role,before)
    if explicit and changes and reg["status"]=="prepared":
        job=reg["job"]
        require(job["expected_epoch"]==store._epoch(db,role),"任务过期","conflict")
        changes.append(change("batches",request["job_id"],{**reg,"job":{**job,"expected_epoch":job["expected_epoch"]+1}}))
    return changes


def supplement(store,c,p):
    require(isinstance(p.get("op_id"),str) and p["op_id"] and set(p)=={"op_id","job_id","annotations"},"无效补录请求")
    with store.ledger_index.send_gate.hold():
        with store._transaction() as db:
            check_job(db,store,c,p["job_id"])
            epoch=store._epoch(db,c["role_id"])
        old=store.rpc_receipt(c,p["op_id"],c["request_hash"])
        if old:
            return old["rpc_result"]
        receipt=store.commit(c,dict(op_id=p["op_id"],expected_epoch=epoch,changes=[],request_hash=c["request_hash"],
            annotation_request=dict(job_id=p["job_id"],annotations=p["annotations"],supplement=True),
            rpc_result=dict(state="accepted")))
        return receipt["rpc_result"]
