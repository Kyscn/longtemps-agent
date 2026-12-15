"""A transaction-local v2 read barrier. Private candidates never leave this module as model material."""
from collections import defaultdict
from dataclasses import fields
import re
from .audience_privacy import audience_privacy, normalize_audience, unsealed_turns, normalize_local_judgment, check_boundary
from .claims import ClaimEvent, ConflictSet, ReadPurpose, SlotTimeline
from .governance import applicable, rule, silent_matches, targeting
from .lexicon import NEGATION, forbidden_terms, subject_is_mentioned
from .models import SpanPointers
from .registry import REGISTRY
from .slot_projection import key_for, legacy_frequency, overlay, record_order

READ_CAP=128
PER_HUB_CAP=24
HUBS=("entity_key","alias_group_id","predicate_class","episode","time_bucket")
_AVERSION = re.compile(r"不(?:喜欢|爱|想|能|碰|用|要|行|耐受|是|会|去|做|怕)|并非|从未|拒不|避免|受不了|吃不下|没(?:有|去|吃|喝)|讨厌|忌口|拒绝|过敏|反感|害怕|"
                       r"\b(?:not|never|no|avoid\w*|dislik\w*|hat(?:e|ed)|allerg\w*|can['’]t|don['’]t|didn['’]t)\b", re.I)
_COLUMNS=tuple(f.name for f in fields(ClaimEvent))


from .raw_context import GovernedSpans, SpanCandidate, dependent
from .recall_request import adoption_negative


class _RestrictedUtterance(Exception):
    """Stop frame construction before loading candidate material."""


_DERIVATION = object()
_LOCAL_AUDIT = object()


class ReadFrame(GovernedSpans):
    @classmethod
    def for_utterance(cls, db, role, valid, recorded, text, *, speaker="user", paragraph_boundary=False,
                      for_query=False, audience_context=None, local_judgment="ok", **options):
        try:
            return cls(db, role, valid, recorded, _utterance=(text,speaker,paragraph_boundary,for_query),
                       paragraph_boundary=paragraph_boundary, audience_context=audience_context,
                       local_judgment=local_judgment, **options)
        except _RestrictedUtterance:
            return None

    def __init__(self,db,role,v,r,*,purpose=ReadPurpose.PERSONAL,audit_mode=False,session_id=None,
                 self_query=False,subject="self",scope_key=None,active_events=(),include_negative=False,
                 include_uncommitted=True,audience_context=None,local_judgment="ok",paragraph_boundary=False,
                 reopen=None,_utterance=None,_access=None):
        self.audience=normalize_audience(audience_context);self.audit=audit_mode
        self.db,self.role,self.v,self.r=db,role,v,r
        self.purpose=ReadPurpose(purpose);self.subject=subject
        self.boundary=check_boundary(paragraph_boundary)
        self.session=session_id;self.scope=scope_key;self.active=set(active_events)
        self.self_query=self_query;self.reopen=reopen;self.negative=include_negative;self.hot=include_uncommitted
        self._audience_privacy=audience_privacy(db,role,r,session_id)
        self.request_locked=self.audience!="private" or normalize_local_judgment(local_judgment)!="ok"
        if _access is not _DERIVATION and _access is not _LOCAL_AUDIT:
            live=self._audience_privacy
            if _utterance is not None:
                text,speaker,boundary,_=_utterance
                from .lexicon import capture_allowed
                if (self.request_locked or not capture_allowed(text) or
                        live.restricts_current(session_id,text,speaker=speaker,paragraph_boundary=boundary)):
                    raise _RestrictedUtterance()
        self.governance=applicable(db,role,r,audit_mode)
        self.source_restricted_turns=set(self._audience_privacy.turns)
        if _access is _LOCAL_AUDIT and not self.request_locked:
            self.source_restricted_turns-=unsealed_turns(db,role,r,v,self.audience)
        self._audience_restricted_turns=self.source_restricted_turns
        self.rows={};self.turns=defaultdict(list);self.hidden=defaultdict(list)
        self.cues=defaultdict(list);self.directives=[];self._suppressed=set()
        self._parts={};self._flat=[]
        if self.request_locked:
            self._auxiliary=[]
            self._parents={}
            self._context_exclusions=defaultdict(set)
            self._retired=set()
            self.contested=defaultdict(list)
        else:
            self._load()

    def audience_restricts(self, turn):
        return self.request_locked or turn in self._audience_restricted_turns

    def restricts_current_utterance(self, text, *, speaker="user", paragraph_boundary=False, for_query=False):
        return self.request_locked or self._audience_privacy.restricts_current(
            self.session, text, speaker=speaker, paragraph_boundary=check_boundary(paragraph_boundary) or self.boundary)

    def open_query(self, text, boundary=False):
        privacy = self._audience_privacy
        if self.request_locked:return False
        return not privacy.restricts_current(self.session,text,speaker="user",paragraph_boundary=boundary)

    def can_reopen(self, decision):
        return self.self_query and (self.reopen is None or decision["decision_id"] in self.reopen)

    def _status(self,e):
        if (e["contract_version"]!=2 or e["auth_status"]!="allowed" or e["source_domain"]!="personal"
                or e["span_domain"]!="personal" or e["speaker"]!=e["span_speaker"]):return "hidden"
        if e["recorded_from"]>self.r or e["created_at"]>self.r:return "hidden"
        if not self.hot and e["layer"]=="L0 hot_uncommitted":return "hidden"
        if e["scope_key"].startswith("session:") and e["scope_key"]!="session:"+str(self.session):return "hidden"
        if e["scope_key"].startswith("before_event:") and e["scope_key"][13:] not in self.active:return "hidden"
        if self.scope and e["scope_key"] not in ("always",self.scope):return "hidden"
        masked=self.audience_restricts(e["turn_id"])
        for d in self.governance:
            if silent_matches(d,e,self.v,self.session,self.can_reopen(d),self.audience):masked=True
            if targeting(d,e["turn_id"],e["event_id"]):
                if rule(d["scope_rule"]).get("op")=="detach_cue":continue
                if d["action_type"] in ("CORRECTION","TOMBSTONE_DELETE"):return "hidden"
                if d["action_type"]=="DISABLE":masked=True
        return "mask" if masked else "open"

    def _eligible(self,e):
        if not subject_is_mentioned(e["subject"], e.get("subject_evidence", e["quote"])):
            return False
        if self.subject is not None and e["subject"] != self.subject:
            return False
        if e["subject"] != "self" and e["predicate_class"] == "health" and not (
                self.self_query and self.subject == e["subject"]):
            return False
        if self.purpose == ReadPurpose.ASSISTANT:
            return e["claim_kind"] == "assistant_utterance" and e["speaker"] == "assistant"
        return (e["speaker"] == "user" and e["claim_kind"] != "assistant_utterance"
                and (self.purpose != ReadPurpose.ACCEPTED or e["claim_kind"] == "accepted_proposal"))

    def _load(self):
        refs=defaultdict(list)
        for c,e,k in self.db.execute("SELECT claim_event_id,evidence_event_id,kind FROM v2_claim_evidence WHERE role=?",(self.role,)):
            refs[c].append((e,k))
        sql="""SELECT e.*,s.session_id,s.created_at,s.auth_status,
               CASE WHEN length(s.full_text)<=48 THEN s.full_text ELSE '' END AS short_source,s.speaker AS span_speaker,s.source_domain AS span_domain,
               CASE WHEN p.event_id IS NULL THEN 'L2 committed' ELSE 'L0 hot_uncommitted' END AS layer
               FROM v2_bitemporal_events e JOIN v2_raw_spans s USING(role,turn_id)
               LEFT JOIN v2_pending_commits p USING(role,event_id) WHERE e.role=? AND e.contract_version!=1"""
        for row in self.db.execute(sql,(self.role,)):
            e=dict(row);self.rows[e["event_id"]]=e;self.turns[e["turn_id"]].append(e)
        for row in self.db.execute("""SELECT turn_id,quote,value_text,entity_key AS value_key FROM v2_bitemporal_events v
                WHERE role=? AND contract_version=1 AND EXISTS(SELECT 1 FROM v2_bitemporal_events x
                WHERE x.role=v.role AND x.turn_id=v.turn_id AND x.contract_version!=1)""",(self.role,)):
            self.hidden[row["turn_id"]].append(dict(row))
        candidates=[];cancelled=set()
        self._auxiliary = []
        self._parents = {}
        self._context_exclusions = defaultdict(set)
        governed = self.governed_directive_turns()
        for eid,e in self.rows.items():
            status=self._status(e)
            supported_parent = True
            if e["claim_kind"]=="accepted_proposal":
                parents=[self.rows.get(k) for k,kind in refs[eid] if kind=="proposal"]
                p=parents[0] if len(parents)==1 else None
                if not p or p["claim_kind"]!="assistant_utterance" or self._status(p)=="hidden":status="hidden"
                elif p["stance"]!="literal" or p["epistemic"]!="asserted":supported_parent=False
                else:
                    self._parents[eid] = p
                    e["subject_evidence"]=p["quote"]
                    for col in ("value_key","value_text","entity_key","count_unit","alias_group_id"):e[col]=p[col]
                    if self._status(p)=="mask" and status=="open":status="mask"
            directive = (e["predicate_class"] == "assistant_directive" and e["claim_kind"] == "user_assertion"
                         and e["speaker"] == "user")
            asserted = e["stance"] == "literal" and e["epistemic"] == "asserted" and e["polarity"] != "hedge"
            eligible = supported_parent and self._eligible(e)
            live = e["valid_from"] <= self.v < e["valid_to"]
            if e["subject"] != "self" and e["predicate_class"] == "health" and not eligible:
                status = "hidden"
            if directive:
                if status == "open" and asserted and eligible and live:
                    self.directives.append(e)
                if e["turn_id"] in governed or forbidden_terms(e["quote"]):
                    status = "hidden"
            if status != "open":
                self.hidden[e["turn_id"]].append(e)
            if e["speaker"]=="user" and (dependent(e["quote"]) or dependent(e["short_source"])) and e["claim_kind"]!="accepted_proposal":
                continue
            if (not eligible or not asserted or directive or e["polarity"] == "negate"
                    or e["modality"] in ("plan", "commitment")):
                self._context_exclusions[e["turn_id"]].add(eid)
            if status == "hidden" or not eligible or e["stance"] != "literal":
                continue
            if status == "open" and live and e["epistemic"] in ("asserted","uncertain") and e["update_intent"] != "cancel":
                self._auxiliary.append(e)
            if not asserted or (directive and e["modality"] != "commitment"):
                continue
            if status=="open" and e["valid_from"]<=self.v<e["valid_to"]:
                cancelled.update(k for k,kind in refs[eid] if kind=="corrects" and k in self.rows
                                 and self.rows[k]["subject"]==e["subject"] and e["update_intent"]=="correct")
            if e["update_intent"]=="cancel":
                if status=="open" and e["valid_from"]<=self.v<e["valid_to"]:
                    cancelled.update(k for k,kind in refs[eid] if kind=="cancels")
                continue
            # An explicit negative can retire a member. An inferred negative cannot overwrite.
            if e["polarity"]=="negate" and not (NEGATION.search(e["quote"]) or adoption_negative(e["quote"]) or e["update_intent"] in ("correct","revoke","update")):
                continue
            spec=REGISTRY[2].get(e["slot_key"])
            if e["slot_key"] and not spec:continue
            if (spec and spec.cardinality_mode in ("mutex_single","multi_set") and not legacy_frequency(e)
                    and e["modality"] in ("state","preference")
                    and self.purpose!=ReadPurpose.ASSISTANT):
                candidates.append((e,status))
            elif status=="open" and (e["polarity"]!="negate" or self.negative):
                self._flat.append(e)
        self._flat=[e for e in self._flat if e["event_id"] not in cancelled]
        self._auxiliary = [e for e in self._auxiliary if e["event_id"] not in cancelled]
        self._retired = cancelled
        for eid in cancelled:
            if eid in self.rows:
                row = self.rows[eid]
                self._context_exclusions[row["turn_id"]].add(eid)
                self.hidden[row["turn_id"]].append(row)
        self._parts=overlay((e, visibility) for e, visibility in candidates if e["event_id"] not in cancelled)
        self.contested=defaultdict(list)
        for pieces in self._parts.values():
            for piece in pieces:
                if piece.mode=="conflict" and piece.start<=self.v<piece.end:
                    for eid in piece.ids:self.contested[self.rows[eid]["turn_id"]].append(self.rows[eid])
        for eid,axis,key in self.db.execute("SELECT event_id,axis,cue_key FROM v2_cue_links WHERE role=?",(self.role,)):
            if axis not in HUBS:continue
            if any(rule(d["scope_rule"]).get("op")=="detach_cue" and targeting(d,self.rows[eid]["turn_id"],eid)
                   and rule(d["scope_rule"]).get("axis")==axis and rule(d["scope_rule"]).get("cue_key")==key
                   for d in self.governance if eid in self.rows):continue
            self.cues[eid].append((axis,key))

    def _supported_slices(self, e):
        """Separate an overlong extraction from an embedded quotation or fictional clause."""
        left, right = e["char_start"], e["char_end"]
        cuts = sorted((max(left, r["char_start"]), min(right, r["char_end"]))
                      for r in self.turns[e["turn_id"]] if r["event_id"] != e["event_id"]
                      and (r["stance"] != "literal" or r["epistemic"] in ("hypothetical","reported"))
                      and r["char_start"] < right and left < r["char_end"]
                      and not (r["char_start"] <= left and right <= r["char_end"]))
        if not cuts:
            return [(left,right,e["quote"])]
        pieces = []
        cursor = left
        for a,b in cuts + [(right,right)]:
            if cursor < a:
                piece = e["quote"][cursor-left:a-left]
                if piece.strip():
                    pieces.append((cursor,a,piece))
            cursor = max(cursor,b)
        return pieces

    def public(self,e,start=None,end=None,obscure_end=False):
        if e["event_id"] in self._retired or self._status(e) != "open":
            return None
        parent = self._parents.get(e["event_id"])
        if parent is not None and (not parent["valid_from"] <= self.v < parent["valid_to"] or self.public(parent) is None):
            return None
        row={k:e[k] for k in _COLUMNS};row["external_ref_span_id"]=None
        if start is not None:row["valid_from"]=start
        if end is not None:row["valid_to"]=end
        if obscure_end:row.update(valid_to=None,time_precision="unknown")
        siblings=self.hidden.get(e["turn_id"],[])+[x for x in self.contested.get(e["turn_id"],[]) if x["event_id"]!=e["event_id"]]
        if siblings:
            protected={s for x in siblings for s in (x["quote"],x["value_text"],x["value_key"]) if s}
            # Never reconstruct a partly hidden turn from overlapping text or unchecked labels.
            if any(s in str(row[k]) for k in ("value_text","value_key","entity_key","predicate","count_unit","alias_group_id","scope_key","slot_owner","subject")
                   for s in protected):return None
            row.update(quote="",char_start=0,char_end=0,ambiguity_note=None)
        else:
            pieces = self._supported_slices(e)
            if not pieces:
                return None
            left, right, excerpt = max(pieces, key=lambda p:(bool(e["value_text"] and e["value_text"] in p[2]), len(p[2])))
            if excerpt != e["quote"]:
                # An assertion can authorize only the value grounded outside the excluded clause.
                if e["value_text"] in e["quote"] and e["value_text"] not in excerpt:
                    return None
                row.update(quote=excerpt,char_start=left,char_end=right)
        from .stage_manager import check_compliance
        material = " ".join(str(row[k] or "") for k in
                            ("quote", "value_text", "value_key", "entity_key", "predicate", "count_unit", "subject"))
        if self._raw_masked(e["turn_id"], material, event=e) or not check_compliance(material, self.raw_rules()):
            return None
        return ClaimEvent(**row)

    def supported_spans(self, events):
        """Only the independently checked, anchored intervals of visible assertions."""
        from .stage_manager import check_compliance
        for event in events:
            row = self.rows[event.event_id]
            if row["claim_kind"] != "user_assertion" or event.subject != "self":
                continue
            turn = event.turn_id
            blocked = (*self.hidden.get(turn, ()), *self.contested.get(turn, ()))
            if any("char_start" not in other for other in blocked):
                continue
            protected = {other[key] for other in blocked if other["event_id"] != event.event_id
                         for key in ("quote","value_text","value_key") if other[key]}
            for start, end, text in self._supported_slices(row):
                if any(other["char_start"] < end and start < other["char_end"] for other in blocked):
                    continue
                if any(term in text for term in protected):
                    continue
                if self._raw_masked(turn, text, event=row) or not check_compliance(text, self.raw_rules()):
                    continue
                yield SpanCandidate(turn, event.session_id, text, row["created_at"], "user", "personal",
                                    start=start, proof=event.event_id)

    def accepted_span(self, event):
        if not event.quote or (row := self._parents.get(event.event_id)) is None:
            return None
        parent = self.public(row)
        if parent is None or not parent.quote:
            return None
        child_row = self.rows[event.event_id]
        if self.hidden.get(parent.turn_id) or self.hidden.get(event.turn_id):
            return None
        support = SpanCandidate(parent.turn_id, parent.session_id, parent.quote, row["created_at"],
                                "assistant", "personal", start=parent.char_start, proof=parent.event_id)
        return SpanCandidate(event.turn_id, event.session_id, event.quote, child_row["created_at"],
                             "user", "personal", parent=support, start=event.char_start, proof=event.event_id)

    def _segment_event(self,pieces,index):
        part=pieces[index]
        event=self.rows[part.ids[0]]
        start=part.start
        touches_mask=index+1<len(pieces) and pieces[index+1].mode=="mask"
        # A finite mask can split a public row in two. Neither seam is a public date.
        previous=index-1
        while previous>=0 and pieces[previous].mode=="mask":
            touches_mask=True
            if previous==0 or pieces[previous-1].ids!=part.ids:
                start=event["valid_from"]
                break
            start=pieces[previous-1].start
            previous-=2
        return self.public(event,start,part.end,touches_mask)

    def current(self,soft=None):
        result=[self.public(e) for e in self._flat if e["valid_from"]<=self.v<e["valid_to"] and (e["modality"]==soft if soft else e["modality"] not in ("plan","commitment") or self.purpose==ReadPurpose.ASSISTANT)]
        for pieces in (() if soft else self._parts.values()):
            for i,p in enumerate(pieces):
                if p.start<=self.v<p.end and (p.mode=="single" or self.negative and p.mode=="negative"):
                    result.append(self._segment_event(pieces,i))
        return tuple(sorted(filter(None,result),key=lambda e:(-e.recorded_from,e.turn_id,e.event_id)))

    def soft_uncertain(self):
        return tuple(item for e in self._auxiliary if e["epistemic"] == "uncertain"
                     and e["polarity"] != "negate" and e["predicate_class"] != "assistant_directive"
                     and (item := self.public(e)))

    def planned_evidence(self, mode):
        return tuple(item for row in self._flat if row["modality"] == mode and row["created_at"] <= self.v < row["valid_to"]
                     and (item := self.public(row)))

    def negative_evidence(self):
        result = []
        for e in self._auxiliary:
            if (e["polarity"] != "negate" or e["predicate_class"] == "assistant_directive"
                    or not (NEGATION.search(e["quote"]) or _AVERSION.search(e["quote"]) or adoption_negative(e["quote"]))):
                continue
            slot = REGISTRY[2].get(e["slot_key"])
            if slot and slot.cardinality_mode in ("multi_set","mutex_single") and e["modality"] in ("state","preference"):
                active = next((p for p in self._parts.get(key_for(e), ()) if p.start <= self.v < p.end), None)
                if active and (active.mode in ("conflict", "mask") or
                               any(record_order(self.rows[i]) > record_order(e) for i in active.ids)):
                    continue
            if item := self.public(e):
                result.append(item)
        return tuple(result)

    def inventory_cancellations(self):
        """Explicit lifecycle cancellations that pass the same transaction's read barrier."""
        return tuple(item for e in self.rows.values()
                     if e["update_intent"]=="cancel" and e["epistemic"]=="asserted"
                     and e["claim_kind"]=="user_assertion" and self._eligible(e)
                     and e["valid_from"]<=self.v<e["valid_to"]
                     and (item:=self.public(e)))

    def timeline(self,slot,entity=None,*,partition=None):
        history=[];current=[];conflict=[];masked=False;mutable=False
        groups = self._parts.items() if partition is None else ((partition, self._parts[partition]),)
        for key,pieces in groups:
            if slot!=key[1] and not any(self.rows[eid]["predicate"]==slot for p in pieces for eid in p.ids):continue
            if entity and not any(self.rows[eid]["entity_key"]==entity for p in pieces for eid in p.ids):continue
            for i,p in enumerate(pieces):
                now=p.start<=self.v<p.end
                if now and p.mode=="mask":masked=True
                if p.mode=="single" or self.negative and p.mode=="negative":
                    if i and pieces[i-1].mode=="mask" and p.start>self.v:continue
                    public=self._segment_event(pieces,i)
                    if public:
                        if public not in history:history.append(public)
                        if now:current.append(public)
                if now and p.mode=="conflict":
                    conflict.extend(x for eid in p.ids if (x:=self.public(self.rows[eid])))
                    mutable=REGISTRY[2][key[1]].mutability=="mutable" and self.rows[p.ids[-1]]["predicate_class"]!="health"
        order=lambda e:(e.valid_from,e.recorded_from,e.event_id)
        cs=ConflictSet(tuple(conflict),"mutable" if mutable else "sticky") if conflict else None
        return SlotTimeline(tuple(sorted(history,key=order)),tuple(sorted(current,key=order)),cs,
                            conflict[-1].value_text if conflict and mutable else None,masked)

    def governed_directive_turns(self):
        from .governance import INTERNAL_PRIVACY
        return {turn for turn,scope in self.db.execute("""SELECT target_turn_id,scope_rule
            FROM v2_sovereignty_log WHERE role=? AND action_type='SILENT_SCOPE'""",(self.role,))
                if rule(scope).get("op") not in (*INTERNAL_PRIVACY,"audience_unseal")}

    def directive_reason(self,d,cfg):
        if self.audience_restricts(d["target_turn_id"]):return None
        if not self.can_reopen(d) or cfg.get("allow_self_query") is not True:return None
        for e in self.turns.get(d["target_turn_id"],()):
            if (e["predicate_class"]!="assistant_directive" or e["claim_kind"]!="user_assertion"
                    or e["speaker"]!="user" or e["source_domain"]!="personal" or e["auth_status"]!="allowed"
                    or e["stance"]!="literal" or e["epistemic"]!="asserted" or e["recorded_from"]>self.r):continue
            if any(targeting(other,e["turn_id"],e["event_id"]) and other["action_type"] in
                   ("TOMBSTONE_DELETE","DISABLE","CORRECTION") for other in self.governance):continue
            if any(other.get("event_id")!=e["event_id"] for other in self.hidden.get(e["turn_id"],())):continue
            safe_slices = self._supported_slices(e)
            bounds=cfg.get("reason_offsets")
            if isinstance(bounds,list) and len(bounds)==2 and all(type(i) is int for i in bounds):
                a,b=bounds
                if 0<=a<b<=len(e["quote"]) and any(lo<=e["char_start"]+a<e["char_start"]+b<=hi for lo,hi,_ in safe_slices):
                    return e["quote"][a:b]
            reason=cfg.get("safe_reason")
            if isinstance(reason,str) and reason and any(reason in piece for _,_,piece in safe_slices):return reason
        return None

    def past_state_predicates(self):
        return {e["predicate"] for e in self._flat if e["modality"] in ("state", "preference")
                and e["valid_to"] <= self.v and self.public(e) is not None}

    def state_evidence(self,predicate):
        """Dated fallback for slots without an exclusive projection, including expired state evidence."""
        eligible=(self.public(e) for e in self._flat if e["predicate"]==predicate and
                  e["modality"] in ("state","preference") and e["valid_from"]<=self.v)
        return tuple(sorted(filter(None,eligible),key=lambda e:(e.valid_from,e.recorded_from)))

    def pointers(self,turn,events):
        if self.audience_restricts(turn):return SpanPointers(turn,(),None)
        whole=None
        if events and not self.hidden.get(turn) and not self.contested.get(turn) and not self._context_exclusions.get(turn):
            # Mixed-version and not-yet-authorized annotations never unlock an entire raw span.
            count=self.db.execute("SELECT count(*) FROM v2_bitemporal_events WHERE role=? AND turn_id=?",(self.role,turn)).fetchone()[0]
            if count==len(self.turns[turn]):
                raw = self.db.execute("""SELECT full_text FROM v2_raw_spans WHERE role=? AND turn_id=?
                    AND auth_status='allowed' AND source_domain='personal' AND created_at<=?""",
                    (self.role,turn,self.r)).fetchone()
                if raw:
                    from .stage_manager import check_compliance
                    if not self._raw_masked(turn,raw[0]) and check_compliance(raw[0],self.raw_rules()):
                        whole = raw[0]
        return SpanPointers(turn,tuple(events),whole)

    def searchable_cues(self, event):
        """Only direct, attached hubs of a live, unrestricted assertion."""
        row = self.rows.get(event.event_id)
        turn = event.turn_id
        if (self.request_locked or self.purpose != ReadPurpose.PERSONAL or not row
                or self._status(row) != "open" or self.hidden.get(turn) or self.contested.get(turn)
                or self._context_exclusions.get(turn) or self._raw_masked(turn,event.quote,event=row)
                or event.event_id in self._retired or not self.cues.get(event.event_id)):
            return ()
        if not any(e.event_id == event.event_id for e in self.current()):
            return ()
        from .fusion import normalized
        hubs = set(self.hubs(event))
        return tuple((axis,normalized(key)) for axis,key in self.cues[event.event_id]
                     if (axis,key) in hubs and len(normalized(key)) >= 2)

    def hubs(self,e):
        if e.predicate_class=="unclassified" or e.modality in ("plan","commitment"):return ()
        pairs=[("entity_key",e.entity_key),("alias_group_id",e.alias_group_id),("predicate_class",e.predicate_class)]
        if not self.hidden.get(e.turn_id):pairs+=self.cues[e.event_id]
        return tuple(sorted({(a,k) for a,k in pairs if k}))

    def walk(self,seeds,cap):
        limit=min(READ_CAP,max(0,cap))
        events=self.current();by_hub=defaultdict(list)
        for e in events:
            for hub in self.hubs(e):
                if len(by_hub[hub])<PER_HUB_CAP:by_hub[hub].append(e)
        frontier=sorted({("entity_key",s) for s in seeds});found={};seen=set()
        for _ in range(3):
            following=set()
            for key in frontier:
                for e in by_hub[key]:
                    if e.event_id in found:continue
                    if len(found)>=limit:return tuple(found.values())
                    found[e.event_id]=e;following.update(self.hubs(e))
            seen.update(frontier);frontier=sorted(following-seen)
        return tuple(found.values())
    def external_ref(self,eid):
        from .models import ExternalRefProof
        if not any(e.event_id==eid for e in self.current()):return None
        target=self.rows[eid]["external_ref_span_id"]
        row=self.db.execute("""SELECT full_text,source_domain FROM v2_raw_spans WHERE role=? AND turn_id=? AND source_domain IN ('external_web','tool_output')
                               AND auth_status='allowed' AND created_at<=?""",(self.role,target,self.r)).fetchone()
        if not row:return None
        from .stage_manager import check_compliance
        if self._raw_masked(target,row[0],source_domain=row[1]) or not check_compliance(row[0],self.raw_rules()):return None
        for d in self.governance:
            if d["target_turn_id"]==target and d["action_type"] in ("TOMBSTONE_DELETE","DISABLE","CORRECTION"):return None
            if any(silent_matches(d,e,self.v,self.session,self.can_reopen(d),self.audience) for e in self.turns.get(target,())):return None
        return ExternalRefProof(eid,target,row[0],row[1])
    def _zoom_spans(self, events, column):
        ids = sorted({e.turn_id for e in events if e.quote and (row := self.rows.get(e.event_id))
                      and row["turn_id"] == e.turn_id and row["stance"] == "literal"
                      and row["epistemic"] in ("asserted","uncertain") and self._status(row) == "open"
                      and e.valid_from <= self.v and (e.valid_to is None or self.v < e.valid_to)
                      and not self.hidden.get(e.turn_id) and not self.contested.get(e.turn_id)})
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        return dict(self.db.execute(f"""SELECT s.turn_id,{column} FROM v2_raw_spans s
            WHERE s.role=? AND s.turn_id IN ({marks}) AND s.created_at<=?
            AND s.auth_status='allowed' AND s.source_domain='personal' AND NOT EXISTS
            (SELECT 1 FROM v2_bitemporal_events x WHERE x.role=s.role AND x.turn_id=s.turn_id AND x.contract_version!=2)
            ORDER BY s.turn_id""", (self.role, *ids, self.r)))

    def zoom_candidates(self, events):
        sizes = self._zoom_spans(events, "length(s.full_text)")
        return [e for e in events if e.turn_id in sizes and
                (e.ambiguity_note == "context_needed" or sizes[e.turn_id] > len(e.quote) + 12)]

    def zoom_contexts(self, events, *, keyed=False):
        sources = self._zoom_spans(events, "s.full_text")
        # An adjacent annotation has its own disclosure contract. Do not quote it as
        # context for another atom, even when both are selected with different labels.
        fragments = {}
        selected = defaultdict(set)
        for e in events:
            selected[e.turn_id].add(e.event_id)
        from .stage_manager import check_compliance
        for turn, source in sources.items():
            if self._raw_masked(turn,source):continue
            # When one turn supplies multiple lines, only unannotated neighboring
            # sentences can safely be attached to any of those lines.
            sole = next(iter(selected[turn])) if len(selected[turn]) == 1 else None
            blocked = [r for r in self.turns[turn] if r["event_id"] != sole]
            safe = []
            from .span_recall import sentence_spans
            whole=SpanCandidate(turn,"",source,0,"user","personal")
            for sentence in sentence_spans(whole):
                if not check_compliance(sentence.text,self.raw_rules()):
                    continue
                if not any(r["char_start"] < sentence.start+len(sentence.text) and sentence.start < r["char_end"]
                           for r in blocked):
                    safe.append(sentence.text)
            fragments[turn] = "\n".join(safe)
        if keyed:
            return fragments
        return tuple(dict.fromkeys(s for s in fragments.values() if s))
