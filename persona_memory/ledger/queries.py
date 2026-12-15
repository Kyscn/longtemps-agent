"""Deterministic, role-scoped views. Every public operation owns one read snapshot."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from itertools import combinations, islice
import json
import re

from . import barrier
from .models import CountRange, ReadSnapshot, StarGraphProjection, StarLink, StarNode, StateTimeline
from .projection import event_order, project_intervals, decay
from .claims import ClaimEvent, CountClaims
from .disclosure import HUBS, READ_CAP
from .lexicon import TOTAL
from .models import SpanPointers


LOCAL_ZONE = timezone(timedelta(hours=8))
_WEEKDAYS = {day: i for i, day in enumerate("一二三四五六日")} | {"天": 6}


def local_date(stamp, zone=LOCAL_ZONE):
    return datetime.fromtimestamp(stamp, zone).date()


def _date_number(surface):
    if surface.isdecimal():
        return int(surface)
    digits = "零一二三四五六七八九"
    if "十" in surface:
        tens, units = surface.split("十", 1)
        return (digits.index(tens) if tens else 1) * 10 + (digits.index(units) if units else 0)
    return digits.index(surface)


def source_date(text, spoken_at):
    """Resolve an explicit or relative date at the time the source was spoken."""
    if match := re.search(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)", text):
        try:
            return date.fromisoformat(match[0])
        except ValueError:
            return None
    zone = LOCAL_ZONE
    if match := re.search(r"(?:UTC|GMT)\s*([+−-])(\d{1,2})(?::([0-5]\d))?", text, re.I):
        minutes = int(match[2]) * 60 + int(match[3] or 0)
        if minutes >= 24 * 60:
            return None
        zone = timezone(timedelta(minutes=minutes if match[1] == "+" else -minutes))
    elif re.search(r"当地时间|时区不明|时区不详|local time abroad", text, re.I):
        return None
    anchor = local_date(spoken_at, zone)
    if match := re.search(r"(?:(\d{4})年)?([一二三四五六七八九十\d]{1,3})月([一二三四五六七八九十\d]{1,3})[日号]", text):
        try:
            return date(int(match[1] or anchor.year), _date_number(match[2]), _date_number(match[3]))
        except ValueError:
            return None
    if match := re.search(r"([上下本这])(?:周|星期)([一二三四五六日天])", text):
        return anchor + timedelta(days={"上": -7, "下": 7}.get(match[1], 0)
                                  + _WEEKDAYS[match[2]] - anchor.weekday())
    for pattern, offset in ((r"\bday before yesterday\b", -2), (r"明[日天]|\btomorrow\b", 1), (r"昨[日天]|\byesterday\b", -1),
                            (r"后天", 2), (r"前天", -2), (r"今天|今日|\btoday\b", 0)):
        if re.search(pattern, text, re.I):
            return anchor + timedelta(days=offset)
    return None


def count_range(rows):
    # Identical count units are certain matches. Overlapping alias groups are
    # possible identifications; assigning each component one identity is the minimum.
    parent, groups = {}, defaultdict(set)

    def root(unit):
        while parent[unit] != unit:
            parent[unit] = parent[parent[unit]]
            unit = parent[unit]
        return unit

    for unit, alias in rows:
        parent.setdefault(unit, unit)
        if alias:
            groups[alias].add(unit)
    for group in groups.values():
        first = min(group)
        for unit in group:
            parent[root(unit)] = root(first)
    components = defaultdict(list)
    for unit in sorted(parent):
        components[root(unit)].append(unit)
    singles = sorted(g[0] for g in components.values() if len(g) == 1)
    pairs = sorted(pair for g in components.values() for pair in combinations(g, 2))
    return CountRange(len(components), len(parent), tuple(singles), tuple(pairs))


_AXES = HUBS
_V1_POINTERS = ("entity_key", "turn_id", "session_id", "alias_group_id")


def _v1_two_hops(db, role, seeds, valid_at, recorded_at, frame=None):
    seeds = set(seeds)
    start = barrier._v1_atoms(db, role, recorded_at, selector="entity_key", values=seeds)
    frontier = barrier.visible_selection(db, role, valid_at, recorded_at, start)
    if frame:frontier = barrier.safe_legacy(frame, frontier)
    found = {e.event_id: e for e in frontier}
    searched = {axis: set() for axis in _V1_POINTERS}
    searched["entity_key"].update(seeds)
    for _ in range(2):
        candidates = {}
        for axis in _V1_POINTERS:
            keys = {getattr(e, axis) for e in frontier} - {None, ""} - searched[axis]
            if keys:
                searched[axis].update(keys)
                for atom in barrier._v1_atoms(db, role, recorded_at, selector=axis, values=keys):
                    if atom.event_id not in found:
                        candidates[atom.event_id] = atom
        frontier = barrier.visible_selection(db, role, valid_at, recorded_at, tuple(candidates.values()))
        if frame:frontier = barrier.safe_legacy(frame, frontier)
        if not frontier:
            break
        found.update((e.event_id, e) for e in frontier)
    return tuple(sorted(found.values(), key=event_order))


def _graph(events, frame=None, cap=None):
    nodes, links = set(), set()
    for event in events:
        if cap is not None and len(nodes)>=cap:break
        nodes.add(("event", event.event_id, event.quote or event.value_text))
        hubs=frame.hubs(event) if isinstance(event,ClaimEvent) else ((a,getattr(event,a)) for a in _V1_POINTERS)
        for axis,key in hubs:
            if key and (cap is None or len(nodes)<cap or (axis,key,key) in nodes):
                nodes.add((axis, key, key))
                links.add(("event", event.event_id, axis, key))
    nodes, links = tuple(sorted(nodes)), tuple(sorted(links))
    wire = json.dumps((nodes, links), ensure_ascii=False, separators=(",", ":")).encode("utf8")
    return StarGraphProjection(tuple(StarNode(*row) for row in nodes), tuple(StarLink(*row) for row in links),
                               sha256(wire).hexdigest())


def _frame(db,role,valid_at,recorded_at,audit,options):
    if barrier.needs_frame(db,role,options):
        return barrier.ReadFrame(db,role,valid_at,recorded_at,audit_mode=audit,**options)
    return None


def _count(events):
    claims=tuple(e for e in events if TOTAL.search(e.quote or "") and e.subject=="self")
    # A self-report of the nth visit may also witness that one particular visit.
    units={(e.count_unit,e.alias_group_id) for e in events
           if e.modality=="occurred" and e.polarity=="affirm" and e.count_unit}
    return CountClaims(count_range(units),claims)


class LedgerQueries:
    def governed_recent_context(self,role,session_id,recorded_at,*,valid_at=None,audience_context=None,local_judgment="ok",paragraph_boundary=False,max_turns=4,byte_budget=300):
        with self._transaction() as db:
            frame=barrier.ReadFrame(db,role,recorded_at if valid_at is None else valid_at,recorded_at,
                                    session_id=session_id,audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
            return frame.recent_context(min(16,max_turns),min(600,byte_budget))

    def extraction_messages(self,role,session_id,recorded_at,turn_text,*,audience_context=None,local_judgment="ok",paragraph_boundary=False,**kwargs):
        from .extractor import build_extraction_messages
        from .lexicon import capture_allowed
        from .audience_privacy import check_boundary
        check_boundary(paragraph_boundary)
        if not capture_allowed(turn_text):return []
        with self._transaction() as db:
            frame = barrier.ReadFrame.for_utterance(db, role, recorded_at, recorded_at, turn_text,
                    speaker=kwargs.get("speaker","user"), paragraph_boundary=paragraph_boundary, local_judgment=local_judgment,
                    session_id=session_id, audience_context=audience_context)
            if frame is None:
                return []
            if any(row[0] in frame.source_restricted_turns for row in db.execute(
                    "SELECT turn_id FROM v2_raw_spans WHERE role=? AND full_text=?",(role,turn_text))):
                return []
            context = frame.recent_context()
        kwargs.pop("recent_context", None)
        return build_extraction_messages(turn_text,recent_context=context,**kwargs)

    def extraction_request(self,role,session_id,recorded_at,turn_text,*,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        from .extractor import EXTRACT_JSON_SCHEMA_V201
        return {"messages":self.extraction_messages(role,session_id,recorded_at,turn_text,audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary,**options),
                "schema":EXTRACT_JSON_SCHEMA_V201}

    def query_constrained_hub(self,role,constraints,valid_at,recorded_at,*,fallback_text=None,read_cap=READ_CAP,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        from .disclosure import PER_HUB_CAP
        if not isinstance(constraints,dict) or not constraints or any(
                axis not in HUBS or not isinstance(value,str) or not value or value=="unclassified"
                for axis,value in constraints.items()):
            raise ValueError("invalid hub constraints")
        cap=max(0,min(READ_CAP,read_cap))
        with self._transaction() as db:
            frame=barrier.ReadFrame(db,role,valid_at,recorded_at,audit_mode=audit_mode,**options)
            visible=frame.current()
            required=set(constraints.items())
            structured=[e for e in visible if required.issubset(frame.hubs(e))][:min(cap,PER_HUB_CAP)]
            items=[dict(event=e,provenance="structured") for e in structured]
            if fallback_text and fallback_text.strip():
                needle=fallback_text.strip().casefold()
                for e in visible:
                    if len(items)>=cap:break
                    if e not in structured and not required.issubset(frame.hubs(e)) and any(
                            needle in field.casefold() for field in (e.predicate,e.quote)):
                        items.append(dict(event=e,provenance="unstructured_fallback"))
            return dict(items=items,count_range=_count(structured).ledger_count_range)

    def query_state_timeline(self,role,predicate,entity_key=None,valid_at=None,recorded_at=None,*,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            if frame:
                timeline=frame.timeline(predicate,entity_key)
                if any((timeline.history,timeline.conflict,timeline.unassertable)) or predicate in barrier.REGISTRY_SLOTS:
                    return timeline
            atoms=barrier._v1_atoms(db,role,recorded_at,selector="entity_key",values=(entity_key,),
                                    predicate=predicate,modality="state") if barrier.legacy_allowed(options) else ()
            if frame:atoms=barrier.safe_legacy(frame,atoms)
            history=project_intervals(atoms,valid_at,include_history=True)
            return StateTimeline(history,tuple(e for e in history if e.valid_from<=valid_at<e.valid_to))

    def query_distinct_count(self,role,predicate,valid_at,recorded_at,*,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            if frame and (predicate in barrier.REGISTRY_SLOTS or any(e["predicate"]==predicate for e in frame.rows.values())):
                return _count([e for e in frame.current() if predicate in (e.slot_key,e.predicate)])
            if not barrier.legacy_allowed(options):return count_range(())
            if frame:
                items=project_intervals(barrier.safe_legacy(frame,barrier._v1_atoms(db,role,recorded_at,predicate=predicate)),valid_at)
                return count_range((e.count_unit,e.alias_group_id) for e in items if e.modality=="occurred" and e.count_unit)
            return count_range(barrier.authorized_count_units(db,role,predicate,valid_at,recorded_at))

    def query_two_hop_facts(self,role,seed_entities,valid_at,recorded_at,*,audit_mode=False,read_cap=READ_CAP,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            seeds=tuple(seed_entities)
            old=_v1_two_hops(db,role,seeds,valid_at,recorded_at,frame) if barrier.legacy_allowed(options) else ()
            if not frame:return old
            return (frame.walk(seeds,read_cap)+barrier.safe_legacy(frame,old))[:max(0,min(read_cap,READ_CAP))]

    def lookup_span_pointers(self,role,turn_id,valid_at,recorded_at,*,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            return barrier.read_span_pointers(db,role,turn_id,valid_at,recorded_at,audit_mode=audit_mode,**options)

    def read_external_ref(self,role,event_id,valid_at,recorded_at,*,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            return barrier.external_ref_in_frame(db,frame,role,event_id,valid_at,recorded_at,options)

    def project_star_graph(self,role,valid_at,recorded_at,*,seed_entities=None,read_cap=READ_CAP,audit_mode=False,v2_only=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            seeds=None if seed_entities is None else tuple(seed_entities)
            old=()
            if not v2_only and barrier.legacy_allowed(options):
                old=(project_intervals(barrier._v1_atoms(db,role,recorded_at),valid_at) if seeds is None
                     else _v1_two_hops(db,role,seeds,valid_at,recorded_at,frame))
            if not frame:return _graph(old)
            cap=max(0,min(read_cap,READ_CAP))
            events=frame.current() if seeds is None else frame.walk(seeds,cap)
            return _graph(events+barrier.safe_legacy(frame,old),frame,cap)

    def query_unmapped_evidence(self,role,predicate_class,valid_at,recorded_at,*,subject="self",audit_mode=False,read_cap=READ_CAP,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        """Dated fallback evidence ordered newest first, without inventing a comparison slot."""
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,{**options,"subject":subject})
            if frame is None:return ()
            eligible=(e for e in frame.current() if e.slot_key is None and e.predicate_class==predicate_class)
            return tuple(islice(eligible,max(0,min(read_cap,READ_CAP))))

    def query_soft_track(self,role,modality,valid_at,recorded_at,*,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        if modality not in ("plan","commitment"):raise ValueError("unknown soft track")
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            return frame.current(soft=modality) if frame else ()

    def read_snapshot(self,role,valid_at,recorded_at,*,audit_mode=False,audience_context=None,local_judgment="ok",paragraph_boundary=False,**options):
        options.update(audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
        with self._transaction() as db:
            frame=_frame(db,role,valid_at,recorded_at,audit_mode,options)
            facts,directory=barrier.material_in_frame(db,frame,role,valid_at,recorded_at,options)
            units=defaultdict(list)
            for e in facts:
                if e.modality=="occurred" and e.count_unit and (not isinstance(e,ClaimEvent) or e.polarity=="affirm"):
                    units[(e.slot_key or e.predicate) if isinstance(e,ClaimEvent) else e.predicate].append((e.count_unit,e.alias_group_id))
            counts={p:count_range(u) for p,u in units.items()}
            if frame:
                modern=defaultdict(list)
                for e in facts:
                    if isinstance(e,ClaimEvent) and e.polarity=="affirm" and (e.count_unit or TOTAL.search(e.quote)):
                        modern[e.slot_key or e.predicate].append(e)
                counts.update((key,_count(events)) for key,events in modern.items())
            return ReadSnapshot(facts,directory,tuple(sorted(counts.items())),
                                decay(db,role,[e.event_id for e in facts],valid_at,recorded_at),_graph(facts,frame,READ_CAP if frame else None))
