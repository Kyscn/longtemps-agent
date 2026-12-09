CREATE TABLE roles (role TEXT PRIMARY KEY, epoch INTEGER NOT NULL DEFAULT 0);
CREATE TABLE heads (
    role TEXT NOT NULL, collection TEXT NOT NULL, key TEXT NOT NULL,
    revision INTEGER NOT NULL, retired INTEGER NOT NULL,
    PRIMARY KEY (role, collection, key)
) WITHOUT ROWID;
CREATE TABLE versions (
    role TEXT NOT NULL, collection TEXT NOT NULL, key TEXT NOT NULL,
    revision INTEGER NOT NULL, epoch INTEGER NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (role, collection, key, revision)
) WITHOUT ROWID;
CREATE TABLE operations (
    role TEXT NOT NULL, op_id TEXT NOT NULL, digest TEXT NOT NULL, request_hash TEXT, receipt TEXT NOT NULL,
    PRIMARY KEY (role, op_id)
) WITHOUT ROWID;
CREATE TABLE confirmations (
    role TEXT NOT NULL, key TEXT NOT NULL, source_turn TEXT NOT NULL,
    PRIMARY KEY (role, key, source_turn)
) WITHOUT ROWID;
CREATE TABLE exports (
    seq INTEGER PRIMARY KEY, job_id TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
    kind TEXT NOT NULL, object_id TEXT NOT NULL, collection TEXT NOT NULL, revision INTEGER NOT NULL,
    old_path TEXT, new_path TEXT, state TEXT NOT NULL DEFAULT 'pending',
    lease_until REAL NOT NULL DEFAULT 0, lease_owner TEXT, lease_token TEXT, receipt TEXT,
    UNIQUE(role, kind, object_id, revision)
);
CREATE INDEX export_queue ON exports(role,state,lease_until,seq);
-- Foreground data and its indexes never share a virtual table with archive data.
CREATE TABLE active_docs (
    role TEXT NOT NULL, key TEXT NOT NULL, revision INTEGER NOT NULL,
    event_date TEXT, status TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY(role,key)
) WITHOUT ROWID;
CREATE TABLE archive_docs (
    role TEXT NOT NULL, key TEXT NOT NULL, revision INTEGER NOT NULL,
    event_date TEXT, status TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY(role,key)
) WITHOUT ROWID;
CREATE INDEX active_dates ON active_docs(role,status,event_date);
CREATE INDEX archive_dates ON archive_docs(role,status,event_date);
CREATE TABLE active_terms (
    role TEXT NOT NULL, field TEXT NOT NULL, term TEXT NOT NULL, key TEXT NOT NULL,
    PRIMARY KEY(role,field,term,key)
) WITHOUT ROWID;
CREATE TABLE archive_terms (
    role TEXT NOT NULL, field TEXT NOT NULL, term TEXT NOT NULL, key TEXT NOT NULL,
    PRIMARY KEY(role,field,term,key)
) WITHOUT ROWID;
CREATE INDEX active_reverse ON active_terms(role,key);
CREATE INDEX archive_reverse ON archive_terms(role,key);
CREATE VIRTUAL TABLE active_fts USING fts5(role UNINDEXED, key UNINDEXED, body, tokenize='trigram');
CREATE VIRTUAL TABLE archive_fts USING fts5(role UNINDEXED, key UNINDEXED, body, tokenize='trigram');
