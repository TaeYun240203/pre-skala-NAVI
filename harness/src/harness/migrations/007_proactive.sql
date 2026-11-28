ALTER TABLE harness.triggers DROP CONSTRAINT IF EXISTS triggers_type_check;
ALTER TABLE harness.triggers ADD CONSTRAINT triggers_type_check CHECK (type IN ('chat', 'aom', 'schedule', 'voice', 'mail', 'watch'));

CREATE TABLE IF NOT EXISTS harness.briefing_seeds (
    user_id text PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now()
);
