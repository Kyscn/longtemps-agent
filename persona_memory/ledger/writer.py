"""Transactional span ingestion shared by ordinary writes and atomic corrections."""
from dataclasses import asdict
from hashlib import sha256
import json
import math
import re
from .claims import ClaimInput
from .raw_context import bind_previous
from .governance import next_clock
from .audience_privacy import AudiencePrivacy, normalize_audience, normalize_local_judgment, check_boundary
from .registry import REGISTRY
from .lexicon import compile_claim, grounded, offsets


def request_hash(span,events,effects,enqueue, paragraph_boundary=False, *, audience_context=None, local_judgment="ok"):
    # EventAtomInput retains exactly the M1 dataclass fields and JSON wire format.
    source = asdict(span)
    if normalize_audience(audience_context)!="private":
        source["audience_context"]=normalize_audience(audience_context)
    if normalize_local_judgment(local_judgment)!="ok":
        source["local_judgment"]=normalize_local_judgment(local_judgment)
    if check_boundary(paragraph_boundary):
        source["paragraph_boundary"] = True
    data=[source,[asdict(e) for e in events],[asdict(m) for m in effects],enqueue]
    return sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def insert_named(db,table,row):
    names=tuple(row)
    db.execute(f"INSERT INTO {table}("+",".join(names)+") VALUES("+",".join("?" for _ in names)+")",tuple(row.values()))


def _dependencies(db,role,c):
    proposals=[]
    for edge in c.evidence:
        target=db.execute("""SELECT e.*,s.auth_status FROM v2_bitemporal_events e JOIN v2_raw_spans s USING(role,turn_id)
                             WHERE e.role=? AND e.event_id=?""",(role,edge.event_id)).fetchone()
        if target is None:return None
        if edge.kind=="proposal":
            if (target["claim_kind"]!="assistant_utterance" or target["source_domain"]!="personal"
                    or target["auth_status"]!="allowed" or target["contract_version"]!=2):return None
            proposals.append(target)
    if c.claim_kind=="accepted_proposal":
        if len(proposals)!=1:return None
        p=proposals[0]
        if (p["subject"]!=c.subject or p["value_key"]!=c.value_key or p["predicate_class"]!=c.predicate_class
                or not re.search(r"对|同意|确认|(?:我|就)选|选择|选中|可以|好的|没错|是的|搬了|\byes\b|confirm|agreed|choose",c.quote,re.I)):
            return None
        negative = re.compile(r"不同意|不确认|不选|不接受|不是|拒绝|\bno\b|\breject", re.I)
        clauses = re.split(r"[，,。；;]|但是|不过|但|\bbut\b", c.quote, flags=re.I)
        positive = " ".join(clause for clause in clauses if not negative.search(clause))
        if not positive.strip() or (negative.search(c.quote) and not grounded(p["value_key"],positive,p["value_text"])):
            return None
        if p["polarity"]!="affirm" or p["stance"]!="literal" or p["epistemic"]!="asserted":return None
        siblings=db.execute("""SELECT count(*) FROM v2_bitemporal_events WHERE role=? AND turn_id=?
                               AND claim_kind='assistant_utterance'""",(role,p["turn_id"])).fetchone()[0]
        if siblings>1 and not grounded(p["value_key"],positive,p["value_text"]):return None
        return p
    return False if not proposals else None


def write_span(owner,db,role,span,events,effects,enqueue,version,reject,advance,*,preserve_created_at=False, paragraph_boundary=False, audience_context=None, local_judgment="ok"):
    digest=request_hash(span,events,effects,enqueue,paragraph_boundary,
                        audience_context=audience_context,local_judgment=local_judgment)
    previous=db.execute("SELECT request_hash FROM v2_raw_spans WHERE role=? AND op_id=?",(role,span.op_id)).fetchone()
    if previous:
        if previous[0]!=digest:raise ValueError("ingest operation reused with different input")
        rows=db.execute("SELECT event_id FROM v2_bitemporal_events WHERE role=? AND turn_id=?",(role,span.turn_id))
        return tuple(sorted((r[0] for r in rows),key=lambda k:int(k.rsplit(".",1)[1])))
    multidim=any(isinstance(e,ClaimInput) for e in events)
    cut=next_clock(db,role,owner._time(span.created_at)) if multidim else span.created_at
    source = asdict(span)
    if type(paragraph_boundary) is not bool or paragraph_boundary and span.speaker != "user":
        raise ValueError("invalid paragraph boundary")
    at=cut if multidim and not preserve_created_at else span.created_at
    causes=AudiencePrivacy.causes(span.session_id,span.full_text,span.speaker,paragraph_boundary)
    if getattr(owner, "_derived", False): causes.add("derived")
    if normalize_audience(audience_context)!="private":causes.add("audience")
    if normalize_local_judgment(local_judgment)!="ok":causes.add("judgment")
    insert_named(db,"v2_raw_spans",{**source,"created_at":cut if multidim and not preserve_created_at else span.created_at,"role":role,
                 "request_hash":digest,"content_hash":sha256(span.full_text.encode()).hexdigest()})
    if paragraph_boundary:
        version=owner._append_privacy_marker(db,role,span,at,"paragraph:"+span.op_id,{"v":2,"op":"paragraph_boundary"})
    if causes:
        version=owner._append_privacy_marker(db,role,span,at,"privacy:"+sha256(span.op_id.encode()).hexdigest(),
            dict(v=2,op="turn_privacy",restricted=True,causes=sorted(causes)))
    bind_previous(db,role,span)
    accepted=[];seen_v2=False
    def source_order(item):
        i,e=item
        if not isinstance(e,ClaimInput):return (e.char_start,i)
        pos=offsets(span.full_text,e.quote,e.left_anchor,allow_question=True)
        return (pos[0] if pos else len(span.full_text),i)
    ordered=sorted(enumerate(events),key=source_order) if multidim else enumerate(events)
    for i,e in ordered:
        eid=f"{span.turn_id}.{i}"
        if isinstance(e,ClaimInput):
            stamp=next_clock(db,role,cut) if seen_v2 else cut
            seen_v2=True
            row=compile_claim(e,span,stamp,cut)
            dep=_dependencies(db,role,e)
            if row is None or dep is None:
                reject(db,role,span.turn_id,eid,version,"unanchored or ineligible dependency")
                continue
            if e.claim_kind=="accepted_proposal":
                row.update(slot_key=dep["slot_key"],predicate=dep["predicate"],slot_owner=dep["slot_owner"],
                           scope_key=dep["scope_key"],entity_key="@proposal",value_key="@proposal",value_text="",
                           alias_group_id=None,count_unit=None,update_intent="update")
            spec = REGISTRY[2].get(row["slot_key"])
            overlays = (e.claim_kind != "accepted_proposal" and spec is not None
                        and spec.cardinality_mode in ("mutex_single", "multi_set")
                        and row["modality"] in ("state", "preference"))
            if (overlays or any(edge.kind == "corrects" for edge in e.evidence)) and not grounded(e.value_key, e.quote, e.value_text):
                row["epistemic"] = "uncertain"
        else:
            owner._validate_atom(span,e)
            row=asdict(e)
        insert_named(db,"v2_bitemporal_events",{**row,"role":role,"event_id":eid,"turn_id":span.turn_id,
                     "source_domain":span.source_domain,"speaker":span.speaker,"created_version":version,"op_id":span.op_id})
        if isinstance(e,ClaimInput):
            db.executemany("INSERT INTO v2_claim_evidence VALUES(?,?,?,?)",
                           ((role,eid,edge.event_id,edge.kind) for edge in e.evidence))
            db.executemany("INSERT INTO v2_cue_links VALUES(?,?,?,?,?)",
                           ((role,eid,cue.axis,cue.key,cue.role) for cue in e.cues))
        if enqueue:db.execute("INSERT INTO v2_pending_commits VALUES(?,?,?,?,?)",(role,eid,span.turn_id,version,cut))
        accepted.append(eid)
    possible={f"{span.turn_id}.{i}" for i in range(len(events))}
    for m in effects:
        if (m.event_id not in possible or type(m.created_at) is not int or not math.isfinite(m.strength)
                or not math.isfinite(m.half_life_seconds) or m.half_life_seconds<=0):
            raise ValueError("invalid mood source or decay")
        if m.event_id in accepted:
            db.execute("INSERT INTO v2_mood_effects VALUES(?,?,?,?,?,?)",
                       (role,m.event_id,span.turn_id,m.strength,m.half_life_seconds,m.created_at))
    if accepted and not enqueue:advance(db,role,len(accepted),cut)
    return tuple(sorted(accepted,key=lambda k:int(k.rsplit(".",1)[1])))
