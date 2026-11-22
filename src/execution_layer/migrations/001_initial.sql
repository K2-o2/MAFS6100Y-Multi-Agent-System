CREATE TABLE plans (
    research_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    PRIMARY KEY(research_id, plan_id)
);
CREATE TABLE registrations (
    registration_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE records (
    record_id TEXT PRIMARY KEY,
    registration_id TEXT NOT NULL REFERENCES registrations(registration_id),
    kind TEXT NOT NULL CHECK(kind IN ('artifact', 'outcome', 'decision')),
    logical_key TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(registration_id, kind, logical_key)
);
CREATE TABLE idempotency_keys (
    key TEXT PRIMARY KEY,
    record_id TEXT NOT NULL REFERENCES records(record_id)
);
CREATE INDEX records_registration ON records(registration_id, kind);
