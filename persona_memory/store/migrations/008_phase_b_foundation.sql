ALTER TABLE host_events ADD COLUMN user_id TEXT;
ALTER TABLE host_events ADD COLUMN user_text TEXT;
ALTER TABLE host_events ADD COLUMN received_at TEXT;
ALTER TABLE host_events ADD COLUMN delivery_status TEXT NOT NULL DEFAULT 'completed';
ALTER TABLE host_events ADD COLUMN completed_at TEXT;
CREATE INDEX IF NOT EXISTS idx_host_events_pending ON host_events(role, origin, delivery_status, sequence DESC);

CREATE TABLE IF NOT EXISTS memory_lineage (
    role TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    owner_role TEXT CHECK (owner_role IS NULL OR owner_role IN ('user','joint','third_party','uncertain')),
    owner_name TEXT,
    writer_version TEXT NOT NULL DEFAULT 'legacy',
    extractor_model TEXT,
    skill_rev TEXT,
    source_memory_ids TEXT NOT NULL DEFAULT '[]',
    birth_persona_rev TEXT,
    birth_emotion_stamp TEXT,
    birth_recorded_at TEXT,
    heat_score REAL NOT NULL DEFAULT 0.0,
    last_mentioned_turn INTEGER NOT NULL DEFAULT 0,
    cooldown_until_turn INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    PRIMARY KEY(role, memory_id)
);
CREATE INDEX IF NOT EXISTS idx_memory_lineage_owner ON memory_lineage(role, owner_role);
CREATE INDEX IF NOT EXISTS idx_memory_lineage_heat ON memory_lineage(role, heat_score DESC);

CREATE TABLE IF NOT EXISTS reply_basis_index (
    role TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    assistant_message_id TEXT NOT NULL,
    turn_key TEXT NOT NULL,
    turn_ref TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    PRIMARY KEY(role, user_id, session_id, assistant_message_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS hot_memory_snapshots (
    role TEXT NOT NULL,
    user_id TEXT NOT NULL,
    snapshot_version INTEGER NOT NULL DEFAULT 0,
    source_epoch INTEGER NOT NULL DEFAULT 0,
    mood_json TEXT NOT NULL DEFAULT '{}',
    top_memories_json TEXT NOT NULL DEFAULT '[]',
    care_state_json TEXT NOT NULL DEFAULT '{}',
    cooldown_json TEXT NOT NULL DEFAULT '{}',
    turn_counter INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(role, user_id)
);

CREATE TABLE IF NOT EXISTS care_records (
    role TEXT NOT NULL,
    record_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    source_event_ref TEXT NOT NULL,
    detected_by TEXT NOT NULL CHECK (detected_by IN ('hard_gate','foreground_flag','async_review')),
    severity TEXT NOT NULL CHECK (severity IN ('elevated','acute')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','faded','muted','revoked')),
    summary_hint TEXT NOT NULL DEFAULT '',
    decay_days INTEGER NOT NULL DEFAULT 10 CHECK (decay_days BETWEEN 7 AND 14),
    calm_turns INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(role, record_id)
);
CREATE INDEX IF NOT EXISTS idx_care_records_active ON care_records(role, user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS persona_ledger (
    role TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    persona_rev TEXT NOT NULL,
    change_source TEXT NOT NULL CHECK (change_source IN ('user_edit','lived_growth','system_init')),
    turn_id TEXT,
    source_refs_json TEXT NOT NULL DEFAULT '[]',
    diff_summary TEXT NOT NULL DEFAULT '',
    before_sha256 TEXT,
    after_sha256 TEXT,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(role, entry_id)
);
CREATE INDEX IF NOT EXISTS idx_persona_ledger_rev ON persona_ledger(role, persona_rev, recorded_at DESC);

CREATE TABLE IF NOT EXISTS assistant_speech_drawer (
    role TEXT NOT NULL,
    turn_key TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    assistant_event_ref TEXT NOT NULL,
    assistant_text TEXT NOT NULL,
    persona_rev TEXT,
    emotion_stamp TEXT,
    completed_at TEXT NOT NULL,
    PRIMARY KEY(role, turn_key)
);
CREATE INDEX IF NOT EXISTS idx_assistant_drawer_turn ON assistant_speech_drawer(role, user_id, turn_id);
CREATE INDEX IF NOT EXISTS idx_assistant_drawer_session ON assistant_speech_drawer(role, user_id, session_id, completed_at DESC);
