CREATE TABLE IF NOT EXISTS private_regression_cases (
    role TEXT NOT NULL,
    case_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    turn_ref TEXT NOT NULL,
    target_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    attribution TEXT NOT NULL DEFAULT 'unknown',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (role, case_id)
);
CREATE INDEX IF NOT EXISTS idx_private_regression_role_status
    ON private_regression_cases(role, status, updated_at);
