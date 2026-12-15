"""Lifecycle precedes projection. Only certified equality contracts vertices."""
from collections import defaultdict
from dataclasses import dataclass, asdict, replace
from itertools import combinations
import re

from .inventory_core import _REFERENCE


@dataclass(frozen=True)
class CompletenessCertificate:
    authorization_complete: bool = True
    scan_complete: bool = True
    classification_complete: bool = True
    reference_complete: bool = True
    identity_complete: bool = True
    lifecycle_complete: bool = True
    temporal_complete: bool = True
    semantic_complete: bool = True
    projection_complete: bool = True
    solver_complete: bool = True
    delivery_complete: bool = True

    def issue(self, bounds):
        lo, hi = bounds
        if not lo:
            return "Unresolved"
        if lo == hi and all(asdict(self).values()):
            return "ExactCount"
        return "LowerBound"


@dataclass(frozen=True)
class Solution:
    bounds: tuple
    complete: bool = True
    conflict: bool = False


class Equivalence:
    def __init__(self,n):
        self.parent = list(range(n))

    def root(self,i):
        while self.parent[i]!=i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self,i,j):
        self.parent[self.root(i)] = self.root(j)


class IdentityResolver:
    @staticmethod
    def solve(n, equal=(), different=(), limit=10):
        """On the quotient, legal blocks are independent sets of the exclusion graph.
        Its chromatic number is L. Singletons always attain U unless constraints conflict.
        Distinct components of the complement have all cross edges, hence additive L.
        """
        quotient = Equivalence(n)
        root = quotient.root
        for i,j in equal:
            quotient.join(i,j)
        edges = {root(i): set() for i in range(n)}
        for i,j in different:
            a,b = root(i),root(j)
            if a==b:
                return Solution((0,0),False,True)
            edges[a].add(b)
            edges[b].add(a)
        remaining = set(edges)
        lower,complete = 0,True
        while remaining:
            component = {remaining.pop()}
            stack = list(component)
            while stack and remaining:
                near = remaining - edges[stack.pop()]
                component.update(near)
                remaining.difference_update(near)
                stack.extend(near)
            order = sorted(component, key=lambda k:(-len(edges[k]),k))
            clique = set()
            for k in order:
                if clique <= edges[k]:
                    clique.add(k)
            if len(order)>limit:
                lower += len(clique)
                complete = False
                continue
            best = len(order)
            blocks = []

            def search(pos):
                nonlocal best
                if len(blocks)>=best or best==len(clique):
                    return
                if pos==len(order):
                    best = len(blocks)
                    return
                vertex = order[pos]
                for block in blocks:
                    if edges[vertex].isdisjoint(block):
                        block.add(vertex)
                        search(pos+1)
                        block.remove(vertex)
                blocks.append({vertex})
                search(pos+1)
                blocks.pop()

            search(0)
            lower += best
        return Solution((lower,len(edges)),complete)

    @staticmethod
    def different(a,b):
        if a.token and b.token and a.token!=b.token:
            return True
        if a.day and b.day and a.day!=b.day:
            return True
        if a.alias and a.alias==b.alias:
            return False
        if a.again or b.again or a.unit and b.unit and a.unit!=b.unit:
            return True
        if a.session_marker and b.session_marker and a.session_marker!=b.session_marker:
            return True
        if a.family and b.family and a.family.isdisjoint(b.family):
            return True
        return bool(a.concrete_object and b.concrete_object and a.concrete_object!=b.concrete_object)

    @classmethod
    def count(cls, rows, constrained=True):
        # Partition by incompatible concrete objects before materializing pair constraints.
        groups = defaultdict(list)
        mixed = any(r.alias or not r.concrete_object for r in rows)
        for r in rows:
            key = r.concrete_object if not mixed else ""
            if not constrained:
                key = r.alias or (tuple(sorted(r.family)),r.day)
            groups[key].append(r)
        lo = hi = 0
        complete = True
        for group in groups.values():
            n = len(group)
            if n>256 and (len({r.day for r in group if r.day})==n or
                          len({r.token for r in group if r.token})==n):
                lo += n
                hi += n
                continue
            if n>256:
                # No quadratic allocation for an unbounded unresolved bucket.
                lo += max(1,len({r.day for r in group if r.day}),len({r.token for r in group if r.token}))
                hi += n
                complete = False
                continue
            exclude = ((i,j) for i,j in combinations(range(n),2)
                       if cls.different(group[i],group[j]) and (constrained or group[i].day or
                          group[j].day or group[i].token or group[j].token or group[i].unit or group[j].unit))
            solved = cls.solve(n,different=exclude)
            lo += solved.bounds[0]
            hi += solved.bounds[1]
            complete &= solved.complete
        return Solution((lo,hi),complete)


@dataclass(frozen=True)
class Instance:
    rows: tuple
    state: str

    def witness(self):
        return next(r for r in reversed(self.rows) if r.state==self.state)


class LifecycleReducer:
    """Link by explicit credentials, then by uniquely supported transitions."""
    def __init__(self):
        self.unresolved = []
        self.conflicts = []
        self.orphan = False

    def reduce(self, pool, direct, allow_reference=True):
        tracks, keys, seen = [], {}, {}
        quotient = Equivalence(len(pool))
        selected = []
        by_name = defaultdict(list)
        pending = defaultdict(set)
        known = {pool[i].token for i in direct if pool[i].token}
        names = {pool[i].concrete_object for i in direct if pool[i].concrete_object}
        for i in sorted(range(len(pool)),key=lambda i:(pool[i].span.at,pool[i].span.start)):
            r = pool[i]
            if r.state=="reported":
                continue
            if r.source in seen:
                quotient.join(i,seen[r.source])
                continue
            seen[r.source]=i
            name = r.concrete_object
            session = r.span.session_id
            key = ("token",r.token) if r.token else ("unit",r.unit) if r.unit else None
            k = keys.get(key)
            ref = _REFERENCE.search(r.line) and not r.token and not r.repeat
            if i not in direct and r.state=="completed" and not ref:
                if r.token in known:
                    self.unresolved.append(r)
                continue
            if i not in direct and r.token not in known and not (
                    r.state in ("cancelled","rescheduled","planned") and name in names):
                if not ref or not pending[session]:
                    continue
                if not allow_reference or len(pending[session])!=1:
                    self.unresolved.append(r)
                    continue
                k = next(iter(pending[session]))
            if k is None and name and not key and (not r.again or r.repeat):
                siblings = [j for j in by_name[name] if not tracks[j][-1].token and
                            (not r.family or not tracks[j][-1].family or tracks[j][-1].family & r.family)]
                open_plans = [j for j in siblings if tracks[j][-1].state in ("planned","rescheduled")]
                candidates = []
                if r.state!="planned":
                    candidates = [j for j in open_plans if r.state!="completed" or not r.day or
                                  not tracks[j][-1].day or tracks[j][-1].day==r.day]
                if not candidates and r.state in ("completed","cancelled"):
                    candidates = [j for j in siblings if tracks[j][-1].state in ("completed","cancelled")
                                  and (r.repeat or r.day and tracks[j][-1].day==r.day
                                       or r.state!=tracks[j][-1].state and not (r.day and tracks[j][-1].day))
                                  and not IdentityResolver.different(r,tracks[j][-1])
                                  and (r.repeat or r.state!=tracks[j][-1].state or
                                       r.frame.predicate==tracks[j][-1].frame.predicate)]
                if len(candidates)==1:
                    k = candidates[0]
                elif r.repeat or len(candidates)>1 and open_plans:
                    self.unresolved.append(r)
                    continue
            if k is None:
                k = len(tracks)
                tracks.append([])
                if name:
                    by_name[name].append(k)
                if key:
                    keys[key] = k
            if tracks[k]:
                quotient.join(i,seen[tracks[k][0].source])
            tracks[k].append(r)
            selected.append(i)
            if r.state in ("planned","rescheduled"):
                pending[session].add(k)
            else:
                pending[session].discard(k)
        instances = []
        contracted = defaultdict(list)
        for i in selected:
            contracted[quotient.root(i)].append(pool[i])
        for rows in contracted.values():
            states = {r.state for r in rows}
            terminal = states & {"completed","cancelled"}
            conflict = len(terminal)>1 or len({r.day for r in rows if r.day and r.state=="completed"})>1
            conflict |= len({r.concrete_object for r in rows if r.state=="completed" and r.concrete_object})>1
            if conflict:
                self.conflicts.extend(rows)
            if "rescheduled" in states and "planned" not in states:
                self.orphan = True
            state = "conflict" if conflict else next(iter(terminal),rows[-1].state)
            instances.append(Instance(tuple(rows),state))
        return instances


class DimensionProjector:
    def __init__(self, query, policy):
        self.query = query
        self.policy = policy
        self.unknown_dates = []
        self.antecedents = {}
        self.dimension = query.dimension

    def inside(self, row):
        window = self.query.window
        if window and not row.day:
            self.unknown_dates.append(row)
            return False
        return not window or window[0]<=row.day<=window[1]

    def members(self, instances):
        done,cancelled,shifts = [],[],[]
        for instance in instances:
            if instance.state=="conflict":
                continue
            if self.dimension=="revisions":
                prior = None
                for row in instance.rows:
                    if row.state=="rescheduled":
                        dest = row.day or re.sub(r"[\W_]+","",row.line)
                        if dest!=prior and self.inside(row):
                            shifts.append(row)
                        prior = dest
            elif instance.state in ("completed","cancelled") and self.inside(instance.witness()):
                (done if instance.state=="completed" else cancelled).append(instance.witness())
        self.coverage = dict(completed=len(done),cancelled=len(cancelled))
        if self.dimension=="revisions":
            return shifts
        return done+cancelled if self.dimension=="outcomes" else done

    def label(self, r):
        if self.dimension=="types":
            return r.frame.category
        if self.dimension=="places":
            r = self.antecedents.get(r.source,r)
            return r.frame.destination or r.concrete_object
        return ""

    def count(self, members):
        if self.dimension in ("types","places"):
            values = [self.label(r) for r in members]
            known = len(set(filter(None,values)))
            missing = values.count("")
            return Solution((max(known,int(bool(missing))),known+missing))
        if self.dimension=="revisions":
            return Solution((len(members),)*2)
        completed = [r for r in members if r.state=="completed"]
        return IdentityResolver.count(completed,self.policy.constrained)

    def projections(self, members):
        return {state:list(IdentityResolver.count([r for r in members if r.state==state]).bounds)
                for state in ("completed","cancelled")} if self.dimension=="outcomes" else {
                    self.dimension:list(self.count(members).bounds)}


@dataclass(frozen=True)
class Claim:
    kind: str
    value: str
    proof_ids: tuple
    key: str = ""


@dataclass(frozen=True)
class TaskResult:
    task: object
    certificate: CompletenessCertificate
    claims: tuple
    missing: tuple = ()
    state: str = "UNKNOWN"


def resolve_lifecycle(facts):
    """A plan can supply identity, never an outcome or a completed location."""
    tracks=[]
    keys={}
    pending=defaultdict(set)
    for fact in facts:
        index=keys.get(fact.token) if fact.token else None
        if index is None and not fact.token and fact.state!="PLANNED":
            eligible=[j for j in pending[fact.name] if not tracks[j].token and
                      (not fact.action or not tracks[j].action or fact.action==tracks[j].action)]
            if len(eligible)==1:
                index=eligible[0]
        if index is None:
            index=len(tracks)
            tracks.append(fact)
            if fact.token:
                keys[fact.token]=index
        else:
            old=tracks[index]
            pending[old.name].discard(index)
            state=fact.state
            if old.state=="CONFLICT" or (old.state in ("COMPLETED","CANCELLED","EXPLICIT_NON_OCCURRENCE")
                    and old.state!=state and "COMPLETED" in (old.state,state)):
                state="CONFLICT"
            # Only an explicit identifier licenses a cross-turn activity
            # binding. A place shared by two assertions is never sufficient.
            inherited=old.action if fact.token and state!="COMPLETED" else ""
            fact=replace(fact,state=state,planned=old.planned or fact.planned,
                         action=fact.action or inherited,proof=tuple(dict.fromkeys(old.proof+fact.proof)))
            tracks[index]=fact
        if fact.state in ("PLANNED","RESCHEDULED"):
            pending[fact.name].add(index)
    return tuple(tracks)


def solve_tasks(evidence,tasks,coverage,semantic=True,exclude=(),witness_rows=()):
    tracks=resolve_lifecycle(evidence.facts)
    # Conflicting endings for one named subject must also be quarantined
    # in the common visit projection, not just in its own status answer.
    subjects={t.subject for t in tasks if t.subject and t.projection!="STAGE_MAP"}
    endings=defaultdict(set)
    for fact in tracks:
        if fact.name in subjects and not fact.token:
            endings[fact.name].add(fact.state)
    disputed={k for k,v in endings.items() if "COMPLETED" in v and v & {"CANCELLED","EXPLICIT_NON_OCCURRENCE"}}
    results=[]
    for task in tasks:
        claims=[]
        missing=[]
        relevant=set()
        covered=set()
        conflict=unknown_time=ambiguous=False
        state="UNKNOWN"
        def witness(ids):
            relevant.update(evidence.turns[key] for key in ids)

        if task.projection=="STAGE_MAP":
            pairs=defaultdict(dict)
            for key,value,ids in evidence.assignments[task]:
                pairs[key].setdefault(value,ids)
                witness(ids)
            for label in task.stages or pairs:
                values=pairs[label]
                if len(values)!=1:
                    conflict |= len(values)>1
                    missing.append(label)
                    continue
                value,ids=next(iter(values.items()))
                claims.append(Claim("STAGE_MAPPING",value,ids,label))
            state="CONFLICT" if conflict else "VERIFIED" if claims and not missing else "UNKNOWN"
        else:
            matched=[]
            for fact in tracks:
                if task.subject and fact.name!=task.subject or task.action and fact.action!=task.action:
                    continue
                if task.scope and fact.scope!=task.scope:
                    continue
                if task.window:
                    day=fact.spoken_day if task.spoken else fact.day
                    if not day:
                        unknown_time=True
                        continue
                    if not task.window[0]<=day<=task.window[1]:
                        continue
                if fact.state=="CONFLICT" or fact.name in disputed and not fact.token:
                    conflict=True
                    continue
                matched.append(fact)
            if task.operation in ("ENUMERATE","DISTINCT","COUNT") or task.projection=="PLACE":
                places=task.projection=="PLACE"
                members={}
                for fact in matched:
                    if fact.state!="COMPLETED":
                        continue
                    label=fact.place if places else fact.name
                    if not label or any(x and (x in label or label in x) for x in exclude):
                        if not label and task.action:
                            ambiguous=True
                        continue
                    witness(fact.proof)
                    covered.add(fact.interval)
                    key=evidence.aliases.root(label) if places else (label,fact.day,fact.token)
                    if not places and key in members and not fact.token:
                        ambiguous=True
                    if places and key in members and members[key].value!=label:
                        ids=evidence.alias_proofs[key]
                        witness(ids)
                        members[key]=replace(members[key],proof_ids=tuple(dict.fromkeys(members[key].proof_ids+tuple(ids))))
                    else:
                        members.setdefault(key,Claim("MEMBER",label,fact.proof))
                if task.operation=="LOOKUP" and len(members)>1:
                    ambiguous=True
                else:
                    claims.extend(members.values())
                if claims:
                    state="COMPLETED"
            else:
                missed="EXPLICIT_NON_OCCURRENCE" in task.lifecycle
                candidates=[]
                for fact in matched:
                    if missed and fact.state not in ("CANCELLED","EXPLICIT_NON_OCCURRENCE"):
                        continue
                    if missed and "PLANNED" in task.lifecycle and not fact.planned:
                        continue
                    if not task.subject and not task.action and not missed and not set(task.lifecycle)&{fact.state}:
                        continue
                    if task.fields and fact.state!="CANCELLED":
                        continue
                    candidates.append(fact)
                states={(f.name,f.state) for f in candidates}
                if len(states)>1 and missed and not task.subject:
                    # Distinct appointments are not competing answers about one event.
                    for name,status in sorted(states):
                        witnesses=[f for f in candidates if f.name==name]
                        if len({f.state for f in witnesses})!=1:
                            conflict=True
                            continue
                        proof=witnesses[-1].proof
                        witness(proof)
                        claims.append(Claim("EVENT_STATUS",status,proof,name))
                    state="VERIFIED"
                elif len(states)>1:
                    conflict=True
                elif candidates:
                    fact=candidates[-1]
                    state=fact.state
                    witness(fact.proof)
                    claims.append(Claim("EVENT_STATUS",state,fact.proof,fact.name))
                    if state=="CANCELLED":
                        for kind,attr in (("CANCEL_DATE","cancel_date"),("CANCEL_REASON","reason")):
                            value=getattr(fact,attr)
                            if len({getattr(f,attr) for f in candidates})>1:
                                conflict=True
                                value=""
                            if value and (not task.fields or kind in task.fields):
                                claims.append(Claim(kind,value,fact.proof,fact.name))
                            elif kind in task.fields:
                                missing.append(kind)
                else:
                    missing.extend(task.fields)
                    if not task.fields and not (missed and task.subject and any(f.state=="COMPLETED" for f in matched)):
                        missing.append((task.subject or "行程")+"状态")
                if conflict:
                    state="CONFLICT"
                    if not claims and not missing:
                        missing.append((task.subject or "行程")+"状态")
        # The first collection owns the lexical focus used to nominate
        # these candidates. An unrelated status task cannot certify it.
        partial=(task is next((t for t in tasks if t.operation in ("ENUMERATE","DISTINCT","COUNT")),None)
                 and any(row.partial and (row.span.turn_id,row.span.start) not in covered
                         for row in witness_rows))
        cert=CompletenessCertificate(authorization_complete=coverage.closed,
                scan_complete=coverage.complete(relevant),classification_complete=not evidence.uncertain and not partial,
                identity_complete=not ambiguous,lifecycle_complete=not conflict,
                temporal_complete=not unknown_time,semantic_complete=semantic,
                projection_complete=bool(claims) and not missing)
        results.append(TaskResult(task,cert,tuple(claims),tuple(missing),state))
    return results
