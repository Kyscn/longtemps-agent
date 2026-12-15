"""Whole-turn disclosure and source-bound references inside a single read transaction."""
from dataclasses import dataclass
from hashlib import sha256
import re
from .audience_privacy import without_audience_requests
from .governance import active_silent_scopes, audience_rule, rule, silent_matches
from .lexicon import capture_allowed, forbidden_terms, scope

_REFERENCE = re.compile(r"^(?:嗯[，, ]*)?(?:那|我|就|要|还是|选|用|按|照|挑|定|取|第|好[，, ]){0,7}(?:前一个|后一个|前者|后者|第[一二三两\d]个|那个|这个|它|后列的那样|前列的那样)(?:来|办|吧|就好|好了|那样)?[。！.! ]*$",re.I)
_STATE_SURFACE = re.compile(r"^(?:我(?:的)?|如今|现在|目前|先前|以前|原先|最近|原来|原本)*"
                            r"(?P<topic>[\u3400-\u9fff]{2,18}?)(?:现在|目前|原本|后来)?"
                            r"(?P<link>改成|改为|改用|换成|换用|本来是|原先是|是|都用|常用)(?P<value>.+)")
_RESIDENCE_SURFACE = re.compile(r"^(?:工作日|上班日|周末|平日|假日)?(?:我|现在|最近|后来|原来|以前)*"
                                r"(?P<link>搬到|搬去|住在|住)(?P<value>[\u3400-\u9fff]{2,10})[。！.]?$")
def dependent(text):
    return bool(_REFERENCE.fullmatch(text.strip()))

def bind_previous(db,role,span):
    if span.source_domain!="personal" or span.speaker!="user" or not dependent(span.full_text):
        return
    parent=db.execute("""SELECT turn_id,speaker,auth_status,created_at FROM v2_raw_spans
        WHERE role=? AND session_id=? AND turn_id!=? AND created_at<=? AND source_domain='personal'
        ORDER BY created_at DESC,rowid DESC LIMIT 1""",(role,span.session_id,span.turn_id,span.created_at)).fetchone()
    if parent and parent["speaker"]=="assistant" and parent["auth_status"]=="allowed":
        erased=db.execute("""SELECT 1 FROM v2_sovereignty_log WHERE role=? AND action_type='TOMBSTONE_DELETE'
            AND created_at BETWEEN ? AND ? LIMIT 1""",(role,parent["created_at"],span.created_at)).fetchone()
        if not erased:
            db.execute("INSERT INTO confirmations(role,key,source_turn) VALUES(?,?,?)",
                       (role,binding_key(span.turn_id),parent["turn_id"]))

def binding_key(turn):
    return "ledger.v201.reference:"+sha256(turn.encode()).hexdigest()


def _state_surface(text, declared_scope):
    """A direct, named update can retire an earlier raw-only statement of that field."""
    first = re.split(r"[，,。；;！？!?\n]", text, maxsplit=1)[0].strip()
    if match := _RESIDENCE_SURFACE.fullmatch(first):
        return ("residence.primary", declared_scope), match["link"].startswith("搬")
    if match := _STATE_SURFACE.fullmatch(first):
        topic = match["topic"].rstrip("的")
        # Avoid treating narration and reported speech as a user's state update.
        if not re.search(r"想|如果|打算|听说|网友|别人|朋友|邻居|同事|假如|不确定", topic):
            return (topic, declared_scope), match["link"].startswith(("改","换"))
    return None, False

@dataclass(frozen=True)
class SpanCandidate:
    turn_id:str
    session_id:str
    text:str
    at:int
    speaker:str
    domain:str
    parent:object=None
    start:int=0
    proof:str|None=None

    def sources(self):
        own = self.proof or self.turn_id
        return (self.parent.proof or self.parent.turn_id,own) if self.parent else (own,)

    def passage(self):
        return self.parent.text+"\n"+self.text if self.parent else self.text

class GovernedSpans:
    def raw_rules(self):
        if not hasattr(self, "_raw_rules"):
            scopes=active_silent_scopes(self.db,self.role,self.v,self.r,session_id=self.session,
                                        audit_mode=self.audit,audience_context=self.audience)
            self._raw_rules = [rule(d["scope_rule"]) for d in scopes]+[
                {"forbidden_terms":forbidden_terms(e["quote"])} for e in self.directives]
        return self._raw_rules

    def _raw_candidates(self):
        from .stage_manager import check_compliance
        if hasattr(self,"_permitted_raw"):return self._permitted_raw
        rules=self.raw_rules()
        rows=self.db.execute("""SELECT rowid AS source_order,* FROM v2_raw_spans WHERE role=? AND auth_status='allowed'
            AND created_at<=? AND NOT EXISTS(SELECT 1 FROM v2_bitemporal_events e
                WHERE e.role=v2_raw_spans.role AND e.turn_id=v2_raw_spans.turn_id AND e.contract_version!=2)
            ORDER BY created_at,rowid""",(self.role,min(self.r,self.v)))
        available={}
        self._raw_intervals={}
        self._mixed = {}
        raw_states={}
        current_ids={e.event_id for e in self.current()}
        for row in rows:
            turn=row["turn_id"];content=row["full_text"];speaker=row["speaker"]
            annotations = self.turns.get(turn, ())
            declared = scope(content, row["session_id"])
            if declared.startswith("session:") and row["session_id"] != self.session:continue
            if self.scope and declared not in ("always", self.scope):continue
            if not capture_allowed(content):continue
            key = None
            if speaker=="user" and row["source_domain"]=="personal" and not dependent(content):
                key, updated = _state_surface(content, declared)
                if key and updated and (not annotations or any(e["valid_from"] <= self.v < e["valid_to"] for e in annotations)):
                    # An update still occupies a current field if its value is suppressed.
                    for replaced in raw_states.pop(key, ()):
                        available.pop(replaced, None)
                        self._mixed.pop(replaced, None)
            if self.subject not in (None,"self"):continue
            if self._raw_masked(turn,content,source_domain=row["source_domain"]):continue
            if self.contested.get(turn):continue
            # Explicit disable releases only independently anchored proofs via supported_spans.
            if any(d["action_type"] == "DISABLE" and d["target_turn_id"] == turn
                   and rule(d["scope_rule"]).get("op") != "detach_cue" for d in self.governance):continue
            hidden = self.hidden.get(turn, ())
            if any("char_start" not in e for e in hidden):continue
            blocked = list(hidden)
            for e in annotations:
                if (self._status(e) != "open" or not e["valid_from"] <= self.v < e["valid_to"]
                        or e["subject"] not in ("self", self.subject)
                        or speaker == "user" and not dependent(content) and (
                            e["event_id"] not in current_ids or e["event_id"] in self._context_exclusions.get(turn, ()))):
                    blocked.append(e)
            if blocked:
                if dependent(content):continue
                protected = {e[k] for e in blocked for k in ("quote","value_text","value_key") if e[k]}
                clauses = re.finditer(r"[^，,。.；;！？!?\n]+[，,。.；;！？!?]*", content)
                permitted=[m for m in clauses
                           if not any(e["char_start"] < m.end() and m.start() < e["char_end"] for e in blocked)
                           and not any(term in m[0] for term in protected)]
                ranges=[]
                for match in permitted:
                    if ranges and ranges[-1][1]==match.start():
                        ranges[-1]=(ranges[-1][0],match.end())
                    else:
                        ranges.append(match.span())
                self._raw_intervals[turn]=tuple((a,content[a:b]) for a,b in ranges)
                content = " ".join(m[0] for m in permitted)
                if not content.strip():continue
            if not check_compliance(content,rules):continue
            if row["source_domain"] not in ("personal","external_web"):continue
            if (row["source_domain"]=="external_web") != (speaker=="external"):continue
            if speaker=="user" and forbidden_terms(without_audience_requests(content)):
                continue
            if speaker=="user" and content.rstrip().endswith(("？","?")):
                if (getattr(self, "allow_mixed", False) and not blocked and not annotations
                        and row["source_domain"] == "personal"):
                    self._mixed[turn] = SpanCandidate(turn,row["session_id"],content,row["created_at"],
                                                      speaker,row["source_domain"])
                    if key:
                        raw_states.setdefault(key, []).append(turn)
                continue
            parent=None
            if speaker=="user" and dependent(content):
                link=self.db.execute("SELECT source_turn FROM confirmations WHERE role=? AND key=?",(self.role,binding_key(turn))).fetchone()
                if not link and not any(d["action_type"]=="TOMBSTONE_DELETE" for d in self.governance):
                    # Legacy databases have no stored pair. Inspect original adjacency before
                    # filtering; a hidden intervening turn must never select an earlier proposal.
                    link=self.db.execute("""SELECT turn_id FROM v2_raw_spans WHERE role=? AND session_id=?
                        AND source_domain='personal' AND (created_at,rowid)<(?,?)
                        ORDER BY created_at DESC,rowid DESC LIMIT 1""",
                        (self.role,row["session_id"],row["created_at"],row["source_order"])).fetchone()
                parent=available.get(link[0]) if link else None
                if not parent or parent.speaker!="assistant" or parent.session_id!=row["session_id"]:continue
            if key and not annotations:
                raw_states.setdefault(key, []).append(turn)
            available[turn]=SpanCandidate(turn,row["session_id"],content,row["created_at"],speaker,row["source_domain"],parent)
        self._permitted_raw=available
        return available

    def _raw_masked(self,turn,content,event=None,*,source_domain="personal",legacy_cut=False):
        if self.audience_restricts(turn):return True
        stub=event or dict(turn_id=turn,event_id=None,predicate="",entity_key="",slot_key=None,predicate_class="")
        for d in self.governance:
            # Owner-only v1 projections read DISABLE at their historical recorded cut.
            if legacy_cut and self.audience == "private" and d["action_type"] == "DISABLE" and d["created_at"] > self.r:
                continue
            cfg=rule(d["scope_rule"])
            if cfg.get("op")=="entity_block":
                from .entity_control import token
                folded=content.casefold()
                if any(token(folded[i:i+n]) in cfg["keys"] for n in cfg["lengths"]
                       for i in range(len(folded)-n+1)):return True
            if cfg.get("op") in ("detach_cue","turn_privacy","paragraph_boundary","audience_unseal"):continue
            direct=d["target_turn_id"]==turn and d["target_event_id"] in (None,stub["event_id"])
            if direct and d["action_type"] in ("TOMBSTONE_DELETE","CORRECTION","DISABLE"):return True
            if d["action_type"]!="SILENT_SCOPE":continue
            if audience_rule(cfg) not in (None,self.audience):continue
            if cfg.get("session_id") not in (None,self.session):continue
            if cfg.get("expires_at") is not None and self.v>=cfg["expires_at"]:continue
            reopen = self.can_reopen(d) and not audience_rule(cfg) and cfg.get("allow_self_query") is True
            if (direct and not reopen) or silent_matches(d,stub,self.v,self.session,reopen,self.audience):return True
            if reopen:continue
            if cfg.get("target_topic") and cfg["target_topic"] in content:return True
            if cfg.get("entity_key") and cfg["entity_key"] in content:return True
        return False

    def literal_segments(self,span):
        """Recover the original offsets after any transaction-local clause redactions."""
        from dataclasses import replace
        source=self._raw_candidates().get(span.turn_id)
        if source is None:
            return ()
        intervals=self._raw_intervals.get(span.turn_id)
        if intervals is None:
            return (source,)
        return tuple(replace(source,start=a,text=text) for a,text in intervals)

    def authorized_spans(self):
        return tuple(s for s in self._raw_candidates().values() if s.speaker=="user")

    def mixed_statements(self):
        """Separate view. Never admitted to the shared candidates, tails or index."""
        from .span_recall import sentence_spans
        from .evidence_unit import literal_sentence
        self._raw_candidates()
        for span in self._mixed.values():
            for part in sentence_spans(span):
                if part.text.endswith(("？", "?")):
                    break
                if (part.text.endswith(("。",".","！","!","；",";")) and literal_sentence(part.text)
                        and not re.search(r"哪里|谁|什么|哪儿|是不是|是否|[吗么呢][。！]", part.text)):
                    yield part

    def authorized_assistant_spans(self):
        from .claims import ReadPurpose
        from .span_recall import sentence_spans, unreliable_personal
        if self.purpose != ReadPurpose.ASSISTANT or self.request_locked:
            return ()
        return tuple(sentence for s in self._raw_candidates().values()
                     if s.speaker == "assistant" and s.domain == "personal"
                     and not self._context_exclusions.get(s.turn_id)
                     for part in self.literal_segments(s) for sentence in sentence_spans(part)
                     if not unreliable_personal(sentence.text) and not forbidden_terms(sentence.text))

    def authorized_external_spans(self):
        return tuple(s for s in self._raw_candidates().values() if s.domain=="external_web")

    def recent_context(self,max_turns=4,byte_budget=300,max_age=None):
        recent=[]
        for s in reversed(tuple(self._raw_candidates().values())):
            if len(recent)>=max_turns:break
            if s.session_id!=self.session or s.domain!="personal":continue
            if max_age is not None and self.v - s.at > max_age:continue
            if s.parent:continue  # The proof pair must be consumed together via recall.
            if len(s.text.encode())>byte_budget:break
            recent.append(dict(role=s.speaker,content=s.text,turn_id=s.turn_id))
            byte_budget-=len(s.text.encode())
        return recent[::-1]
