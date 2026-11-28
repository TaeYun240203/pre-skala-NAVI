CREATE TABLE IF NOT EXISTS harness.routes (
    user_id text PRIMARY KEY,
    at timestamptz NOT NULL,
    route jsonb NOT NULL
);
