ALTER TABLE harness.triggers DROP CONSTRAINT IF EXISTS triggers_type_check;
-- NOT VALID: startup replays every file; 007_proactive later admits watch rows and sets the full list.
ALTER TABLE harness.triggers ADD CONSTRAINT triggers_type_check CHECK (type IN ('chat', 'aom', 'schedule', 'voice', 'mail')) NOT VALID;
