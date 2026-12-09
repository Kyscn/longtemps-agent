"""New turn and memory evidence since the last habit review for this role and user."""

import json

def since_habit_review(store, ctx, epoch, *, failed_protocol=None):
    role, user = ctx["role_id"], ctx["user_id"]
    with store._transaction() as db:
        review = db.execute("""
            SELECT MAX(epoch) FROM versions
            WHERE role=? AND collection='batches' AND epoch<=?
              AND json_extract(value,'$.purpose')='profile'
              AND json_extract(value,'$.profile_kind')='habit'
              AND (json_extract(value,'$.status')='complete' OR
                   (json_extract(value,'$.status')='validation_failed' AND json_extract(value,'$.habit_protocol')=?))
              AND COALESCE(json_extract(value,'$.worker_user'),'local-user')=?
            """, (role, epoch, failed_protocol, user)).fetchone()[0]
        if review is None:
            return None
        rows = db.execute("""
            SELECT collection, key, json_extract(value,'$.user_event_ref') AS ref
            FROM versions WHERE role=? AND collection IN ('turns','memories')
              AND revision=1 AND epoch>? AND epoch<=?
            """, (role, review, epoch)).fetchall()
        prior_refs = {row["key"]: set() for row in rows if row["collection"] == "memories"}
        if failed_protocol is not None:
            revised = db.execute("""
                SELECT changed.key, (
                    SELECT value FROM versions v
                    WHERE v.role=? AND v.collection='memories' AND v.key=changed.key AND v.epoch<=?
                    ORDER BY v.revision DESC LIMIT 1
                ) AS previous
                FROM (SELECT DISTINCT key FROM versions
                      WHERE role=? AND collection='memories' AND revision>1 AND epoch>? AND epoch<=?) changed
                """, (role, review, role, review, epoch))
            for row in revised:
                before = json.loads(row["previous"]) if row["previous"] else {}
                prior_refs[row["key"]] = (set(before.get("evidence_refs", ()))
                                          if before.get("status") == "current" and before.get("storage") == "active" else set())
    return {row["ref"] for row in rows if row["collection"] == "turns"}, prior_refs
