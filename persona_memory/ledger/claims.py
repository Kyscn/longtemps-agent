"""Typed semantic input, governed read options and public v2 projections."""
from dataclasses import dataclass
from enum import Enum
from .models import CountRange, ProjectedEvent, StateTimeline


class ReadPurpose(str, Enum):
    PERSONAL = "personal_facts"
    ASSISTANT = "assistant_history"
    ACCEPTED = "accepted_proposal"


@dataclass(frozen=True)
class Cue:
    axis: str
    key: str
    role: str = "detail"


@dataclass(frozen=True)
class Evidence:
    event_id: str
    kind: str


@dataclass(frozen=True, kw_only=True)
class ClaimInput:
    quote: str
    modality: str
    predicate_class: str
    value_type: str
    value_key: str
    value_text: str
    entity_key: str
    claim_kind: str
    polarity: str
    epistemic: str
    stance: str
    predicate: str = ""
    subject: str = "self"
    slot_owner: str = "self"
    update_intent: str = "assert"
    time_precision: str = "unknown"
    scope_key: str = "always"
    valid_from: int | None = None
    valid_to: int = 2**63-1
    time_surface: str = ""
    left_anchor: str = ""
    count_unit: str | None = None
    alias_group_id: str | None = None
    external_ref_span_id: str | None = None
    context_needed: bool = False
    cues: tuple[Cue, ...] = ()
    evidence: tuple[Evidence, ...] = ()
    contract_version: int = 2


@dataclass(frozen=True, kw_only=True)
class ClaimEvent(ProjectedEvent):
    contract_version: int
    claim_kind: str
    polarity: str
    epistemic: str
    stance: str
    predicate_class: str
    slot_key: str | None
    slot_owner: str
    scope_key: str
    value_key: str | None
    update_intent: str
    time_precision: str


@dataclass(frozen=True)
class ConflictSet:
    members: tuple[ClaimEvent, ...]
    mutability: str


@dataclass(frozen=True)
class SlotTimeline(StateTimeline):
    conflict: ConflictSet | None = None
    lean: str | None = None
    unassertable: bool = False


@dataclass(frozen=True)
class CountClaims:
    ledger_count_range: CountRange
    self_reported_claims: tuple[ClaimEvent, ...]

    @property
    def min_count(self): return self.ledger_count_range.min_count

    @property
    def max_count(self): return self.ledger_count_range.max_count
