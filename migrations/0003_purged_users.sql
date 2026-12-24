-- Tombstone table for purged users (prevents concurrent writes from leaving orphan rows).

CREATE TABLE IF NOT EXISTS purged_users (
    user_id TEXT PRIMARY KEY,
    purged_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
