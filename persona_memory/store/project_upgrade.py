"""Plan a provenance-only upgrade of legacy rows from verified DSH session headers."""
from collections import defaultdict
import json

from persona_memory.provenance import project_fields


def plan(db, role, bindings):
    # Read only current source metadata until there is a verified match. Archived bodies
    # stay inside the store and are never returned through the migration RPC.
    rows = db.execute("""
        SELECT h.collection,h.key,h.revision,
          CASE WHEN h.collection='memories' THEN json_extract(v.value,'$.source.session_id')
               ELSE json_extract(v.value,'$.session_id') END AS session_id,
          CASE WHEN h.collection='memories' THEN json_extract(v.value,'$.source.project_id')
               ELSE json_extract(v.value,'$.project_id') END AS project_id,
          json_extract(v.value,'$.source_contexts') AS additional
        FROM heads h JOIN versions v USING(role,collection,key,revision)
        WHERE h.role=? AND h.retired=0 AND h.collection IN ('turns','evidence','memories')
          AND coalesce(json_extract(v.value,'$.status'),'current')='current'
          AND coalesce(json_extract(v.value,'$.origin'),'main')='main'
    """,(role,))
    missing = defaultdict(set)
    known = defaultdict(set)
    for col, key, revision, session, project, additional in rows:
        locations = [(session,project)]
        if additional:
            locations.extend((s.get("session_id"),s.get("project_id")) for s in json.loads(additional))
        for sid,project_id in locations:
            if not sid:
                continue
            if project_id:
                known[sid].add(project_fields(project_id)["project_id"])
            else:
                missing[sid].add((col,key,revision))
    matched = {sid:location for sid,location in bindings.items() if sid in missing and
               not known[sid].difference({location["project_id"]})}
    targets = sorted({target for session in matched for target in missing[session]})
    changes = []
    exports = []
    for col,key,revision in targets:
        stored = db.execute("SELECT value FROM versions WHERE role=? AND collection=? AND key=? AND revision=?",
                            (role,col,key,revision)).fetchone()
        obj = json.loads(stored[0])
        locations = [obj] if col != "memories" else [obj.get("source"), *obj.get("source_contexts", ())]
        for loc in locations:
            if isinstance(loc, dict) and not loc.get("project_id") and loc.get("session_id") in matched:
                loc.update(matched[loc["session_id"]])
        changes.append({"collection":col,"key":key,"operation":"upsert","value":obj})
        if col in ("turns","memories"):
            exports.append({"object_kind":"turn" if col == "turns" else "memory","object_id":key})
    return sorted(missing.keys()-matched.keys()), changes, exports
