ALTER TABLE harness.triggers DROP CONSTRAINT IF EXISTS triggers_type_check;
-- Startup replays every file; later migrations may already have admitted newer trigger types.
ALTER TABLE harness.triggers ADD CONSTRAINT triggers_type_check CHECK (type IN ('chat', 'aom', 'schedule', 'voice')) NOT VALID;
