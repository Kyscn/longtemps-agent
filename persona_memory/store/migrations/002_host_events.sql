CREATE TABLE host_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    session TEXT NOT NULL,
    origin TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    event_ref TEXT NOT NULL,
    text_hash TEXT,
    instance TEXT,
    state TEXT NOT NULL,
    UNIQUE (role,session,origin,turn_id),
    UNIQUE (role,session,origin,event_ref)
);
CREATE INDEX host_event_current ON host_events(role,session,origin,state);
INSERT OR IGNORE INTO host_events(role,session,origin,turn_id,event_ref,state)
SELECT h.role, json_extract(v.value,'$.session_id'), coalesce(json_extract(v.value,'$.origin'),'main'),
       json_extract(v.value,'$.turn_id'), json_extract(v.value,'$.user_event_ref'),'finished'
FROM heads h JOIN versions v USING(role,collection,key,revision)
WHERE h.collection IN ('turns','egg_turns') AND json_type(v.value,'$.turn_id')='text'
AND json_type(v.value,'$.session_id')='text' AND json_type(v.value,'$.user_event_ref')='text';
