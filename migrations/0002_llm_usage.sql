-- Env-level LLM cost cap ledger (plan 004 step 4, NFR4). One row per L4 call.
-- PurgeUser (NFR5) anonymizes user_id to 'purged' (keeps the global daily spend correct).

CREATE TABLE IF NOT EXISTS llm_usage (
    id BIGSERIAL PRIMARY KEY,
    day DATE NOT NULL,
    user_id TEXT NOT NULL,
    cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0,
    tokens INT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'final',  -- 'reserved' until the L4 call finishes
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_day ON llm_usage (day);
CREATE INDEX IF NOT EXISTS idx_llm_usage_user_day ON llm_usage (user_id, day);
