"""Separate index families keep ordinary recall independent of archive contents."""
import json
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone

from persona_memory.provenance import project_visible
from .common import require, texts, timestamp


def _source_refs(value, *, linked_events=False):
    source = value.get("source") or {}
    refs = list(value.get("evidence_refs") or []) + [value.get("source_ref")]
    if linked_events:
        refs.extend(value.get("source_refs") or ())
    if isinstance(source, dict):
        if linked_events or not value.get("assistant_record"):
            refs.append(source.get("user_event_ref"))
        refs.append(source.get("ref"))
        if linked_events:
            refs.extend([source.get("turn_ref"), source.get("assistant_event_ref")])
        if source.get("session_id") and source.get("user_event_seq") is not None:
            refs.append(f"{source['session_id']}/{source['user_event_seq']}")
    refs.extend(a.get("evidence") for a in value.get("attributes", []) if isinstance(a, dict))
    # Source references are opaque, case-sensitive identities.
    return (ref for ref in refs if isinstance(ref, str) and ref)


def memory_terms(value, catalog):
    source = value.get("source") or {}
    terms = {("source", ref) for ref in _source_refs(value)}
    terms.update(("tag",tag) for tag in texts(value.get("tags")))
    if value.get("entry_role")=="plan" and value.get("plan_state")=="active":
        terms.add(("plan_state","active"))
    for topic in texts(value.get("topics")) + texts(value.get("applicable_topics")):
        terms.add(("topic", topic))
        for entry in (catalog or {}).get("topics", []):
            aliases = set(texts([entry.get("key")]) + texts(entry.get("aliases")))
            if topic in aliases:
                terms.update(("topic", alias) for alias in aliases)
    entities = value.get("entities") or []
    aliases = value.get("entity_aliases", value.get("aliases", []))
    if isinstance(aliases, dict):
        for key, values in aliases.items():
            terms.update(("entity", term) for term in texts(key) + texts(values))
    else:
        terms.update(("entity", term) for term in texts(aliases))
    for entity in entities:
        if isinstance(entity, dict):
            names = texts([entity.get("name") or entity.get("key")]) + texts(entity.get("aliases"))
        else:
            names = texts([entity])
        terms.update(("entity", term) for term in names)
    for attribute in value.get("attributes", []):
        if not isinstance(attribute, dict):
            continue
        for field in ("key", "value", "subject"):
            terms.update((field, term) for term in texts([attribute.get(field)]))
    terms.update(("cue", cue) for cue in texts(value.get("scene_cues")))
    if value.get("agreement_mode") == "standing":
        terms.add(("rule", "standing"))
    verified = (not value.get("attachment") and isinstance(source, dict) and source.get("origin", "main") == "main" and
                source.get("speaker", "user") == "user" and
                value.get("evidence_mode") not in {"hypothetical", "reported", "inferred"} and
                any(field == "source" for field, _ in terms))
    if verified:
        terms.update(("trusted_entity", term) for field, term in list(terms) if field == "entity")
    return terms


def write_index(db, role, key, value, previous, catalog):
    if previous:
        db.execute("DELETE FROM memory_vectors WHERE role=? AND memory_id=?", (role, key))
        old = "archive" if previous["storage"] == "archived" else "active"
        for table in ("terms", "docs", "fts"):
            db.execute(f"DELETE FROM {old}_{table} WHERE role=? AND key=?", (role, key))
    if value["status"] != "current":
        return
    area = "archive" if value["storage"] == "archived" else "active"
    db.execute(f"INSERT INTO {area}_docs VALUES (?,?,?,?,?,?)",
               (role, key, value["revision"], value.get("event_date"), value["status"],
                json.dumps(value, ensure_ascii=False)))
    db.executemany(f"INSERT INTO {area}_terms VALUES (?,?,?,?)",
                   ((role, field, term, key) for field, term in memory_terms(value, catalog)))
    body=value.get("body","")
    if value.get("canonical_text") or value.get("tags"):
        body=" ".join(filter(None,[body,value.get("canonical_text"),*value.get("tags",[])]))
    db.execute(f"INSERT INTO {area}_fts(role,key,body) VALUES (?,?,?)",
               (role, key, body))


class CandidatePool:
    """One transaction's visibility rules, shared by all literal lookups and quotas."""
    def __init__(self, db, area, role, at, muted=frozenset(), project_speaker=None,user_id="local-user", *, project_id=None):
        self.db, self.area, self.role, self.at = db, area, role, at
        self.user_id = user_id
        self.project_id = project_id
        self.muted = muted
        self.project_speaker = project_speaker
        self.documents = {}

    def permits(self, memory):
        from persona_memory.consolidation.graylist import available
        return (memory.get("role_id") == self.role and memory.get("status") == "current"
                and ("graylist" not in memory or available(memory, self.at))
                and memory.get("storage") == ("active" if self.area == "active" else "archived")
                and project_visible(memory, self.project_id)
                and not memory.get("attachment_hidden")
                and (not memory.get("attachment") or memory["attachment"].get("source_user")==self.user_id)
                and (memory.get("source_user") or (memory.get("source") or {}).get("user_id",self.user_id))==self.user_id
                and memory["memory_id"] not in self.muted
                and (not self.muted or self.muted.isdisjoint(_source_refs(memory, linked_events=True)))
                and apply_validity(memory, self.at))

    def get(self, key):
        if key not in self.documents:
            value = None
            if key not in self.muted:
                raw = self.db.execute(f"SELECT value FROM {self.area}_docs WHERE role=? AND key=? AND status='current'",
                                      (self.role, key)).fetchone()
                if raw:
                    memory = json.loads(raw[0])
                    if memory.get("memory_id") == key and self.permits(memory):
                        value = self.project_speaker(memory) if self.project_speaker else memory
            self.documents[key] = value
        return self.documents[key]


def collect_matches(db, area, role, spec, *, pool):
    matches = defaultdict(set)
    # FTS and term indexes enumerate unranked postings. Check membership before
    # recording any hit or considering an owner; hidden postings cast no votes.
    def include(key, field):
        if pool.get(key) is not None:
            matches[key].add(field)
    if area == "active" and spec.get("named_fact"):
        from persona_memory.retrieval.named_fact import chinese_short_name
        owner, _ = spec["named_fact"]
        for field in ("subject", "entity"):
            if chinese_short_name(owner):
                rows = db.execute("""SELECT key FROM active_terms WHERE role=? AND field=?
                                    AND ((term>=? AND term<?) OR substr(term, -length(?))=?)""",
                                  (role, field, owner, owner + "\U0010ffff", owner, owner))
            elif len(owner) < 3:
                rows = db.execute("SELECT key FROM active_terms WHERE role=? AND field=? AND term=?",
                                  (role, field, owner))
            else:
                rows = db.execute("SELECT key FROM active_terms WHERE role=? AND field=? AND term>=? AND term<?",
                                  (role, field, owner, owner + "\U0010ffff"))
            for key, in rows:
                include(key, "named_fact")
        return matches
    filters = {"topic": texts(spec.get("topics")), "entity": texts(spec.get("entities")),
               "key": texts([spec.get("asked_key")]), "cue": texts(spec.get("scene_cues"))}
    for condition in (*spec.get("must", []), *spec.get("must_not", [])):
        if isinstance(condition, dict):
            for field in ("key", "value", "subject"):
                filters.setdefault(field, []).extend(texts([condition.get(field)]))
    if spec.get("intent") == "standing_rule":
        filters["rule"] = ["standing"]
    for field, terms in filters.items():
        for term in set(terms):
            rows = db.execute(f"SELECT key FROM {area}_terms WHERE role=? AND field=? AND term=?",
                              (role, field, term))
            for row in rows:
                include(row[0], field)
    cues = texts(spec.get("scene_cues")) + texts(spec.get("entities"))
    if "query_text" not in spec or spec.get("quoted_utterance"):
        cues += texts(spec.get("keywords"))
    for cue in set(cues):
        if len(cue) < 3:
            continue
        phrase = '"' + cue.replace('"', '""') + '"'
        found = db.execute(f"SELECT key FROM {area}_fts WHERE {area}_fts MATCH ? AND role=?",
                           (phrase, role))
        for row in found:
            include(row[0], "body")
    window = spec.get("time_window") or {}
    if window.get("from_inclusive") or window.get("to_exclusive"):
        for key in _date_candidates(db,area,role,window):
            include(key, "event_date")
    return matches


def authorized_bm25(pool, spec, user_witness):
    """Build corpus statistics exclusively from visible documents."""
    import sqlite3
    from contextlib import closing
    from persona_memory.retrieval.lexical import terms
    from persona_memory.retrieval.vector import _document_text, embedding_text
    documents = {}
    for key, in pool.db.execute("SELECT key FROM active_docs WHERE role=? AND status='current'", (pool.role,)):
        memory = pool.get(key)
        if (memory and (not spec.get("attachment_only") or memory.get("attachment")) and any(_source_refs(memory, linked_events=True))
                and (user_witness is None or user_witness(memory))):
            documents[key] = memory
    words = spec.get("keywords", [])
    scores = {}
    if documents and words:
        with closing(sqlite3.connect(":memory:")) as idx:
            idx.execute("CREATE VIRTUAL TABLE eligible USING fts5(id UNINDEXED, words)")
            idx.executemany("INSERT INTO eligible VALUES (?,?)", (
                (key, " ".join(terms(embedding_text(memory) if memory.get("canonical_text") or memory.get("tags") else _document_text(memory)))) for key, memory in documents.items()))
            expression = " OR ".join('"'+word.replace('"','""')+'"' for word in words[:128])
            scores = dict(idx.execute("SELECT id,-bm25(eligible) FROM eligible WHERE eligible MATCH ?", (expression,)))
    if pool.muted:
        from .network import muted_adjacent_ids, reaches_lexical_anchor
        anchors = {key for key, value in scores.items() if value > 0}
        guarded = (muted_adjacent_ids(pool.db, pool.role, pool.muted) & documents.keys()) - anchors
        for mid in guarded:
            if not anchors or not reaches_lexical_anchor(pool, mid, anchors):
                del documents[mid]
    return documents, scores


def _date_candidates(db, area, role, window):
    lower = timestamp(window["from_inclusive"]) if window.get("from_inclusive") else None
    upper = timestamp(window["to_exclusive"]) if window.get("to_exclusive") else None
    require(not lower or not upper or lower < upper, "无效日期区间")
    # The date index orders local dates. Widen by the timezone shift before comparing exact instants.
    where, args = ["role=?", "status='current'", "event_date IS NOT NULL"], [role]
    if lower:
        where.append("event_date>=?")
        args.append((lower.astimezone(timezone.utc).date()-timedelta(days=1)).isoformat())
    if upper:
        where.append("event_date<?")
        args.append((upper.astimezone(timezone.utc).date()+timedelta(days=2)).isoformat())
    zone = (lower or upper).tzinfo
    rows = db.execute(f"SELECT key,event_date FROM {area}_docs WHERE " + " AND ".join(where), args)
    for key, value in rows:
        if len(value) == 10:
            day = datetime.combine(date.fromisoformat(value),time.min,zone)
            if (not lower or day+timedelta(days=1) > lower) and (not upper or day < upper):
                yield key
        else:
            moment = timestamp(value)
            if (not lower or moment >= lower) and (not upper or moment < upper):
                yield key


def apply_validity(value, at):
    now = timestamp(at)
    if value.get("first_user_evidence_at"):
        first = timestamp(value["first_user_evidence_at"])
        if now < first:
            return False
        now = now.astimezone(first.tzinfo)
    for field, is_end in (("valid_from", False), ("valid_to", True), ("expires_at", True)):
        bound = value.get(field)
        if not bound:
            continue
        if len(str(bound)) == 10:
            day = date.fromisoformat(bound) + timedelta(days=int(is_end))
            before = now.date() < day
        else:
            before = now < timestamp(bound)
        if is_end != before:
            return False
    return True


def candidate_rows(db, area, role, spec, at, limit, policy, permitted=None, *, context=None, named=None,
                   pool, user_witness=None):
    from persona_memory.provenance import source_scope
    require(type(limit) is int and limit >= 0, "候选数需为非负整数")
    if not limit:
        return []
    hybrid = area == "active" and spec.get("natural_recall") and permitted is None and named is None
    bm25 = {}
    if hybrid:
        documents, bm25 = authorized_bm25(pool, spec, user_witness)
        matches = {key: ({"fts"} if key in bm25 else set()) for key in documents}
    elif named is not None:
        matches = {key: {"named_fact"} for key in named}
    else:
        matches = (collect_matches(db, area, role, spec, pool=pool) if permitted is None else
                   {key: {"authorized_target"} for key in permitted})
    rows = []
    for key, fields in matches.items():
        value = pool.get(key)
        if value is None:
            continue
        if user_witness is not None and not user_witness(value):
            continue
        if value.get("attachment") and not hybrid and permitted is None:
            continue
        resolved = named[key] if named is not None else None
        if policy:
            # Query-time scores precede tier quotas. Cached file-header scores never decide quotas.
            from persona_memory.policy.api import score
            current_score = score(value, policy, at)
        else:
            current_score = value.get("score") or value.get("score_snapshot") or {}
        if current_score.get("current", True):
            row = {"memory": value, "score": current_score, "matched_fields": sorted(fields)}
            if hybrid:
                row["bm25"] = bm25.get(key, 0.0)
            if resolved is not None:
                row["fact_query"] = resolved
            rows.append(row)
    rows.sort(key=lambda row: (-len(row["matched_fields"]), -source_scope(row["memory"], context or {})[1],
                               -float(row["score"].get("raw") or 0),
                               row["memory"]["memory_id"]))
    if hybrid:
        return rows
    if any(r["memory"].get("graylist", {}).get("state") == "yellow" for r in rows):
        rows.sort(key=lambda r: r["memory"].get("graylist", {}).get("state") == "yellow")
    if area == "archive":
        return rows[:limit]
    used, selected = Counter(), []
    for row in rows:
        tier = row["score"].get("tier", "P2")
        if used[tier] < limit:
            selected.append(row)
            used[tier] += 1
    return selected
