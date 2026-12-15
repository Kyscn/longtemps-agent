"""Query-local ranking for authorized facts. No inventory or model I/O here."""
from collections import Counter, defaultdict
from hashlib import sha256
import math
import re
from unicodedata import normalize

from persona_memory.store.ledger_index import span_id
from .hybrid_recall import (_days, _query_dates, _tokens, _named, _INTENTS, _LABELS,
                            OPERATING_POINT)
from .recall_request import requested_fields
from .span_recall import _field_hits, _FIELD_PROOFS


def normalized(s):
    return normalize("NFKC", s).casefold().strip()


def intervals(group):
    for s in group.spans:
        for p in (s.parent, s) if s.parent else (s,):
            yield (p.turn_id, p.start, p.start+len(p.text), p.speaker, p.domain, p.text)
    for e in group.events:
        if e.quote and not any(s.turn_id == e.turn_id and s.start <= e.char_start and
                               e.char_end <= s.start+len(s.text) for s in group.spans):
            yield (e.turn_id, e.char_start, e.char_end, "assistant" if e.claim_kind == "assistant_utterance" else "user", "personal", e.quote)


def merged_weight(query, hits, weights):
    """Only the strongest bigram of a contiguous matched run gets a vote."""
    total = sum(weights[t] for t in sorted(hits) if t.isascii())
    remaining = hits.copy()
    for block in re.findall(r"[\u3400-\u9fff]+", query):
        peak = 0.
        for j in range(len(block)-1):
            token = block[j:j+2]
            if token not in hits:
                total += peak
                peak = 0.
            elif token in remaining:
                peak = max(peak, weights[token])
                remaining.remove(token)
        total += peak
    return total


def tie_ranks(scores):
    previous = None
    for rank, i in enumerate(sorted(scores, key=scores.get, reverse=True), 1):
        if scores[i] != previous:
            tied = rank
            previous = scores[i]
        yield i, tied


def cue_matches(frame, query, groups):
    projection = defaultdict(set)
    for i,group in enumerate(groups):
        for event in group.events:
            for key in frame.searchable_cues(event):
                projection[key].add(i)
    matches = set()
    q = normalized(query)
    for (_,key), indices in projection.items():
        pattern = re.escape(key)
        if len(key)<=3 or key.isascii():
            pattern = r"(?<!\w)" + pattern + r"(?!\w)"
        if re.search(pattern,q):
            matches.update(indices)
    return matches


def contextual_order(frame, query, groups, order, trace):
    """Cue-only ablation keeps the W2 nominations and never creates evidence."""
    matches = cue_matches(frame,query,groups).intersection(order)
    trace["channels"]["context"] = dict(count=len(matches),
        ids=[list(groups[i].sources()) for i in order if i in matches])
    if matches:
        scores = {tuple(x["ids"]):x["score"] for x in trace["rrf_top"]}
        def adjusted(i):
            return scores.get(groups[i].sources(),0.) * (1.35 if i in matches else 1.)
        order = sorted(order,key=adjusted,reverse=True)
        trace["ranking"] = [list(groups[i].sources()) for i in order]
    return order


def _literal_channels(frame, query, groups, topic, slot, sources):
    dates = _query_dates(query)
    words = _tokens(query)
    intents = {k for k,p in _INTENTS.items() if re.search(p,query,re.I)}
    fields = requested_fields(query) & _FIELD_PROOFS.keys()
    # Full authorized intersection also nominates unindexed literals and rare terms
    # below the FTS top 24. Never combine a BM25 magnitude with overlap counts.
    documents = {s: _tokens(s[-1]) for group in sources for s in group}
    df = Counter(term for doc in documents.values() for term in doc & words)
    weights = {t: math.log((1+len(documents))/(1+df[t])) for t in words}
    peak = max((weights[t] for t in df), default=0.)
    weights = {t: (w/peak if peak else 1.) for t,w in weights.items()}
    content, structure, context = {}, {}, {}
    for i, g in enumerate(groups):
        tokens = set().union(*(documents[s] for s in sources[i]))
        hits = words & tokens
        if hits:
            strength = merged_weight(query, hits, weights)
            content[i] = max(.08, strength/(.5+strength))
        # Date is a single feature across raw and projected evidence. Match a
        # full year exactly and keep the event and recording axes separate.
        occurred = _query_dates(g.passage())
        recorded = set()
        for e in g.events:
            event, record = _days(e)
            if event:
                occurred.add(event)
            if record:
                recorded.add(record)
        def matches(days):
            return any(d in dates or d[5:] in dates for d in days if d)
        facets = [1. if matches(occurred) else .75 if matches(recorded) else 0.]
        if topic or slot:
            facets.append(float(bool(g.events)))
        if g.mode not in _LABELS and any(e.predicate_class in intents for e in g.events):
            facets.append(.8)
        metadata = _tokens(" ".join(e.value_text+" "+e.predicate for e in g.events))
        # A matching value already in the literal has spent its vote.
        if (words & metadata) - hits or (not hits and any(_named(query,e) for e in g.events)):
            facets.append(.65)
        if (hits or max(facets)) and _field_hits(fields, g.passage()):
            facets.append(.5)
        if max(facets):
            structure[i] = max(facets)
        if g.mode in ("qa_pair", "anaphora_pair"):
            context[i] = 1.
    if frame.retrieval_policy.governed_cues:
        for i in cue_matches(frame,query,groups):
            context[i] = 1.
    return content, structure, context


def _focus_queries(query, demands, embedder):
    from persona_memory.retrieval.local_embedding import LedgerEncoder
    from .recall_request import _FOCUS_SLOT, _field_surface
    names = dict.fromkeys(name for name, _ in demands)
    if not names or not isinstance(embedder, LedgerEncoder):
        return {name:name for name in names}
    labels = re.compile("|".join(map(re.escape, sorted(names, key=len, reverse=True))))
    context = query[:labels.search(query).start()] if labels.search(query) else ""
    slots = list(_FOCUS_SLOT.finditer(_field_surface(query)))
    queries = {}
    for name in names:
        fields = {key for owner,key in demands if owner==name}
        prompts = dict.fromkeys(query[m.start():m.end()] for m in slots if m.lastgroup in fields)
        queries[name] = context + name + " " + " ".join(prompts)
    return queries


def rank(frame, query, groups, embedder, topic, slot, *, trace, **options):
    plan = frame.vector_plan
    normalized_query = normalized(query)
    sources = tuple(tuple(dict.fromkeys(intervals(g))) for g in groups)
    key = (plan.epoch, normalized_query, topic, slot, frame.retrieval_policy,
           tuple((g.mode, g.sources(), s, g.unit.source_intervals if g.unit else ()) for g,s in zip(groups,sources)))
    if key not in plan.channels:
        plan.channels[key] = _literal_channels(frame, normalized_query, groups, topic, slot, sources)
    content, structure, context = plan.channels[key]
    indexed = dict(frame.index_db.execute("SELECT span_id,text_hash FROM indexed_spans WHERE role=?", (frame.role,)))
    by_span = defaultdict(list)
    indexed_spans = {}
    for i, group in enumerate(groups):
        for span in group.spans:
            sid = span_id(span)
            if not span.parent and indexed.get(sid) == sha256(span.text.encode()).hexdigest():
                by_span[sid].append(i)
                indexed_spans[sid]=span
    demands = getattr(frame,"focus_demands",())
    focus = _focus_queries(query, demands, embedder)
    probes = tuple(dict.fromkeys([query,*focus.values()]))
    vectors, q = frame.index.vectors(frame, list(by_span), embedder, probes if demands else query, trace)
    semantic = {}
    if demands:
        from .relations import bound_fields, semantic_fields
        frame.focus_semantic_bindings={}
        needed={key for _,key in demands}
        indices={name:probes.index(prompt) for name,prompt in focus.items()}
    if q is not None:
        for sid, vec in vectors.items():
            cosine = sum(a*b for a,b in zip(q[0] if demands else q,vec))
            if demands:
                span=indexed_spans[sid]
                if span.speaker=="user" and span.domain=="personal" and _field_hits(needed,span.text):
                    votes={name:sum(a*b for a,b in zip(q[j],vec)) for name,j in indices.items()}
                    extra=semantic_fields(span.text,demands,votes)
                    if extra:
                        frame.focus_semantic_bindings[span.turn_id,span.start,span.text]=frozenset(extra)
                    for name,_ in bound_fields(span.text,demands)|extra:
                        if name in votes and votes[name]>=OPERATING_POINT.cosine_floor:
                            for i in by_span[sid]:
                                semantic[i]=max(semantic.get(i,0.),min(1.,votes[name]))
            if cosine >= OPERATING_POINT.cosine_floor:
                for i in by_span[sid]:
                    semantic[i] = max(semantic.get(i,0.), min(1.,cosine))
    # Diagnostic samples are truncated. Keep the actual votes on this read only.
    frame.semantic_votes = frozenset(groups[i].sources() for i in semantic)
    supported = content.keys() | structure.keys() | semantic.keys()
    context = {i:v for i,v in context.items() if i in supported}
    scores = defaultdict(float)
    active = 0.
    for channel, values, weight in (("content",content,1.), ("structure",structure,.55),
                                    ("semantic",semantic,.85), ("context",context,.35)):
        if values:
            active += weight
        ranks = list(tie_ranks(values))
        trace["channels"][channel] = dict(count=len(values), ids=[list(groups[i].sources()) for i,_ in ranks[:24]])
        for i,r in ranks:
            scores[i] += weight * values[i] * 21/(20+r)
    trace["channels"]["vector"] = trace["channels"]["semantic"]
    if not options.get("multi"):
        from .relations import relation_scores
        for i, bonus in relation_scores(query,groups,scores):
            scores[i] *= bonus
    order = sorted(scores, key=lambda i: (-scores[i], groups[i].sources(), sources[i]))
    trace["ranking"] = [list(groups[i].sources()) for i in order]
    trace["rrf_top"] = [dict(ids=list(groups[i].sources()), rrf=scores[i]/active,
                             score=scores[i]/active) for i in order[:24]]
    return order, trace["retrieval_status"] == "DEGRADED_LEXICAL"
