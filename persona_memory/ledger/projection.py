"""Interval overlays and mood are views of surviving evidence."""
from collections import defaultdict
from dataclasses import replace
from heapq import heappop, heappush
from math import fsum


def event_order(event):
    return event.valid_from, event.valid_to, event.recorded_from, event.turn_id, event.event_id


def _overlay(group):
    if len(group) == 1:
        return group
    # At any valid instant the highest recorded-order covering atom wins.
    # Sweep the endpoints once, including disjoint ranges and shared boundaries.
    ordered = sorted(group, key=lambda e: (e.recorded_from, e.turn_id, e.event_id))
    starts, boundaries = defaultdict(list), set()
    for rank, e in enumerate(ordered):
        starts[e.valid_from].append((-rank, e.valid_to))
        boundaries.update((e.valid_from, e.valid_to))
    active, pieces = [], []
    points = sorted(boundaries)
    for a, b in zip(points, points[1:]):
        for item in starts.get(a, ()):
            heappush(active, item)
        while active and active[0][1] <= a:
            heappop(active)
        if active:
            rank = -active[0][0]
            if pieces and pieces[-1][0] == rank and pieces[-1][2] == a:
                pieces[-1] = (rank, pieces[-1][1], b)
            else:
                pieces.append((rank, a, b))
    return [replace(ordered[rank], valid_from=a, valid_to=b) for rank, a, b in pieces]


def project_intervals(atoms, valid_at, *, include_history=False):
    states = defaultdict(list)
    result = []
    for atom in atoms:
        if atom.modality == "state":
            states[(atom.subject, atom.predicate, atom.entity_key)].append(atom)
        else:
            result.append(atom)
    for group in states.values():
        result.extend(_overlay(group))
    return tuple(sorted((e for e in result if include_history or e.valid_from <= valid_at < e.valid_to),
                        key=event_order))


def project_mood(db, role, visible_events, valid_at, recorded_at, *, audit_mode=False, **options):
    from .barrier import load_authorized_atoms, visible_selection
    from .claims import ClaimEvent
    requested = {e.event_id for e in visible_events}
    atoms = load_authorized_atoms(db, role, recorded_at, selector="event_id", values=requested,
                                  valid_at=valid_at, audit_mode=audit_mode, **options)
    legacy = visible_selection(db, role, valid_at, recorded_at, tuple(e for e in atoms if not isinstance(e,ClaimEvent)))
    return decay(db,role,[e.event_id for e in legacy]+[e.event_id for e in atoms if isinstance(e,ClaimEvent)],valid_at,recorded_at)


def decay(db,role,event_ids,valid_at,recorded_at):
    ids=sorted(set(event_ids))
    terms = []
    for start in range(0, len(ids), 400):
        batch = ids[start:start+400]
        marks = ",".join("?" for _ in batch)
        rows = db.execute(f"""SELECT strength,half_life_seconds,created_at FROM v2_mood_effects
                              WHERE role=? AND event_id IN ({marks}) AND created_at<=? ORDER BY event_id""",
                          (role, *batch, min(valid_at, recorded_at)))
        terms.extend(strength * 2 ** (-(valid_at-created)/half_life) for strength, half_life, created in rows)
    return fsum(terms)
