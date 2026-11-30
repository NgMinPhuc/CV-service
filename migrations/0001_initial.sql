-- Initial schema for CV-service (Plan 001).
-- All tables include user_id to support NFR5 PurgeUser.
-- CV raw files, extracted text, passage text, and suggestion texts are encrypted
-- at rest with AES-256-GCM at the application layer.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS cvs (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL,
    file_content_enc BYTEA,
    extracted_text_enc BYTEA NOT NULL,
    sections_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    extracted_skill_ids TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cvs_user_created ON cvs (user_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS cv_passages (
    id UUID PRIMARY KEY,
    cv_id UUID NOT NULL REFERENCES cvs(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    passage_type TEXT NOT NULL,
    text_enc BYTEA NOT NULL,
    embedding halfvec,
    position INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cv_passages_cv_pos ON cv_passages (cv_id, position);
CREATE INDEX IF NOT EXISTS idx_cv_passages_user ON cv_passages (user_id);

CREATE TABLE IF NOT EXISTS jds (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    target_level TEXT NOT NULL,
    extracted_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_jds_user_created ON jds (user_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS skill_profiles (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    cv_id UUID NOT NULL REFERENCES cvs(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES jds(id) ON DELETE CASCADE,
    target_level TEXT NOT NULL,
    cv_skill_ids TEXT[] NOT NULL DEFAULT '{}',
    jd_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    gap_skill_ids TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (cv_id, jd_id)
);

CREATE INDEX IF NOT EXISTS idx_skill_profiles_user ON skill_profiles (user_id);

CREATE TABLE IF NOT EXISTS session_evidence (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    cv_id UUID NOT NULL REFERENCES cvs(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES jds(id) ON DELETE CASCADE,
    skill_id TEXT NOT NULL,
    nugget_id TEXT NOT NULL,
    nugget_text TEXT NOT NULL DEFAULT '',
    importance TEXT NOT NULL,
    label TEXT NOT NULL,
    quote TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL DEFAULT '',
    chunk_ids TEXT[] NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_session_evidence_session ON session_evidence (session_id);
CREATE INDEX IF NOT EXISTS idx_session_evidence_cv_jd ON session_evidence (cv_id, jd_id);
CREATE INDEX IF NOT EXISTS idx_session_evidence_user ON session_evidence (user_id);

CREATE TABLE IF NOT EXISTS suggestions (
    id UUID PRIMARY KEY,
    user_id TEXT NOT NULL,
    cv_id UUID NOT NULL REFERENCES cvs(id) ON DELETE CASCADE,
    jd_id UUID NOT NULL REFERENCES jds(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL DEFAULT '',
    skill_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    section TEXT NOT NULL,
    original_text_enc BYTEA NOT NULL,
    suggested_text_enc BYTEA NOT NULL,
    rationale TEXT NOT NULL DEFAULT '',
    evidence_quotes JSONB NOT NULL DEFAULT '[]'::jsonb,
    study_materials JSONB NOT NULL DEFAULT '[]'::jsonb,
    guard_status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_suggestions_cv_jd ON suggestions (cv_id, jd_id);
CREATE INDEX IF NOT EXISTS idx_suggestions_user ON suggestions (user_id);
