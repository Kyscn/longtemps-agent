"""WAL-backed atomic writes, role-local consent tickets, and cold-restore replay."""
from contextlib import contextmanager
from persona_memory.store.index_coordination import retry_busy
from persona_memory.store.ledger_index import auth_epoch
from dataclasses import replace
import time

from persona_memory.store.api import Store
from .models import SovereigntyDecision
from .queries import LedgerQueries
from . import governance as gov
from .claims import ClaimInput, Evidence
from .lexicon import capture_allowed, forbidden_terms
from .writer import write_span


def _integers(*values):
    if any(type(v) is not int or not -(2**63) <= v < 2**63 for v in values):
        raise ValueError("expected signed 64-bit integer clocks or versions")


def _version(db, role):
    return db.execute("SELECT COALESCE(MAX(permission_version),0) FROM v2_sovereignty_log WHERE role=?",
                      (role,)).fetchone()[0]


def _deleted(db, role, turn):
    return db.execute("""SELECT 1 FROM v2_sovereignty_log WHERE role=? AND target_turn_id=?
                         AND action_type='TOMBSTONE_DELETE' LIMIT 1""", (role, turn)).fetchone()


def _reject(db, role, turn, event, ticket, reason):
    db.execute("""INSERT INTO v2_commit_rejects(role,turn_id,event_id,ticket_version,reason,rejected_at)
                  VALUES(?,?,?,?,?,?) ON CONFLICT(role,turn_id,event_id,ticket_version,reason) DO NOTHING""",
               (role, turn, event, ticket, reason, int(time.time())))
    return False


def _advance(db, role, count, at):
    db.execute("""INSERT INTO v2_watermarks(role,committed_seq,updated_at) VALUES(?,?,?)
                  ON CONFLICT(role) DO UPDATE SET committed_seq=committed_seq+excluded.committed_seq,
                  updated_at=max(updated_at,excluded.updated_at)""", (role, count, at))


def _decision(db, role, action, turn, created_at, op_id, event, scope, reason, source_version=0, *, physical=False):
    _integers(created_at, source_version)
    if not (role and turn and op_id):
        raise ValueError("role, turn and decision operation are required")
    payload = dict(role=role, action_type=action, target_turn_id=turn, created_at=created_at,
                   op_id=op_id, target_event_id=event, scope_rule=scope, reason_text=reason)
    previous = db.execute("SELECT * FROM v2_sovereignty_log WHERE role=? AND op_id=?", (role, op_id)).fetchone()
    if action == "TOMBSTONE_DELETE":
        from .audience_privacy import erasure_scope
        payload["scope_rule"] = erasure_scope(db, role, turn, scope, previous)
    if previous:
        if any(previous[k] != v for k, v in payload.items()):
            raise ValueError("decision operation reused with different input")
        return SovereigntyDecision(**payload, permission_version=previous["permission_version"])
    version = max(_version(db, role) + 1, source_version)
    db.execute("""INSERT INTO v2_sovereignty_log
        (role,action_type,target_turn_id,created_at,op_id,target_event_id,scope_rule,reason_text,permission_version)
        VALUES(:role,:action_type,:target_turn_id,:created_at,:op_id,:target_event_id,:scope_rule,:reason_text,
               :permission_version)""", {**payload, "permission_version": version})
    if action == "TOMBSTONE_DELETE":
        from ..store.source_erasure import erase, pending
        from hashlib import sha256
        ids=erase(db,role,turn)
        db.execute("DELETE FROM v2_raw_spans WHERE role=? AND turn_id=?", (role, turn))
        key=sha256(op_id.encode()).hexdigest()
        pending(db,role,"erase:"+key,key,ids,{"logical_ticket":not ids and not physical})
    return SovereigntyDecision(**payload, permission_version=version)


def _commit(db, role, turn, event, ticket):
    identity = (role, turn, event)
    if _deleted(db, role, turn):
        return _reject(db, *identity, ticket, "tombstoned")
    contract=db.execute("SELECT contract_version FROM v2_bitemporal_events WHERE role=? AND turn_id=? AND event_id=?",identity).fetchone()
    for decision in gov.decisions(db,role):
        if ((decision["action_type"] in ("DISABLE","CORRECTION") or gov.rule(decision["scope_rule"]).get("op")=="entity_turn") and (decision["permission_version"]>ticket or contract and contract[0]>=2)
                and gov.targeting(decision,turn,event) and gov.rule(decision["scope_rule"]).get("op")!="detach_cue"):
            return _reject(db,*identity,ticket,decision["action_type"])
    pending = db.execute("""SELECT ticket_version FROM v2_pending_commits
                            WHERE role=? AND turn_id=? AND event_id=?""", identity).fetchone()
    if pending is None:
        prior = db.execute("""SELECT created_version FROM v2_bitemporal_events
                              WHERE role=? AND turn_id=? AND event_id=?""", identity).fetchone()
        if prior and prior[0] == ticket:
            return True
        return _reject(db, *identity, ticket, "unknown work")
    if pending[0] != ticket:
        return _reject(db, *identity, ticket, "ticket mismatch")
    db.execute("DELETE FROM v2_pending_commits WHERE role=? AND turn_id=? AND event_id=?", identity)
    _advance(db, role, 1, int(time.time()))
    return True


class LedgerStore(LedgerQueries):
    def __init__(self, path, clock=None):
        self.clock = clock
        self._owned = True
        self.store = Store(path)
        self.store._db.execute("PRAGMA secure_delete=ON")

    @contextmanager
    def _transaction(self, write=False, **options):
        # Borrowed RPC writers already run inside the outer authority transaction.
        if not write or getattr(self.store,"borrowed_transaction",False):
            with self.store._transaction(write,**options) as db:
                yield db
            return
        index=self.ledger_index
        with index.send_gate.hold():
            with self.store._transaction(True,short=True,**options) as db:
                if index._observe:
                    first=db.execute("SELECT coalesce(max(decision_id),0) FROM v2_sovereignty_log").fetchone()[0]
                else:
                    first=None
                yield db
                notices=[] if first is None else list(db.execute(
                    "SELECT role,target_turn_id,permission_version FROM v2_sovereignty_log WHERE decision_id>?",(first,)))
        for role,turn,version in notices:
            index.observe("H7",role=role,turn_id=turn,permission_version=version,
                          main_in_transaction=False,side_in_transaction=False)

    @property
    def ledger_index(self):
        return self.store.ledger_index

    def sync_index(self, role, embedder=None, model_space=None, batch_size=32):
        if type(batch_size) is not int or batch_size < 1:
            raise ValueError("invalid batch size")
        from .index_pipeline import sync
        return sync(self,role,embedder,model_space,batch_size)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self._owned:self.store.close()

    @classmethod
    def from_store(cls,store,clock=None):
        instance=cls.__new__(cls)
        instance.store,instance.clock,instance._owned=store,clock,False
        return instance

    @staticmethod
    def validate_external_span(span):
        if span.source_domain not in ("external_web","tool_output") or span.speaker!="external":
            raise ValueError("invalid external source")

    def ingest_external_span(self,role,span,*,op_id=None,audience_context=None,local_judgment="ok",paragraph_boundary=False):
        self.validate_external_span(span)
        return self.ingest_span(role,replace(span,op_id=span.op_id if op_id is None else op_id),
            audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)

    @retry_busy
    def forget_entity(self,role,entity_key,*,mode="tombstone",created_at,op_id,aliases=(),reason_text=None):
        from .entity_control import forget
        with self._transaction(True) as db:
            before=auth_epoch(db,role)
            result=forget(self,db,role,entity_key,aliases,mode,created_at,op_id,reason_text)
            self.ledger_index.prune(db,role,before)
        if mode=="tombstone" and not getattr(self.store,"borrowed_transaction",False):
            from ..store.source_erasure import finish_entity
            finish_entity(self.store, role, op_id)
        return result

    def _time(self, fallback):
        stamp=self.clock() if self.clock else fallback
        _integers(stamp)
        return stamp

    @staticmethod
    def _validate_atom(span,e):
        _integers(e.valid_from,e.valid_to,e.recorded_from)
        if not (type(e.char_start) is int and type(e.char_end) is int
                and 0<=e.char_start<e.char_end<=len(span.full_text) and e.quote.strip()
                and e.quote==span.full_text[e.char_start:e.char_end]):
            raise ValueError("invalid evidence slice")

    def _ingest(self,db,role,span,events,effects,enqueue,*,preserve_created_at=False,paragraph_boundary=False,audience_context=None,local_judgment="ok"):
        _integers(span.created_at)
        if not (role and span.turn_id and span.session_id and span.op_id):raise ValueError("missing span identity")
        from .entity_control import blocked
        if blocked(db,role,span,events):return ()
        if span.source_domain!="personal" and any(isinstance(e,ClaimInput) and e.claim_kind!="assistant_utterance" for e in events):
            raise ValueError("external personal claim")
        version=_version(db,role)
        if _deleted(db,role,span.turn_id):
            _reject(db,role,span.turn_id,"",version,"tombstoned ingest")
            return ()
        before=auth_epoch(db,role)
        result=write_span(self,db,role,span,events,effects,enqueue,version,_reject,_advance,preserve_created_at=preserve_created_at,
                          paragraph_boundary=paragraph_boundary,audience_context=audience_context,local_judgment=local_judgment)
        self.ledger_index.retain_after_ingest(db,role,before)
        return result

    @retry_busy
    def ingest_span(self, role, span, events=(), mood_effects=(), enqueue_async=True, *, paragraph_boundary=False,audience_context=None,local_judgment="ok"):
        from .audience_privacy import check_boundary
        check_boundary(paragraph_boundary)
        if span.speaker=="user" and not capture_allowed(span.full_text):return ()
        with self._transaction(True) as db:
            return self._ingest(db,role,span,tuple(events),tuple(mood_effects),enqueue_async,paragraph_boundary=paragraph_boundary,audience_context=audience_context,local_judgment=local_judgment)

    @staticmethod
    def _append_privacy_marker(db,role,span,at,op,scope):
        return _decision(db,role,"SILENT_SCOPE",span.turn_id,at,op,None,gov.encoded(scope),None).permission_version

    def _govern(self,db,role,action,turn,at,op,event,scope,reason,*,physical=False,defer=False):
        old=db.execute("SELECT created_at FROM v2_sovereignty_log WHERE role=? AND op_id=?",(role,op)).fetchone()
        clocked=self.clock or db.execute("SELECT 1 FROM v2_watermarks WHERE role=? AND last_recorded IS NOT NULL",(role,)).fetchone()
        if clocked:at=old[0] if old else gov.next_clock(db,role,self._time(at))
        before=None if defer else auth_epoch(db,role)
        try:
            result=_decision(db,role,action,turn,at,op,event,gov.encoded(scope),reason,physical=physical)
        except Exception as error:
            try:
                self.ledger_index.invalidate(role)
            except Exception as cleanup:
                error.add_note("sidecar invalidation failed: "+type(cleanup).__name__)
            raise
        if not defer:
            isolated=action=="DISABLE" and event is None and scope in (None,{},'{}')
            self.ledger_index.prune(db,role,before,isolated_turn=turn if isolated else None)
        return result

    @retry_busy
    def record_decision(self, role, action_type, target_turn_id, created_at, *, op_id, target_event_id=None,
                        scope_rule=None, reason_text=None):
        if gov.rule(scope_rule).get("op") in (*gov.INTERNAL_PRIVACY,"revoke") or op_id.startswith(("privacy:","paragraph:")):
            raise ValueError("reserved internal decision")
        if "erased_paragraph" in gov.rule(scope_rule):raise ValueError("reserved erasure metadata")
        with self._transaction(True) as db:
            cfg=gov.rule(scope_rule)
            if action_type=="SILENT_SCOPE" and cfg.get("v")==2 and not cfg.get("op") and "forbidden_terms" not in cfg:
                prior=db.execute("SELECT scope_rule FROM v2_sovereignty_log WHERE role=? AND op_id=?",(role,op_id)).fetchone()
                raw=db.execute("""SELECT full_text FROM v2_raw_spans WHERE role=? AND turn_id=? AND
                               auth_status='allowed' AND source_domain='personal' AND speaker='user'""",(role,target_turn_id)).fetchone()
                terms=gov.rule(prior[0]).get("forbidden_terms",[]) if prior else (forbidden_terms(raw[0]) if raw else ())
                scope_rule={**cfg,"forbidden_terms":list(terms)}
            decision=self._govern(db,role,action_type,target_turn_id,created_at,op_id,target_event_id,scope_rule,reason_text)
        if action_type=="TOMBSTONE_DELETE" and not getattr(self.store,"borrowed_transaction",False):
            from ..store.source_erasure import finish
            from hashlib import sha256
            finish(self.store,role,"erase:"+sha256(op_id.encode()).hexdigest())
        return decision

    @retry_busy
    def revoke_decision(self,role,target_decision_id,created_at,*,op_id,reason_text=None):
        with self._transaction(True) as db:
            d=db.execute("SELECT * FROM v2_sovereignty_log WHERE role=? AND decision_id=?",(role,target_decision_id)).fetchone()
            if not d or d["action_type"]=="TOMBSTONE_DELETE" or gov.rule(d["scope_rule"]).get("op") in (*gov.INTERNAL_PRIVACY,"revoke"):
                raise ValueError("decision cannot be revoked")
            return self._govern(db,role,d["action_type"],d["target_turn_id"],created_at,op_id,d["target_event_id"],
                                {"v":2,"op":"revoke","decision":target_decision_id},reason_text)

    @retry_busy
    def record_correction(self,role,span,replacement,target_event_id,*,op_id,audience_context=None,local_judgment="ok",paragraph_boundary=False):
        if span.speaker!="user" or span.source_domain!="personal" or span.auth_status!="allowed" or not capture_allowed(span.full_text):
            return ()
        with self._transaction(True) as db:
            target=db.execute("SELECT turn_id,subject FROM v2_bitemporal_events WHERE role=? AND event_id=?",(role,target_event_id)).fetchone()
            atom=replace(replacement,update_intent="correct",evidence=(Evidence(target_event_id,"corrects"),))
            ids=self._ingest(db,role,span,(atom,),(),True,audience_context=audience_context,local_judgment=local_judgment,paragraph_boundary=paragraph_boundary)
            eligible=ids and db.execute("""SELECT 1 FROM v2_bitemporal_events WHERE role=? AND event_id=?
                AND epistemic='asserted' AND stance='literal' AND polarity!='hedge' AND claim_kind='user_assertion'""",
                (role,ids[0])).fetchone()
            if eligible and target and target["subject"]==replacement.subject:
                self._govern(db,role,"CORRECTION",target[0],span.created_at,op_id,target_event_id,
                             {"v":2,"source_turn_id":span.turn_id},None)
            return ids

    def governance_log(self,role):
        with self._transaction() as db:
            return tuple(dict(r) for r in db.execute("SELECT * FROM v2_sovereignty_log WHERE role=? ORDER BY permission_version",(role,)))

    def replay_governance_after_restore(self,role,governance_log):
        from .entity_control import closure,resolve_block,token
        ids={}
        log=sorted(governance_log,key=lambda d:d["permission_version"])
        with self._transaction(True) as db:
            self.ledger_index.invalidate(role)
            # Resolve cold-only dependents before tombstones can remove their evidence edges.
            cold_targets={}
            for d in log:
                cfg=gov.rule(d["scope_rule"])
                if cfg.get("op")=="entity_block":
                    cold_targets[d["op_id"]]=resolve_block(db,role,cfg["keys"],cfg["lengths"])
            for d in log:
                if d["role"]!=role:raise ValueError("cross-role governance replay")
                scope=d["scope_rule"];cfg=gov.rule(scope)
                if d["decision_id"] in ids:raise ValueError("duplicate restore identity")
                if "erased_paragraph" in cfg:
                    marker=cfg["erased_paragraph"]
                    required={"session","at","seq","restricted","boundary"}
                    if (d["action_type"]!="TOMBSTONE_DELETE" or not isinstance(marker,dict)
                            or not required<=marker.keys() or marker.keys()-required-{"anchors","opening"}
                            or not isinstance(marker["session"],str) or not marker["session"]
                            or any(type(marker[k]) is not int for k in ("at","seq"))
                            or any(type(marker[k]) is not bool for k in ("restricted","boundary"))
                            or "opening" in marker and type(marker["opening"]) is not bool
                            or not isinstance(marker.get("anchors",[]),list)
                            or any(not isinstance(k,str) or len(k)!=64 for k in marker.get("anchors",[]))):
                        raise ValueError("invalid erasure marker")
                if cfg.get("op") in gov.INTERNAL_PRIVACY:
                    if d["action_type"]!="SILENT_SCOPE" or d["target_event_id"] is not None or d["reason_text"] is not None:
                        raise ValueError("invalid privacy marker")
                    from hashlib import sha256
                    source=db.execute("SELECT op_id,speaker,created_at FROM v2_raw_spans WHERE role=? AND turn_id=?",
                                      (role,d["target_turn_id"])).fetchone()
                    if cfg.get("v")!=2:
                        raise ValueError("invalid marker version")
                    if cfg["op"]=="turn_privacy":
                        causes=cfg.get("causes")
                        legacy = "sticky" in cfg
                        allowed = {"opening","audience","judgment","inherited" if legacy else "derived"}
                        if (set(cfg) != ({"v","op","restricted","causes"} | ({"sticky"} if legacy else set()))
                                or cfg.get("restricted") is not True or legacy and cfg["sticky"] is not True
                                or not isinstance(causes,list) or not causes or not all(isinstance(x,str) for x in causes)
                                or causes!=sorted(set(causes)) or set(causes)-allowed
                                or source and d["op_id"]!="privacy:"+sha256(source[0].encode()).hexdigest()):
                            raise ValueError("invalid restriction")
                    elif (set(cfg)!={"v","op"} or not d["op_id"].startswith("paragraph:")
                          or source and (source[1]!="user" or d["op_id"]!="paragraph:"+source[0]
                                         or d["created_at"]!=source[2])):
                        raise ValueError("invalid paragraph boundary")
                    elif not source and not any(x["target_turn_id"]==d["target_turn_id"] and
                            x["action_type"]=="TOMBSTONE_DELETE" for x in log):
                        raise ValueError("orphan paragraph boundary")
                if cfg.get("op")=="audience_unseal":
                    if (d["action_type"]!="SILENT_SCOPE" or d["target_event_id"] is not None or
                            cfg.get("v")!=2 or cfg.get("audience_context") not in ("private","bystander_present")
                            or set(cfg)-{"v","op","audience_context","expires_at"}
                            or "expires_at" in cfg and type(cfg["expires_at"]) is not int):
                        raise ValueError("invalid audience grant")
                if cfg.get("op")=="revoke":
                    target=ids.get(cfg["decision"])
                    ref=db.execute("SELECT action_type,scope_rule FROM v2_sovereignty_log WHERE role=? AND decision_id=?",(role,target)).fetchone()
                    if not ref or gov.rule(ref[1]).get("op") in (*gov.INTERNAL_PRIVACY,"revoke") or ref[0]!=d["action_type"] or ref[0]=="TOMBSTONE_DELETE":raise ValueError("invalid revocation reference")
                    scope=gov.encoded({**cfg,"decision":target})
                _decision(db,role,d["action_type"],d["target_turn_id"],d["created_at"],d["op_id"],d["target_event_id"],
                          scope,d["reason_text"],d["permission_version"])
                ids[d["decision_id"]]=db.execute("SELECT decision_id FROM v2_sovereignty_log WHERE role=? AND op_id=?",
                                                (role,d["op_id"])).fetchone()[0]
            for entry in gov.decisions(db,role):
                rule=gov.rule(entry["scope_rule"])
                if rule.get("op")!="entity_block":continue
                turns,_,_,_=closure(db,role,rule["keys"])
                if entry["op_id"] in cold_targets:
                    extra,events,keys,lengths=cold_targets[entry["op_id"]]
                    turns.update(extra)
                    if keys.difference(rule["keys"]) or events.difference(rule["events"]):
                        # Persist aliases/dependency IDs found only on this recovered branch.
                        expanded={**rule,"keys":sorted(keys.union(rule["keys"])),"lengths":sorted(lengths),
                                  "events":sorted(events.union(rule["events"])),"turn_count":len(turns)}
                        extra_op=entry["op_id"]+":restore:"+token(gov.encoded(expanded))
                        self._govern(db,role,"SILENT_SCOPE","entity:"+token(extra_op),entry["created_at"],
                                     extra_op,None,expanded,None)
                mode=rule["mode"]
                for turn in sorted(turns):
                    action={"tombstone":"TOMBSTONE_DELETE","disable":"DISABLE","silent":"SILENT_SCOPE"}[mode]
                    operation=entry["op_id"]+":turn:"+token(turn)
                    if not db.execute("SELECT 1 FROM v2_sovereignty_log WHERE role=? AND op_id=?",(role,operation)).fetchone():
                        self._govern(db,role,action,turn,entry["created_at"],operation,None,
                                     None if mode=="tombstone" else {"v":2,"op":"entity_turn"},None)
            if ids:
                at=db.execute("SELECT max(created_at) FROM v2_sovereignty_log WHERE role=?",(role,)).fetchone()[0]
                db.execute("""INSERT INTO v2_watermarks(role,committed_seq,updated_at,last_recorded) VALUES(?,0,?,?)
                              ON CONFLICT(role) DO UPDATE SET last_recorded=max(coalesce(last_recorded,excluded.last_recorded),excluded.last_recorded)""",(role,at,at))
    @retry_busy
    def commit_pending(self, role, turn_id, event_id, ticket_version):
        _integers(ticket_version)
        with self._transaction(True) as db:
            return _commit(db, role, turn_id, event_id, ticket_version)

    @retry_busy
    def drain_pending(self, role):
        with self._transaction(True) as db:
            rows = db.execute("""SELECT p.turn_id,p.event_id,p.ticket_version FROM v2_pending_commits p
                WHERE p.role=?
                ORDER BY p.enqueued_at,p.turn_id,p.event_id""", (role,)).fetchall()
            return sum(_commit(db, role, *row) for row in rows)

    def committed_seq(self, role):
        with self._transaction() as db:
            row = db.execute("SELECT committed_seq FROM v2_watermarks WHERE role=?", (role,)).fetchone()
            return row[0] if row else 0

    def tombstones(self, role):
        with self._transaction() as db:
            rows = db.execute("""SELECT role,action_type,target_turn_id,created_at,op_id,permission_version,
                target_event_id,scope_rule,reason_text FROM v2_sovereignty_log
                WHERE role=? AND action_type='TOMBSTONE_DELETE' ORDER BY permission_version""", (role,))
            return tuple(SovereigntyDecision(**dict(row)) for row in rows)

    def replay_tombstones_after_restore(self, role, tombstone_log):
        with self._transaction(True) as db:
            self.ledger_index.invalidate(role)
            decisions = (SovereigntyDecision(**d) if isinstance(d, dict) else d for d in tombstone_log)
            for d in sorted(decisions, key=lambda d: d.permission_version):
                if d.role != role or d.action_type != "TOMBSTONE_DELETE":
                    raise ValueError("restore requires same-role tombstones")
                _decision(db, role, d.action_type, d.target_turn_id, d.created_at, d.op_id, d.target_event_id,
                          d.scope_rule, d.reason_text, d.permission_version)
