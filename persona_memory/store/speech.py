"""Only source times, public active assertions and unattributed activity counts leave this boundary."""
import json

from persona_memory.retrieval.material import supported_passage
from datetime import timezone
from .common import timestamp
from .index import apply_validity, memory_terms


def index_speech_refs(db, role, memory, *, with_keys=True):
    # Remember historical associations even after revocation, correction or archival.
    # Otherwise a hidden item would reappear as an apparently unclassified public turn.
    refs = {ref for field, ref in memory_terms(memory, None) if field == "source"}
    refs.update(r for r in memory.get("source_refs", ()) if isinstance(r, str) and r)
    if memory.get("last_confirmation_ref"):
        refs.add(memory["last_confirmation_ref"])
    refs.update(a["user_event_ref"] for a in memory.get("action_history", ())
                if isinstance(a, dict) and a.get("user_event_ref"))
    db.executemany("INSERT OR IGNORE INTO memory_speech_refs VALUES (?,?)", ((role, ref) for ref in refs))
    if with_keys:
        db.executemany("INSERT OR IGNORE INTO memory_source_keys VALUES (?,?,?)",
                       ((role, ref, memory["memory_id"]) for ref in refs))


def speech_events(db, ctx, start, end, *, exclude_ref, same_project, topic, muted=()):
    role = ctx["role_id"]
    window_filter = "AND julianday(json_extract(v.value,'$.at')) BETWEEN julianday(?,'-1 second') AND julianday(?,'+1 second')"
    # Compare instants in UTC, never the date prefix of a stored offset timestamp.
    args = [bound.astimezone(timezone.utc).isoformat() for bound in (start,end)] if start else []
    if start is None:
        # A time-of-speaking lookup names a subject rather than a date. Find refs
        # only through current active assertions; never enumerate the whole transcript.
        if not topic:
            return []
        window_filter = """AND v.key IN (
             SELECT t.term FROM active_terms t JOIN active_docs d USING(role,key)
              WHERE t.role=? AND t.field='source' AND (
                    instr(lower(json_extract(d.value,'$.body')),lower(?))>0 OR EXISTS (
                      SELECT 1 FROM active_terms clue WHERE clue.role=t.role AND clue.key=t.key
                         AND clue.field IN ('subject','value','entity') AND instr(lower(clue.term),lower(?))>0)))"""
        args = [role,topic,topic]
    rows = db.execute("""
        SELECT h.key AS ref, h.revision, json_extract(v.value,'$.at') AS at, x.session,
               coalesce(x.project_id,json_extract(v.value,'$.project_id')) AS project_id,
               coalesce(x.project_name,json_extract(v.value,'$.project_name')) AS project_name,
               linked.ref IS NOT NULL AS linked
          FROM versions v JOIN heads h USING (role,collection,key,revision)
          JOIN host_events x ON x.role=h.role AND x.session=json_extract(v.value,'$.session_id')
               AND x.turn_id=json_extract(v.value,'$.turn_id') AND x.origin='main'
               AND x.state='finished' AND x.event_ref=h.key
          LEFT JOIN memory_speech_refs linked ON linked.role=h.role AND linked.ref=h.key
         WHERE v.role=? AND v.collection='evidence' AND h.retired=0 AND h.key<>?
               AND json_extract(v.value,'$.origin')='main' AND json_extract(v.value,'$.speaker')='user'
               AND json_extract(v.value,'$.user_id')=?
               AND coalesce(json_extract(v.value,'$.status'),'current')='current'
    """ + window_filter, (role, exclude_ref, ctx["user_id"], *args))
    events = []
    for row in rows:
        when = timestamp(row["at"])
        if row["ref"] in muted or (start and not start <= when < end) or when > timestamp(ctx["at"]):
            continue
        if same_project and (not ctx.get("project_id") or row["project_id"] != ctx["project_id"]):
            continue
        summaries = []
        user_sentences = {}
        if row["linked"]:
            associated = db.execute("""
                SELECT d.value FROM active_terms t JOIN active_docs d USING(role,key)
                 WHERE t.role=? AND t.field='source' AND t.term=?
            """, (role, row["ref"]))
            live = [m for (raw,) in associated if apply_validity(m := json.loads(raw), ctx["at"])
                    and not m.get("user_record") and m["memory_id"] not in muted and not m.get("attachment_hidden")
                    and not muted.intersection(m.get("evidence_refs",()))
                    and (not m.get("attachment") or m["attachment"].get("source_user")==ctx["user_id"])]
            if not live:
                continue
            # Only now open this user's single authorized source. A single linked
            # turn does not establish that every sentence in a model summary was said.
            witness = db.execute("""
                SELECT json_extract(value,'$.text') FROM versions
                 WHERE role=? AND collection='evidence' AND key=? AND revision=?
            """,(role,row["ref"],row["revision"])).fetchone()[0]
            if isinstance(witness,str) and witness:
                sources = {row["ref"]:witness}
                for memory in live:
                    if memory.get("attachment"):
                        continue
                    detail, original = supported_passage(memory, sources, topic)
                    if detail:
                        summaries.append(detail)
                    if original is not None:
                        user_sentences[detail] = original
        events.append({"ref":row["ref"],"at":when, "session_id":row["session"], "project_id":row["project_id"],
                       "project_name":row["project_name"], "summaries":summaries, "user_sentences":user_sentences})
    return events
