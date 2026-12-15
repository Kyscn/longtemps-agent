"""ReadFrame snapshot, source-bound retrieval and shared occurrence view."""
from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
from types import SimpleNamespace
from time import perf_counter, sleep
import math

from persona_memory.store.ledger_index import auth_epoch, span_id
from . import inventory_core as core
from .inventory_core import InventoryQuery, reliable_quantity
from .inventory_solver import CompletenessCertificate, DimensionProjector, LifecycleReducer
from .inventory_pack import deliver, deliver_places, deliver_compound, deliver_witness
from .inventory_grammar import InventorySpec, projections
from .inventory_identity import Places, authorized, ConsolidationCoverageProof, SharedEvidence, authorized_inventory
from .inventory_solver import solve_tasks
from .inventory_identity import Literal, witness_candidates, retrieval_candidates
from .index_pipeline import PlanReady
from persona_memory.store.index_coordination import retry_busy
from .queries import local_date
from .stage_manager import check_compliance


def _inventory_raw(frame, rules, rows=None):
    from .hybrid_recall import Group
    from .extractor import clauses, clause_tone
    for row in authorized(frame,rules) if rows is None else rows:
        sentence = row.span
        events = frame.turns.get(sentence.turn_id, ())
        def covered(start, end):
            return any(e["char_start"]<=start and end<=e["char_end"] for e in events)

        if not any(e["char_start"] < sentence.start+len(sentence.text) and
                   sentence.start < e["char_end"] for e in events):
            if check_compliance(sentence.text, rules):
                yield Group((), "raw", spans=(sentence,))
            continue
        for a, b, text in clauses(sentence.text):
            if (not covered(sentence.start+a, sentence.start+b)
                    and not clause_tone(sentence.text,a,b) and check_compliance(text,rules)):
                yield Group((), "raw", spans=(replace(sentence,start=sentence.start+a,text=text),))



@dataclass(frozen=True)
class CompletedOccurrenceView:
    span: object
    text: str
    target_day: object
    instance: str
    alias: str
    activity: str
    subject: str = "self"
    status: str = "done"
    declared_count: bool = False


@dataclass(frozen=True)
class InventoryJob:
    sources: tuple
    query: InventoryQuery
    policy: core.InventoryPolicy
    allow_reference: bool
    budget: int
    en: bool
    rules: tuple
    embedder: object
    calendar: bool = False
    spec: InventorySpec | None = None
    coverage: ConsolidationCoverageProof | None = None
    literals: tuple = ()
    ceiling: int = 0
    tasks: tuple = ()
    witness_rows: tuple = ()
    retrieval_rows: tuple = ()

    def scan(self, gate=None):
        from .span_recall import sentence_spans
        size = self.policy.page_size
        pool = []
        for start in range(0,len(self.sources),size):
            if gate and gate.owner is not None:
                # sqlite3 releases the GIL on each row. A CPU-bound scan can otherwise
                # starve an in-process writer even with both transactions released.
                until = perf_counter()+.25
                while gate.owner is not None and perf_counter()<until:
                    sleep(.001)
            for span,event in self.sources[start:start+size]:
                for sentence in sentence_spans(span):
                    pool.extend(core.observe(sentence,event))
        return pool

    @retry_busy
    def vectors(self, pool, requested, plan, trace, *, warm_only=False):
        """Resolve only exact authorized source intervals. Unknown is never a cosine."""
        ledger, role = plan.ledger,plan.role
        hashes = {span_id(pool[i].span):sha256(pool[i].line.encode()).hexdigest() for i in requested}
        states = {sid:"INELIGIBLE" for sid in hashes}
        query = None
        vectors = {}
        for _ in range(2):
            try:
                with ledger._transaction() as db:
                    if auth_epoch(db,role)!=plan.epoch:
                        return None
                    with plan.index.connection(write=False) as conn:
                        eligible = set()
                        for sid,digest,epoch,space,dims,ve,vh,length in conn.execute("""
                            SELECT s.span_id,s.text_hash,s.auth_epoch,v.model_space,v.dims,
                                   v.auth_epoch,v.text_hash,length(v.norm_vec_blob)
                            FROM indexed_spans s LEFT JOIN span_vectors v
                            ON s.role=v.role AND s.span_id=v.span_id AND v.model_space=?
                            WHERE s.role=? AND s.restricted_audience=0""",(plan.space,role)):
                            if sid not in hashes:
                                continue
                            if digest!=hashes[sid] or epoch!=plan.epoch or space and (ve!=epoch or vh!=digest):
                                states[sid]="STALE"
                            elif plan.invalid or space and (not dims or dims<1 or length!=dims*8):
                                states[sid]="MODEL_MISMATCH"
                            else:
                                states[sid]="MISSING"
                                if space or not warm_only:
                                    eligible.add(sid)
                        frame = SimpleNamespace(db=db,index_db=conn)
                        vectors,query = plan.resolve(frame,[s for s in hashes if s in eligible],
                                                     self.embedder,self.query.text,trace)
                break
            except PlanReady:
                # Both connections have closed their transactions before encoding.
                plan.compute()
        scores = {}
        for i in requested:
            sid = span_id(pool[i].span)
            if states[sid]!="MISSING":
                continue
            v = vectors.get(sid)
            if plan.invalid:
                states[sid]="MODEL_MISMATCH"
            elif plan.provider!="HEALTHY" and self.embedder:
                states[sid]="FAILED"
            elif query is not None and v is not None and len(query)==len(v):
                cosine = sum(x*y for x,y in zip(query,v))
                if math.isfinite(cosine):
                    states[sid]="AVAILABLE"
                    scores[i]=cosine
                else:
                    states[sid]="FAILED"
        if any(s!="AVAILABLE" for s in states.values()) and (plan.online or self.embedder):
            trace["inventory_vector_incomplete"]=True
        trace["inventory_vector_states"]=dict(Counter(states.values()))
        trace["query_texts"]=len(plan.prefix)
        return scores

    def uncovered(self, spans):
        intervals = {}
        for span in spans:
            intervals.setdefault(span.turn_id, []).append((span.start,span.start+len(span.text)))
        for row in self.witness_rows:
            if row.partial and not any(
                    a < row.span.start+len(row.line) and row.span.start < b
                    for a,b in intervals.get(row.span.turn_id,())):
                return True
        return False

    def finalize_inventory(self, cue, info, plan, trace):
        original=self._legacy_witness(cue,info,plan,trace)
        if original is not cue or not plan or not self.embedder or self.calendar or self.budget<=0:
            return original
        box=cue.inventory
        if (cue.mode!="SURFACED_WITH_PROOF" or not box or box.get("state")!="Unresolved"
                or box.get("count")!=0 or box.get("members") or cue.proof_ids
                or box.get("clipped") or info.get("verified_proof_ids") or info.get("reported_totals")
                or info.get("verified_state") in ("ExactCount","LowerBound","CONFLICT")
                or any(task.get("claims") or task.get("status")=="CONFLICT"
                       for task in info.get("tasks",()))
                or info.get("certificate",{}).get("lifecycle_complete") is False):
            return cue
        rows=self.retrieval_rows
        if not rows:
            return cue
        from .hybrid_recall import OPERATING_POINT
        requested=range(len(rows))
        scores=self.vectors(rows,requested,plan,trace,warm_only=True)
        if scores is None:
            return None
        info["retrieval"]=[dict(source=row.span.turn_id,cosine=scores.get(i),
                                binding=row.lexical,fact=row.structured) for i,row in enumerate(rows)]
        accepted=[rows[i] for i in sorted(scores,key=scores.get,reverse=True)
                  if scores[i]>=OPERATING_POINT.cosine_floor and rows[i].structured and rows[i].lexical]
        if not accepted:
            return cue
        return deliver_witness(accepted,self,info,cue)

    def _legacy_witness(self, cue, info, plan, trace):
        rows=self.witness_rows
        if (self.calendar or self.budget<=0 or not rows or cue.mode!="SURFACED_WITH_PROOF"
                or not cue.inventory or cue.inventory.get("count")):
            return cue
        if cue.proof_ids and not (info.get("resolution")=="WITNESS_ONLY" and
                                  not info.get("reported_totals") and not info.get("verified_proof_ids")):
            # Preserve every exact projection. A status-only answer may
            # otherwise eclipse the other, uncountable half of a request.
            tasks=cue.inventory.get("compound",{}).get("tasks",())
            if (not any(r.strong and r.partial for r in rows)
                    or not any(r.strong and r.cancelled for r in rows)
                    or not tasks or any(c["kind"]!="EVENT_STATUS" for task in tasks for c in task["claims"])
                    or not set(cue.proof_ids)<=set(k for r in rows if r.strong for k in r.span.sources())):
                return cue
        scores={}
        if plan and self.embedder and len(rows)>1 and any(not r.strong and r.semantic for r in rows):
            # Optional similarity cannot affect the completeness certificate
            # or cause passage encoding. Reuse the plan's sole query batch.
            scores=self.vectors(rows,range(len(rows)),plan,trace,warm_only=True)
            if scores is None:
                return None
        floor=min(scores.values(),default=0)
        contrast=len(scores)>1 and max(scores.values())-floor>=.08
        accepted=[]
        for i,row in enumerate(rows):
            score=scores.get(i,0)
            if row.strong or (row.semantic and i in scores and contrast and score>=floor+.08 and (
                    row.lexical and score>=.65 or row.structured and not row.cancelled and score>=.85)):
                accepted.append(row)
        if not accepted:
            return cue
        accepted.sort(key=lambda row:(not row.strong,not row.lexical,-row.span.at,row.span.start))
        return deliver_witness(accepted,self,info,cue)

    def places(self,trace,plan):
        facts=Places(self.spec)
        rows=self.literals
        members=facts.classify(rows)
        requested=[i for i,row in enumerate(rows) if row.span.turn_id in facts.relevant]
        if plan and requested and (self.embedder or plan.online):
            if self.vectors(rows,requested,plan,trace) is None:
                return None
        cert=CompletenessCertificate(authorization_complete=self.coverage.closed,
            scan_complete=self.coverage.complete(facts.relevant),
            classification_complete=not facts.uncertain and not self.uncovered(rows[i].span for i in members),
            reference_complete=not facts.ambiguous,
            identity_complete=not facts.ambiguous,lifecycle_complete=not facts.conflict,
            temporal_complete=not facts.unknown_time,semantic_complete=not trace.get("inventory_vector_incomplete"))
        info=trace["inventory"]=dict(dimension="places",pool=len(rows),
                unresolved=sorted(facts.uncertain),authorized_scan=[r.span.turn_id for r in rows],
                authorized_member_candidates=[rows[i].span.turn_id for i in members])
        return self.finalize_inventory(deliver_places(rows,members,cert,self,info),info,plan,trace)

    def evaluate(self, trace, plan=None, *, view=False):
        if self.tasks and not (view or self.calendar):
            evidence=SharedEvidence(self.literals,self.tasks)
            info=dict(dimension=self.query.dimension,pool=len(self.literals),
                      authorized_scan=list(dict.fromkeys(r.span.turn_id for r in self.literals)))
            # Literal slots need no semantic nomination. No per-operation
            # database or encoder reads are permitted during projection.
            results=solve_tasks(evidence,self.tasks,self.coverage,exclude=self.query.exclude,
                                witness_rows=self.witness_rows)
            trace["inventory"]=info
            # The solver needs comparable bounds. The renderer only needs a label.
            def public_result(result):
                interval = result.task.window
                if interval and interval[0] == core.date.min:
                    label = ("截至"+str(interval[1]),)
                elif interval == core._INVALID_WINDOW:
                    label = ("日期未确认",)
                else:
                    return result
                return replace(result,task=replace(result.task,window=label))
            results = [public_result(r) for r in results]
            return self.finalize_inventory(deliver_compound(results,self,info),info,plan,trace)
        if self.spec and self.spec.open_places and not (view or self.calendar):
            return self.places(trace,plan)
        q,policy = self.query,self.policy
        t0 = perf_counter()
        pool = self.scan(plan.index.send_gate if plan else None)
        if q.spoken and q.window:
            pool = [replace(row,frame=replace(row.frame,time=local_date(row.span.at))) for row in pool]
        cap = None if policy.full_scan else policy.page_size
        truncated = cap is not None and len(pool)>cap
        pool = pool[:cap]
        decisions = [core.decide(q,r,policy) for r in pool]
        # A relative destination needs one prior owner-bound place in the same
        # authorized session. Keep the pronoun and the antecedent as separate proofs.
        antecedents = {}
        if self.allow_reference and q.target.canonical_id:
            places = {}
            for i in sorted(range(len(pool)),key=lambda j:(pool[j].span.at,pool[j].span.start)):
                row = pool[i]
                if "visit" not in row.family or row.state!="completed":
                    continue
                session = places.setdefault(row.span.session_id,{})
                if row.concrete_object in ("那里","那儿","这里","这儿"):
                    if q.target.canonical_id in session:
                        if len(session)==1 and row.day:
                            decisions[i] = core.YES
                            antecedents[row.source] = session[q.target.canonical_id]
                        else:
                            decisions[i] = core.MembershipDecision("B","ambiguous_reference")
                elif row.concrete_object:
                    session[row.concrete_object] = row
        requested = [i for i,(r,d) in enumerate(zip(pool,decisions))
                     if (d.nominate or d.value=="M+" and r.state=="completed")
                     and (not q.window or r.day and q.window[0]<=r.day<=q.window[1])]
        t1 = perf_counter()
        scores = {}
        if plan and requested and not self.calendar and (self.embedder or plan.online):
            scores = self.vectors(pool,requested,plan,trace)
            if scores is None:
                return None
        t2 = perf_counter()
        floor = min(scores.values(),default=None)
        for i,score in scores.items():
            if decisions[i].nominate:
                decisions[i]=core.decide(q,pool[i],policy,score,floor)
        direct = {i for i,d in enumerate(decisions) if d.value=="M+"}
        uncertain = [pool[i] for i,d in enumerate(decisions) if d.value=="B" and (
            not q.window or not pool[i].day or q.window[0]<=pool[i].day<=q.window[1])]
        reported = [r for i,r in enumerate(pool) if i in direct and (r.state=="reported" or r.ordinal)
                    and (not q.window or r.day and q.window[0]<=r.day<=q.window[1])]
        reducer = LifecycleReducer()
        instances = reducer.reduce(pool,direct,self.allow_reference)
        projector = DimensionProjector(q,policy)
        members = projector.members(instances)
        projector.antecedents = antecedents
        solved = projector.count(members)
        if view or self.calendar:
            completed = [CompletedOccurrenceView(r.span,r.line,r.day,r.token or r.unit,r.alias,r.frame.predicate,
                                            declared_count=r.ordinal) for r in members if r.state=="completed"]
            if self.calendar:
                from .span_recall import completed_interval
                from .stage_manager import StageCue, EMPTY
                return (completed_interval(completed,self.rules,self.budget) or
                        StageCue("SURFACED_WITH_PROOF",EMPTY if len(EMPTY.encode())<=self.budget else ""))
            return completed
        witnesses = [pool[i] for i,d in enumerate(decisions) if d.reason in (
            "semantic_lead","related_action","ambiguous_reference") and pool[i] in uncertain]
        witnesses.extend(reducer.conflicts)
        witnesses.extend(r for r in reported if r.state=="reported")
        cert = CompletenessCertificate(
            authorization_complete=not self.coverage or self.coverage.closed,
            scan_complete=not truncated and (not self.coverage or self.coverage.complete(
                r.span.turn_id for r,d in zip(pool,decisions) if d.value!="M-")),
            classification_complete=not uncertain and not self.uncovered(pool[i].span for i in direct),
            reference_complete=not reducer.unresolved and not any(d.reason=="ambiguous_reference" for d in decisions),
            identity_complete=solved.bounds[0]==solved.bounds[1],
            lifecycle_complete=not (reducer.conflicts or reducer.orphan),
            temporal_complete=not projector.unknown_dates,
            semantic_complete=not trace.get("inventory_vector_incomplete",False),
            projection_complete=not any(not projector.label(r) for r in members if q.dimension in ("types","places")),
            solver_complete=solved.complete)
        if plan:
            trace["ranking"]=[list(r.span.sources()) for r in members]
        info = dict(dimension=q.dimension,pool=len(pool),scan_cap=cap,scan_truncated=truncated,
                    authorized_scan=[r.span.turn_id for r in pool],
                    authorized_member_candidates=[pool[i].span.turn_id for i in sorted(direct)],
                    unresolved=[r.span.turn_id for r in (*uncertain,*reducer.unresolved,*projector.unknown_dates)],
                    instances=[dict(sources=list(dict.fromkeys(r.span.turn_id for r in x.rows)),state=x.state,
                                    trajectory=[r.state for r in x.rows]) for x in instances],
                    reported_totals=[dict(source=r.span.turn_id,text=r.line) for r in reported],
                    vector_batches=plan.trace["query_embed_calls"] if plan else 0,
                    vector_input_bytes=sum(len(s.encode()) for s in plan.prefix)+sum(len(t.text.encode()) for t in plan.pending) if plan else 0,
                    open_activity_scores={pool[i].span.turn_id:v for i,v in scores.items() if decisions[i].nominate},
                    nominations=[dict(turn_id=pool[i].span.turn_id,cosine=scores.get(i),confirmed=i in direct)
                                 for i in requested],field_coverage=projector.coverage)
        t3 = perf_counter()
        cue = deliver(members,reported,witnesses,projector,cert,self.budget,self.en,self.rules,info)
        if info.get("clipped") and self.ceiling>self.budget:
            cue = deliver(members,reported,witnesses,projector,cert,self.ceiling,self.en,self.rules,info)
        if q.dimension=="revisions" and not members and not witnesses:
            cue = self.schedule_evidence(cue,info)
        trace["inventory"]=info
        trace["inventory_ms"]=dict(scan=(t1-t0)*1000,vector=(t2-t1)*1000,solve=(t3-t2)*1000,
                                   pack=(perf_counter()-t3)*1000)
        return self.finalize_inventory(cue,info,plan,trace)

    def schedule_evidence(self, empty, info):
        from .evidence_pack import pack_complete
        rows = [(s,e) for s,e in self.sources if e and e.modality in ("plan","commitment")
                and any(k in s.text for k in self.query.keywords)]
        if not rows:
            return empty
        cue = pack_complete([f"{local_date(s.at)} · {s.text}" for s,e in rows],
                            [e.event_id for s,e in rows],self.rules,self.budget,"INCOMPLETE_EVIDENCE")
        if not cue:
            return empty
        info.update(delivered_proof_ids=list(cue.proof_ids),fallback_evidence=True,resolution="WITNESS_ONLY")
        return replace(cue,inventory=empty.inventory)


def snapshot(frame,request,groups,budget,en,rules,embedder=None,explicit=False,*,tasks=(),scan_raw=False):
    from .span_recall import _observations
    import re
    query=InventoryQuery.parse(request,local_date(frame.v),explicit)
    spec=InventorySpec.parse(request,query)
    required=bool(re.search(r"整理后|已整理|整理过|整理结果|结构化|整理视图",request.text))
    coverage=ConsolidationCoverageProof.snapshot(frame,required)
    allowed=check_compliance(request.text,rules)
    implicit={r["implicit_topic"] for r in rules if "implicit_topic" in r}
    raw=()
    if allowed and not explicit and (scan_raw or spec.open_places or tasks):
        raw=tuple(row for row in authorized(frame,rules)
                  if not any(e["predicate"] in implicit for e in frame.turns.get(row.span.turn_id,())))
    if scan_raw and not spec.open_places:
        from itertools import chain
        groups=chain(groups,_inventory_raw(frame,rules,raw))
    sources=tuple(_observations(frame,groups))
    # Keep the original grant separate from supplemental status evidence.
    granted=raw
    if tasks and allowed:
        raw=tuple(authorized_inventory(frame,rules,raw))
    literals=raw if tasks or spec.open_places else ()
    # Explicitly scoped groups have already passed both topic and slot
    # checks. Do not widen such a grant to the surrounding turn.
    pool=raw if not explicit else tuple(Literal(s,()) for s,e in sources if e and e.predicate not in implicit)
    candidates=tuple(witness_candidates(pool,request,query,local_date(frame.v),rules)) if allowed and budget else ()
    retrieval=()
    if (allowed and embedder and budget>0 and request.plan and not request.plan.comparing
            and not request.adoption and not frame.restricts_current_utterance(request.text,for_query=True)):
        retrieval=tuple(retrieval_candidates(pool if explicit else granted,request,query,local_date(frame.v),rules))
    return InventoryJob(sources,query,
                        core.DEFAULT_POLICY,frame.audience=="private" and not frame.hidden and not frame.governance,
                        budget,en,tuple(rules),embedder,spec=spec if not explicit else None,coverage=coverage,
                        literals=literals,tasks=tasks,witness_rows=candidates,retrieval_rows=retrieval,
                        ceiling=getattr(frame,"inventory_ceiling",budget))


def inventory_snapshot(frame,request,topic,slot,embedder,budget,en,rules,trace):
    from .hybrid_recall import Group, _groups, auxiliary_groups
    tasks=getattr(frame,"inventory_tasks",None)
    if tasks is None and not (topic or slot):
        tasks=projections(request,local_date(frame.v))
    if tasks:
        job=snapshot(frame,request,(),budget,en,rules,embedder,tasks=tasks)
        return job if getattr(frame,"defer_inventory",False) else job.evaluate(trace if trace is not None else {})
    implicit = {r["implicit_topic"] for r in rules if "implicit_topic" in r}
    groups = []
    for group in (*_groups(frame,False),*auxiliary_groups(frame,request.focused_query,None),
                  *(Group((e,),"negative") for e in frame.inventory_cancellations())):
        if group.mode in ("conflict","assistant") or not check_compliance(group.material(),rules):
            continue
        for e in group.events:
            if e.predicate in implicit or slot and e.slot_key!=slot:
                continue
            if topic and topic not in (e.predicate,e.slot_key,e.entity_key,e.predicate_class):
                continue
            if e.modality in ("occurred","plan","commitment") or e.update_intent=="cancel":
                groups.append(Group((e,),group.mode,spans=tuple(s for s in group.spans if s.proof==e.event_id)))
    allowed = check_compliance(request.text,rules)
    job=snapshot(frame,request,groups,budget,en,rules,embedder if allowed else None,
                 bool(topic or slot),scan_raw=allowed and not topic and not slot)
    return job if getattr(frame,"defer_inventory",False) else job.evaluate(trace if trace is not None else {})


def inventory_cue(frame,request,groups,embedder,budget,en,rules,trace,*,explicit_target=False,fallback=None):
    """Compatibility entry for callers that already hold authorized groups."""
    job = snapshot(frame,request,groups,budget,en,rules,embedder,explicit_target)
    if getattr(frame,"defer_inventory",False):
        return job
    return job.evaluate(trace if trace is not None else {})
