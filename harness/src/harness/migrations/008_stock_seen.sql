ALTER TABLE harness.stock_watches ADD COLUMN IF NOT EXISTS seen_at timestamptz NOT NULL DEFAULT now();
