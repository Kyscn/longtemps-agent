CREATE TABLE IF NOT EXISTS v2_raw_spans (
    role TEXT NOT NULL, turn_id TEXT NOT NULL, session_id TEXT NOT NULL,
    speaker TEXT NOT NULL CHECK(speaker IN ('user','assistant','external')),
    source_domain TEXT NOT NULL CHECK(source_domain IN ('personal','external_web','tool_output')),
    created_at INTEGER NOT NULL, full_text TEXT NOT NULL, content_hash TEXT NOT NULL,
    auth_status TEXT NOT NULL CHECK(auth_status IN ('allowed','denied','pending')),
    op_id TEXT NOT NULL, request_hash TEXT NOT NULL,
    PRIMARY KEY(role, turn_id), UNIQUE(role, op_id)
);
CREATE INDEX IF NOT EXISTS v2_span_session ON v2_raw_spans(role,session_id,turn_id);
CREATE TABLE IF NOT EXISTS v2_bitemporal_events (
    role TEXT NOT NULL, event_id TEXT NOT NULL, turn_id TEXT NOT NULL,
    char_start INTEGER NOT NULL CHECK(char_start >= 0), char_end INTEGER NOT NULL CHECK(char_end > char_start),
    quote TEXT NOT NULL, modality TEXT NOT NULL CHECK(modality IN
        ('occurred','state','preference','commitment','plan','hypothesis','quote','detail')),
    subject TEXT NOT NULL, predicate TEXT NOT NULL, entity_key TEXT NOT NULL, count_unit TEXT,
    value_text TEXT NOT NULL, valid_from INTEGER NOT NULL, valid_to INTEGER NOT NULL CHECK(valid_from < valid_to),
    recorded_from INTEGER NOT NULL, source_domain TEXT NOT NULL, speaker TEXT NOT NULL,
    external_ref_span_id TEXT, alias_group_id TEXT, ambiguity_note TEXT,
    created_version INTEGER NOT NULL, op_id TEXT NOT NULL,
    PRIMARY KEY(role,event_id), UNIQUE(role,event_id,turn_id),
    FOREIGN KEY(role,turn_id) REFERENCES v2_raw_spans(role,turn_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS v2_state_clock ON v2_bitemporal_events(role,subject,predicate,entity_key,recorded_from,turn_id,event_id);
CREATE INDEX IF NOT EXISTS v2_entity_clock ON v2_bitemporal_events(role,entity_key,recorded_from);
CREATE INDEX IF NOT EXISTS v2_event_turn ON v2_bitemporal_events(role,turn_id);
CREATE INDEX IF NOT EXISTS v2_count_units ON v2_bitemporal_events(role,predicate,count_unit);
CREATE INDEX IF NOT EXISTS v2_alias ON v2_bitemporal_events(role,alias_group_id) WHERE alias_group_id IS NOT NULL;
CREATE TRIGGER IF NOT EXISTS v2_immutable_event BEFORE UPDATE ON v2_bitemporal_events
BEGIN SELECT RAISE(ABORT, 'v2_bitemporal_events is immutable'); END;
CREATE TRIGGER IF NOT EXISTS v2_immutable_span BEFORE UPDATE ON v2_raw_spans
BEGIN SELECT RAISE(ABORT, 'v2_raw_spans is immutable'); END;
CREATE TRIGGER IF NOT EXISTS v2_no_replace_event BEFORE INSERT ON v2_bitemporal_events
WHEN EXISTS (SELECT 1 FROM v2_bitemporal_events WHERE role=NEW.role AND event_id=NEW.event_id)
BEGIN SELECT RAISE(ABORT, 'v2_bitemporal_events is immutable'); END;
CREATE TRIGGER IF NOT EXISTS v2_keep_atom BEFORE DELETE ON v2_bitemporal_events
WHEN EXISTS (SELECT 1 FROM v2_raw_spans WHERE role=OLD.role AND turn_id=OLD.turn_id)
BEGIN SELECT RAISE(ABORT, 'remove the governed source span'); END;
CREATE TABLE IF NOT EXISTS v2_sovereignty_log (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL,
    action_type TEXT NOT NULL CHECK(action_type IN ('TOMBSTONE_DELETE','SILENT_SCOPE','DISABLE','CORRECTION')),
    target_turn_id TEXT NOT NULL, target_event_id TEXT, scope_rule TEXT, reason_text TEXT,
    created_at INTEGER NOT NULL, permission_version INTEGER NOT NULL, op_id TEXT NOT NULL,
    UNIQUE(role,permission_version), UNIQUE(role,op_id),
    CHECK(action_type != 'TOMBSTONE_DELETE' OR target_event_id IS NULL)
);
CREATE INDEX IF NOT EXISTS v2_decision_target ON v2_sovereignty_log(role,target_turn_id,action_type,created_at,target_event_id);
CREATE TRIGGER IF NOT EXISTS v2_immutable_decision BEFORE UPDATE ON v2_sovereignty_log
BEGIN SELECT RAISE(ABORT, 'v2_sovereignty_log is immutable'); END;
CREATE TRIGGER IF NOT EXISTS v2_increasing_permission BEFORE INSERT ON v2_sovereignty_log
WHEN NEW.permission_version <= (SELECT COALESCE(MAX(permission_version),0) FROM v2_sovereignty_log WHERE role=NEW.role)
BEGIN SELECT RAISE(ABORT, 'permission version must advance'); END;
CREATE TRIGGER IF NOT EXISTS v2_keep_decisions BEFORE DELETE ON v2_sovereignty_log
BEGIN SELECT RAISE(ABORT, 'role purge required'); END;
CREATE TRIGGER IF NOT EXISTS v2_no_replace_decision BEFORE INSERT ON v2_sovereignty_log
WHEN EXISTS (SELECT 1 FROM v2_sovereignty_log WHERE decision_id=NEW.decision_id)
  OR EXISTS (SELECT 1 FROM v2_sovereignty_log WHERE role=NEW.role
             AND (op_id=NEW.op_id OR permission_version=NEW.permission_version))
BEGIN SELECT RAISE(ABORT, 'v2_sovereignty_log is immutable'); END;
CREATE TRIGGER IF NOT EXISTS v2_no_replace_span BEFORE INSERT ON v2_raw_spans
WHEN EXISTS (SELECT 1 FROM v2_raw_spans WHERE role=NEW.role AND (turn_id=NEW.turn_id OR op_id=NEW.op_id))
  OR EXISTS (SELECT 1 FROM v2_sovereignty_log WHERE role=NEW.role AND target_turn_id=NEW.turn_id
             AND action_type='TOMBSTONE_DELETE')
BEGIN SELECT RAISE(ABORT, 'span is immutable or tombstoned'); END;
CREATE TRIGGER IF NOT EXISTS v2_keep_span BEFORE DELETE ON v2_raw_spans
WHEN NOT EXISTS (SELECT 1 FROM v2_sovereignty_log WHERE role=OLD.role AND target_turn_id=OLD.turn_id
                 AND action_type='TOMBSTONE_DELETE')
BEGIN SELECT RAISE(ABORT, 'tombstone required'); END;
CREATE TABLE IF NOT EXISTS v2_pending_commits (
    role TEXT NOT NULL, event_id TEXT NOT NULL, turn_id TEXT NOT NULL,
    ticket_version INTEGER NOT NULL, enqueued_at INTEGER NOT NULL,
    PRIMARY KEY(role,event_id),
    FOREIGN KEY(role,event_id,turn_id) REFERENCES v2_bitemporal_events(role,event_id,turn_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS v2_commit_rejects (
    reject_id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, turn_id TEXT NOT NULL,
    event_id TEXT NOT NULL, ticket_version INTEGER NOT NULL, reason TEXT NOT NULL, rejected_at INTEGER NOT NULL,
    UNIQUE(role,turn_id,event_id,ticket_version,reason)
);
CREATE TABLE IF NOT EXISTS v2_mood_effects (
    role TEXT NOT NULL, event_id TEXT NOT NULL, turn_id TEXT NOT NULL, strength REAL NOT NULL,
    half_life_seconds REAL NOT NULL CHECK(half_life_seconds>0), created_at INTEGER NOT NULL,
    PRIMARY KEY(role,event_id),
    FOREIGN KEY(role,event_id,turn_id) REFERENCES v2_bitemporal_events(role,event_id,turn_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS v2_watermarks (
    role TEXT NOT NULL PRIMARY KEY, committed_seq INTEGER NOT NULL DEFAULT 0 CHECK(committed_seq>=0),
    updated_at INTEGER NOT NULL
);
CREATE TRIGGER IF NOT EXISTS v2_increasing_watermark BEFORE UPDATE ON v2_watermarks
WHEN NEW.committed_seq < OLD.committed_seq OR NEW.role != OLD.role
BEGIN SELECT RAISE(ABORT, 'committed watermark must not retreat'); END;
