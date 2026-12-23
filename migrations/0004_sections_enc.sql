-- Encrypt cvs.sections_json at rest with AES-256-GCM (D4 / NFR6).
-- New writes populate sections_enc and leave sections_json as '{}'.
-- Startup backfill converts existing rows in batches.

ALTER TABLE cvs ADD COLUMN IF NOT EXISTS sections_enc BYTEA;
