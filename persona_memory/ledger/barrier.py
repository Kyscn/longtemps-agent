"""The only read authority for personal atoms and exact source text.

Callers keep one SQLite read transaction open through every hop of a projection.
Selector columns below are a fixed whitelist. Values always remain parameters.
"""
from collections import defaultdict
from dataclasses import fields
from .models import EventAtomInput, ExternalRefProof, ProjectedEvent, SpanPointers
from .projection import event_order, project_intervals


def _governed(turn, event):
    return f"""NOT EXISTS (SELECT 1 FROM v2_sovereignty_log d
                WHERE d.role=:role AND d.target_turn_id={turn}
                AND (d.action_type='TOMBSTONE_DELETE' OR
                     (json_valid(d.scope_rule) AND CASE WHEN json_valid(d.scope_rule)
                         THEN json_extract(d.scope_rule,'$.op')='entity_turn' ELSE 0 END) OR
                     (d.action_type IN ('DISABLE','CORRECTION') AND d.created_at<=:asof
                      AND (d.target_event_id IS NULL OR d.target_event_id={event}))))"""


_AUTH = """
    FROM v2_bitemporal_events e
    JOIN v2_raw_spans r ON r.role=e.role AND r.turn_id=e.turn_id
    LEFT JOIN v2_pending_commits p ON p.role=e.role AND p.event_id=e.event_id
    WHERE e.contract_version=1 AND e.role=:role AND e.subject='self' AND r.auth_status='allowed'
      AND NOT EXISTS(SELECT 1 FROM v2_bitemporal_events mixed WHERE mixed.role=e.role
                     AND mixed.turn_id=e.turn_id AND mixed.contract_version!=1)
      AND e.speaker='user' AND r.speaker='user'
      AND e.source_domain='personal' AND r.source_domain='personal'
      AND r.created_at<=:asof AND e.recorded_from<=:asof AND """ + _governed("e.turn_id", "e.event_id")
_FIELDS = [f.name for f in fields(EventAtomInput)]
_COLUMNS = ", ".join("NULL AS external_ref_span_id" if f == "external_ref_span_id" else "e." + f for f in _FIELDS)
_SELECT = ("SELECT " + _COLUMNS + ", e.event_id,e.turn_id,r.session_id, "
           "CASE WHEN p.event_id IS NULL THEN 'L2 committed' ELSE 'L0 hot_uncommitted' END AS layer")
_SELECTORS = {"entity_key", "turn_id", "session_id", "alias_group_id", "event_id", "predicate"}


def _v1_atoms(db, role, as_of_recorded, include_uncommitted=True, *, selector=None, values=(),
                          predicate=None, modality=None):
    where = _AUTH
    params = {"role": role, "asof": as_of_recorded}
    if not include_uncommitted:
        where += " AND p.event_id IS NULL"
    if predicate is not None:
        where += " AND e.predicate=:predicate"
        params["predicate"] = predicate
    if modality is not None:
        where += " AND e.modality=:modality"
        params["modality"] = modality
    if selector is None:
        return tuple(ProjectedEvent(**dict(row)) for row in db.execute(_SELECT + where, params))
    if selector not in _SELECTORS:
        raise ValueError("unknown ledger selector")
    result = []
    keys = sorted(set(values))
    for offset in range(0, len(keys), 400):
        batch = {f"k{i}": v for i, v in enumerate(keys[offset:offset+400])}
        marks = ",".join(":" + k for k in batch)
        if selector == "session_id":
            mask = f"e.turn_id IN (SELECT turn_id FROM v2_raw_spans WHERE role=:role AND session_id IN ({marks}))"
        else:
            mask = f"e.{selector} IN ({marks})"
        rows = db.execute(_SELECT + where + " AND " + mask, {**params, **batch})
        result.extend(ProjectedEvent(**dict(row)) for row in rows)
    return tuple(result)


def visible_selection(db, role, valid_at, recorded_at, atoms):
    """A partial pointer lookup must see competing states recorded on other turns."""
    states = {e.event_id for e in atoms if e.modality == "state"}
    visible = [e for e in atoms if e.modality != "state" and e.valid_from <= valid_at < e.valid_to]
    if states:
        peers = _v1_atoms(db, role, recorded_at, selector="entity_key", modality="state",
                                      values={e.entity_key for e in atoms if e.event_id in states})
        visible.extend(e for e in project_intervals(peers, valid_at) if e.event_id in states)
    return tuple(sorted(visible, key=event_order))


def authorized_count_units(db, role, predicate, valid_at, recorded_at):
    rows = db.execute("SELECT DISTINCT e.count_unit,e.alias_group_id " + _AUTH + """
           AND e.modality='occurred' AND e.predicate=:predicate AND e.count_unit IS NOT NULL
           AND e.valid_from<=:valid AND :valid<e.valid_to ORDER BY e.count_unit,e.alias_group_id""",
                      dict(role=role, asof=recorded_at, predicate=predicate, valid=valid_at))
    return tuple(map(tuple, rows))


def _full_context(db, role, turn_id, visible, recorded_at):
    if not visible:
        return None
    # Expired valid-time annotations do not conceal a turn. Denied and future-recorded annotations do.
    count = db.execute("SELECT count(*) FROM v2_bitemporal_events WHERE role=? AND turn_id=?",
                       (role, turn_id)).fetchone()[0]
    authorized = _v1_atoms(db,role,recorded_at,selector="turn_id",values=(turn_id,))
    if count != len(authorized):
        return None
    row = db.execute("""SELECT full_text FROM v2_raw_spans WHERE role=? AND turn_id=?
                        AND auth_status='allowed' AND source_domain='personal' AND speaker='user'""",
                     (role, turn_id)).fetchone()
    return row[0] if row else None


def _v1_pointers(db, role, turn_id, valid_at, recorded_at):
    atoms = _v1_atoms(db, role, recorded_at, selector="turn_id", values=(turn_id,))
    visible = visible_selection(db, role, valid_at, recorded_at, atoms)
    return SpanPointers(turn_id, visible, _full_context(db, role, turn_id, visible, recorded_at))


def _v1_material(db, role, valid_at, recorded_at):
    facts = project_intervals(_v1_atoms(db, role, recorded_at), valid_at)
    by_turn = defaultdict(list)
    for e in facts:
        by_turn[e.turn_id].append(e)
    directory = tuple(SpanPointers(t, tuple(by_turn[t]), _full_context(db, role, t, by_turn[t], recorded_at))
                      for t in sorted(by_turn))
    return facts, directory


def _v1_external_ref(db, role, event_id, valid_at, recorded_at):
    linked = _v1_atoms(db, role, recorded_at, selector="event_id", values=(event_id,))
    visible = visible_selection(db, role, valid_at, recorded_at, linked)
    if not visible:
        return None
    # Personal model material never exposes an unchecked external pointer.
    row = db.execute("""SELECT r.turn_id,r.full_text,r.source_domain FROM v2_bitemporal_events e
        JOIN v2_raw_spans r ON r.role=e.role AND r.turn_id=e.external_ref_span_id
        WHERE e.role=:role AND e.event_id=:eid AND r.auth_status='allowed'
          AND r.source_domain='external_web' AND r.created_at<=:asof AND """ + _governed("r.turn_id", "NULL") + """
          AND NOT EXISTS (SELECT 1 FROM v2_bitemporal_events x WHERE x.role=r.role AND x.turn_id=r.turn_id
               AND (x.recorded_from>:asof OR NOT(x.valid_from<=:valid AND :valid<x.valid_to) OR NOT ("""
                     + _governed("x.turn_id", "x.event_id") + ")))",
                     dict(role=role, eid=event_id, asof=recorded_at, valid=valid_at)).fetchone()
    if row:
        return ExternalRefProof(event_id, *row)

from .audience_privacy import normalize_audience
from .disclosure import ReadFrame
from .governance import active_silent_scopes, silent_matches


def load_authorized_atoms(db, role, as_of_recorded, include_uncommitted=True, *, valid_at=None,
                          audit_mode=False, selector=None, values=(), predicate=None, modality=None, audience_context=None,local_judgment="ok",paragraph_boundary=False, **options):
    options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
    """Public, point-in-time export. Hidden occupancy never crosses this boundary."""
    if selector is not None and selector not in _SELECTORS|{"predicate_class","slot_key","slot_owner","scope_key","value_key"}:
        raise ValueError("unknown ledger selector")
    legacy = _v1_atoms(db,role,as_of_recorded,include_uncommitted,selector=selector,values=values,
                       predicate=predicate,modality=modality) if legacy_allowed(options) and (selector is None or selector in _SELECTORS) else ()
    if not needs_frame(db,role,options):return legacy
    frame=ReadFrame(db,role,as_of_recorded if valid_at is None else valid_at,as_of_recorded,
                    audit_mode=audit_mode,include_uncommitted=include_uncommitted,**options)
    return safe_legacy(frame,legacy)+tuple(e for e in frame.current()
        if (not selector or getattr(e,selector,None) in values) and (not predicate or e.predicate==predicate)
        and (not modality or e.modality==modality))


def has_multidim(db,role):
    return db.execute("SELECT 1 FROM v2_bitemporal_events WHERE role=? AND contract_version>=2 LIMIT 1",(role,)).fetchone() is not None


def needs_frame(db, role, options):
    from .audience_privacy import check_boundary, normalize_local_judgment
    check_boundary(options.get("paragraph_boundary",False))
    return (normalize_local_judgment(options.get("local_judgment","ok"))!="ok" or normalize_audience(options.get("audience_context")) != "private"
            or db.execute("""SELECT EXISTS(SELECT 1 FROM v2_raw_spans WHERE role=?)
                                 OR EXISTS(SELECT 1 FROM v2_sovereignty_log WHERE role=?)
                                 OR EXISTS(SELECT 1 FROM v2_bitemporal_events WHERE role=? AND contract_version>=2)""",
                          (role, role, role)).fetchone()[0])


def legacy_allowed(options):
    return options.get("purpose","personal_facts")=="personal_facts" and options.get("subject","self") in (None,"self")


def safe_legacy(frame,events):
    # A v1 annotation has no comparable certified structural values on a mixed turn.
    from .stage_manager import check_compliance
    visible = []
    for e in events:
        text = " ".join(filter(None, (e.quote, e.value_text, e.entity_key, e.predicate, e.count_unit, e.alias_group_id)))
        stub = dict(turn_id=e.turn_id, event_id=e.event_id, predicate=e.predicate, quote=e.quote,
                    entity_key=e.entity_key, slot_key=e.predicate, predicate_class=e.predicate)
        if (e.turn_id not in frame.turns and not frame._raw_masked(e.turn_id, text, event=stub, legacy_cut=True)
                and check_compliance(text,frame.raw_rules())):
            visible.append(e)
    return tuple(visible)


def legacy_pointer(frame, pointer):
    from .stage_manager import check_compliance
    visible = safe_legacy(frame, pointer.events)
    text = pointer.full_text
    if text:
        siblings = _v1_atoms(frame.db, frame.role, frame.r, selector="turn_id", values=(pointer.turn_id,))
        if len(safe_legacy(frame, siblings)) != len(siblings):
            text = None
    if (not visible or len(visible) != len(pointer.events) or text and
            (frame._raw_masked(pointer.turn_id, text, legacy_cut=True) or not check_compliance(text, frame.raw_rules()))):
        text = None
    return SpanPointers(pointer.turn_id, visible, text)


from .registry import REGISTRY
REGISTRY_SLOTS = REGISTRY[2]

def read_span_pointers(db,role,turn_id,valid_at,recorded_at,*,audit_mode=False,**options):
    frame=ReadFrame(db,role,valid_at,recorded_at,audit_mode=audit_mode,**options)
    if turn_id in frame.turns or frame.audience_restricts(turn_id):
        return frame.pointers(turn_id,[e for e in frame.current() if e.turn_id==turn_id])
    if not legacy_allowed(options):return SpanPointers(turn_id,(),None)
    return legacy_pointer(frame, _v1_pointers(db,role,turn_id,valid_at,recorded_at))


def read_material(db,role,valid_at,recorded_at,*,audit_mode=False,**options):
    frame=ReadFrame(db,role,valid_at,recorded_at,audit_mode=audit_mode,**options)
    return material_in_frame(db,frame,role,valid_at,recorded_at,options)


def material_in_frame(db,frame,role,valid_at,recorded_at,options):
    if frame is None and needs_frame(db,role,options):
        frame=ReadFrame(db,role,valid_at,recorded_at,**options)
    legacy,dirs=_v1_material(db,role,valid_at,recorded_at) if legacy_allowed(options) else ((),())
    if frame is None:return legacy,dirs
    current=frame.current()
    grouped=defaultdict(list)
    for e in current:grouped[e.turn_id].append(e)
    return safe_legacy(frame,legacy)+current,tuple(p for d in dirs if (p := legacy_pointer(frame, d)).events)+tuple(
        frame.pointers(t,grouped[t]) for t in sorted(grouped))


def external_ref_in_frame(db,frame,role,event_id,valid_at,recorded_at,options):
    if frame is None and needs_frame(db,role,options):
        frame=ReadFrame(db,role,valid_at,recorded_at,**options)
    if frame and event_id in frame.rows:return frame.external_ref(event_id)
    if not legacy_allowed(options):return None
    if frame and not safe_legacy(frame, _v1_atoms(db,role,recorded_at,selector="event_id",values=(event_id,))):
        return None
    proof=_v1_external_ref(db,role,event_id,valid_at,recorded_at)
    if proof and frame:
        from .stage_manager import check_compliance
        if frame._raw_masked(proof.span_id, proof.text, legacy_cut=True) or not check_compliance(proof.text,frame.raw_rules()):
            return None
        # Full external text includes every annotation, including event-targeted legacy decisions.
        annotations = db.execute("""SELECT turn_id,event_id,quote,entity_key,predicate,contract_version,
                                    coalesce(slot_key,predicate) AS slot_key,
                                    coalesce(predicate_class,predicate) AS predicate_class
                                    FROM v2_bitemporal_events WHERE role=? AND turn_id=?""",
                                 (role, proof.span_id))
        if any(frame._raw_masked(proof.span_id, proof.text, event=dict(row), legacy_cut=row["contract_version"] == 1) for row in annotations):
            return None
    return proof


def read_external_ref(db,role,event_id,valid_at,recorded_at,*,audit_mode=False,**options):
    frame=ReadFrame(db,role,valid_at,recorded_at,audit_mode=audit_mode,**options) if needs_frame(db,role,options) else None
    return external_ref_in_frame(db,frame,role,event_id,valid_at,recorded_at,options)
