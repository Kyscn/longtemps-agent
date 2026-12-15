CREATE TABLE IF NOT EXISTS runtime_telemetry (
    role TEXT NOT NULL,
    metric_key TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(role, metric_key)
);
