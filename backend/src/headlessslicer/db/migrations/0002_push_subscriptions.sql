-- Web Push subscriptions (PRD F11). id is a hash of the endpoint, so re-subscribing is
-- idempotent. The endpoint, p256dh and auth are secrets of the push channel: never log them.
CREATE TABLE push_subscriptions (
    id              TEXT PRIMARY KEY NOT NULL,
    endpoint        TEXT NOT NULL UNIQUE,
    p256dh          TEXT NOT NULL,
    auth            TEXT NOT NULL,
    label           TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_success_at TEXT,
    last_error      TEXT
);
