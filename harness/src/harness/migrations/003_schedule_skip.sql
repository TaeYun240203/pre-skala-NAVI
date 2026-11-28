-- Dates (+09:00) on which a repeating schedule does not run; schedule_skip adds and removes them.
ALTER TABLE harness.schedules ADD COLUMN IF NOT EXISTS skip_dates date[] NOT NULL DEFAULT '{}';
