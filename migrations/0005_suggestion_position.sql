-- Keep the order in which one run produced its suggestions, so ListSuggestions
-- can return the latest run as the user first saw it. All rows of a run share
-- one created_at (single transaction), so that column alone cannot order them.

ALTER TABLE suggestions ADD COLUMN IF NOT EXISTS position INT NOT NULL DEFAULT 0;
