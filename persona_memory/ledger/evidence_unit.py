"""Ephemeral evidence values. Only a live ReadFrame can grant access."""
from dataclasses import dataclass, replace
import re
from typing import Literal


@dataclass(frozen=True)
class RetrievalPolicy:
    natural_trigger: bool = False
    calibrated_fusion: bool = False
    complete_units: bool = False
    adjacency: bool = False
    coordinated_pack: bool = False
    governed_cues: bool = False


DEFAULT_POLICY = RetrievalPolicy(natural_trigger=True, calibrated_fusion=True, complete_units=True,
                                 adjacency=True, coordinated_pack=True, governed_cues=True)


@dataclass(frozen=True)
class EvidenceFragment:
    turn_id: str
    session_id: str
    speaker: str
    domain: str
    start: int
    end: int
    text: str
    event_ids: tuple[str, ...]
    role_in_unit: str

    def __post_init__(self):
        if not self.text or self.start < 0 or self.end != self.start + len(self.text):
            raise ValueError("invalid source interval")


@dataclass(frozen=True)
class EvidenceUnit:
    kind: Literal["literal", "event", "qualified", "qa_pair", "anaphora_pair",
                  "accepted", "change", "conflict", "comparison"]
    mode: str
    required: tuple[EvidenceFragment, ...]
    optional: tuple[EvidenceFragment, ...]
    proof_ids: tuple[str, ...]
    subject: str
    attribution: str
    anchor_keys: frozenset[str]
    supported_fields: frozenset[str]
    dependency_ids: tuple[str, ...]
    source_intervals: tuple
    reasons: tuple = ()

    def __post_init__(self):
        if not self.required or not self.proof_ids:
            raise ValueError("empty proof")
        if self.kind in ("qa_pair", "anaphora_pair", "accepted", "change", "conflict", "comparison"):
            if len(self.required) < 2:
                raise ValueError("missing proof endpoint")


def literal_sentence(text):
    from .extractor import clauses, clause_tone
    return not any(clause_tone(text, a, b) in ("hypothetical", "reported", "quoted")
                   for a,b,_ in clauses(text))


def _complete(frame, anchor, request, rules):
    from .stage_manager import check_compliance
    from .span_recall import sentence_spans, _FIELD_CONTINUATION
    from .hybrid_recall import _tokens
    # No whole-turn grant for an independently released event.
    whole = next((s for s in frame.literal_segments(anchor)
                  if s.start <= anchor.start and s.text.startswith(anchor.text, anchor.start-s.start)), None)
    if whole is None or anchor.parent:
        return anchor, ()
    parts = tuple(sentence_spans(whole))
    pos = next((i for i,p in enumerate(parts) if p.start == anchor.start and p.text == anchor.text), None)
    if pos is None:
        return anchor, ()
    q = request.core_clause
    current = anchor.text
    first, last = pos, pos
    reasons = []
    if pos:
        prev = parts[pos-1].text
        if re.match(r"^(?:仅当|只有|如果|倘若|除非|前提是|if\b|only if\b|unless\b)", prev, re.I):
            reasons.append("condition")
        elif re.search(r"谁|何人|归属|负责人|保管人|\bwho\b", q, re.I) and (
                re.match(r"^(?:[他她它其该这那]|.{1,4}[内中里外上下]的|[由归]|(?:it|he|she|they)\b)", current, re.I)
                or re.search(r"(?:说|交代|规定|嘱咐|要求|负责|保管|管理|看管)(?:过|了)?[。.!！]?$", prev)):
            reasons.append("subject")
        elif re.match(r"^(?:仅限|但|否则|除非|前提是|条件是|unless\b|otherwise\b)",current,re.I):
            reasons.append("consequent")
        elif re.search(r"[，,、]|以及|同时|和", q) and _FIELD_CONTINUATION.match(current) and _tokens(prev) & _tokens(q):
            reasons.append("linked_fields")
        if reasons:
            first -= 1
    if pos+1 < len(parts):
        following = parts[pos+1].text
        if re.match(r"^(?:仅限|前提是|除非|条件是|否则|那么|则|但(?:不|限|须|要|是|只)|"
                    r"例外|不得|provided that\b|unless\b|otherwise\b|then\b|except\b)", following, re.I):
            last += 1
            reasons.append("restriction")
        elif re.search(r"\d[。.;；]?$",current) and re.match(r"^(?:单位|[a-z]{1,4}\b)",following,re.I):
            last += 1
            reasons.append("unit")
        elif (re.search(r"[，,、]|以及|同时|和", q) and _FIELD_CONTINUATION.match(following)
              and _tokens(following) & _tokens(q)):
            last += 1
            reasons.append("linked_fields")
    if not reasons:
        return anchor, ()
    for part in parts[first:last+1]:
        if not check_compliance(part.text, rules) or (part != anchor and not literal_sentence(part.text)):
            return anchor, ()
    start = parts[first].start
    end = parts[last].start + len(parts[last].text)
    text = whole.text[start-whole.start:end-whole.start]
    return replace(anchor, start=start, text=text), tuple(reasons)


def build_minimal_unit(frame, group, request, rules):
    """Record authorized offsets before ranking, keeping original indexed spans intact."""
    from .hybrid_recall import _tokens
    from .span_recall import _FIELD_PROOFS, _field_hits
    from .stage_manager import check_compliance
    spans = group.spans
    reasons = ()
    if (frame.retrieval_policy.complete_units and len(spans)==1 and
            group.mode in ("fact","raw") and not spans[0].parent):
        anchor, reasons = _complete(frame, spans[0], request, rules)
        spans = (anchor,)
    fragments = []
    for s in spans:
        for p in (s.parent,s) if s.parent else (s,):
            ids = tuple(e.event_id for e in group.events if e.turn_id == p.turn_id
                        and e.char_start < p.start+len(p.text) and e.char_end > p.start)
            fragments.append(EvidenceFragment(p.turn_id, p.session_id, p.speaker, p.domain,
                p.start, p.start+len(p.text), p.text, ids or ((p.proof,) if p.proof else ()),
                "parent" if p is s.parent else "core"))
    for e in group.events:
        if any(e.event_id in p.event_ids for p in fragments):
            continue
        if not e.quote:
            # Masked projections may disclose a value but never a fabricated interval.
            return None
        row = frame.rows[e.event_id]
        fragments.append(EvidenceFragment(e.turn_id, e.session_id, row["speaker"], row["span_domain"],
                                         e.char_start, e.char_end, e.quote, (e.event_id,), "event"))
    if not fragments or not all(check_compliance(f.text, rules) for f in fragments):
        return None
    mode = group.mode
    kind = (mode if mode in ("change","conflict","qa_pair","anaphora_pair","accepted") else
            "accepted" if any(s.parent for s in spans) else "qualified" if reasons else
            "event" if group.events else "literal")
    intervals = tuple((frame.role, f.turn_id, f.start, f.end, f.speaker, f.domain) for f in fragments)
    text = "\n".join(f.text for f in fragments)
    fields = request.requested_fields & _FIELD_PROOFS.keys()
    return EvidenceUnit(kind,mode,tuple(fragments),(),group.sources(),
                        group.events[0].subject if group.events else request.subject,
                        fragments[-1].speaker, frozenset(_tokens(request.focused_query) & _tokens(text)),
                        frozenset(_field_hits(fields,text)), group.sources() if len(fragments)>1 else (),
                        intervals, reasons)


def materialize(group):
    unit = group.unit
    if unit and unit.kind == "qualified":
        f = unit.required[0]
        return replace(group,spans=(replace(group.spans[0],start=f.start,text=f.text),))
    return group
