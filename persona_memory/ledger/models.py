"""Immutable values crossing the ledger's write and read boundaries."""
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class RawSpanInput:
    turn_id: str
    session_id: str
    full_text: str
    created_at: int
    op_id: str
    speaker: str = "user"
    source_domain: str = "personal"
    auth_status: str = "allowed"


@dataclass(frozen=True)
class EventAtomInput:
    char_start: int
    char_end: int
    quote: str
    modality: str
    predicate: str
    entity_key: str
    value_text: str
    valid_from: int
    recorded_from: int
    valid_to: int = 2**63 - 1
    subject: str = "self"
    count_unit: Optional[str] = None
    alias_group_id: Optional[str] = None
    ambiguity_note: Optional[str] = None
    external_ref_span_id: Optional[str] = None


@dataclass(frozen=True)
class ProjectedEvent(EventAtomInput):
    event_id: str = ""
    turn_id: str = ""
    session_id: str = ""
    layer: str = ""


@dataclass(frozen=True)
class MoodEffectInput:
    event_id: str
    strength: float
    half_life_seconds: float
    created_at: int


@dataclass(frozen=True)
class SovereigntyDecision:
    role: str
    action_type: str
    target_turn_id: str
    created_at: int
    op_id: str
    permission_version: int
    target_event_id: Optional[str] = None
    scope_rule: Optional[str] = None
    reason_text: Optional[str] = None


@dataclass(frozen=True)
class CountRange:
    min_count: int
    max_count: int
    resolved_units: tuple[str, ...]
    ambiguous_pairs: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ExternalRefProof:
    event_id: str
    span_id: str
    text: str
    entity_source: str
    experience_source: str = "personal"


@dataclass(frozen=True)
class SpanPointers:
    turn_id: str
    events: tuple[ProjectedEvent, ...]
    full_text: Optional[str]


@dataclass(frozen=True)
class StateTimeline:
    history: tuple[ProjectedEvent, ...]
    current: tuple[ProjectedEvent, ...]


@dataclass(frozen=True)
class StarNode:
    kind: str
    key: str
    label: str


@dataclass(frozen=True)
class StarLink:
    source_kind: str
    source_key: str
    target_kind: str
    target_key: str


@dataclass(frozen=True)
class StarGraphProjection:
    nodes: tuple[StarNode, ...]
    links: tuple[StarLink, ...]
    watermark: str


@dataclass(frozen=True)
class ReadSnapshot:
    facts: tuple[ProjectedEvent, ...]
    directory: tuple[SpanPointers, ...]
    counts: tuple[tuple[str, CountRange], ...]
    mood: float
    graph: StarGraphProjection
