CREATE SCHEMA IF NOT EXISTS harness;

CREATE SEQUENCE IF NOT EXISTS harness.trigger_seq;
CREATE SEQUENCE IF NOT EXISTS harness.schedule_seq;
CREATE SEQUENCE IF NOT EXISTS harness.run_seq;

CREATE TABLE IF NOT EXISTS harness.triggers (
    trigger_id text PRIMARY KEY DEFAULT ('t_' || nextval('harness.trigger_seq')),
    user_id text NOT NULL,
    type text NOT NULL CHECK (type IN ('chat', 'aom', 'schedule')),
    source_key text NOT NULL,
    body jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    outcome text CHECK (outcome IN ('replied', 'silent', 'error')),
    run_id text,
    UNIQUE (user_id, type, source_key)
);

CREATE TABLE IF NOT EXISTS harness.runs (
    run_id text PRIMARY KEY DEFAULT ('r_' || nextval('harness.run_seq')),
    user_id text NOT NULL,
    trigger_ids text[] NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    ended_at timestamptz,
    model text,
    tool_calls jsonb NOT NULL DEFAULT '[]',
    tokens_in int NOT NULL DEFAULT 0,
    tokens_out int NOT NULL DEFAULT 0,
    error text
);

CREATE TABLE IF NOT EXISTS harness.outbox (
    user_id text NOT NULL,
    message_id bigint NOT NULL,
    kind text NOT NULL CHECK (kind IN ('reply', 'proactive')),
    trigger_id text NOT NULL,
    text text NOT NULL,
    at timestamptz NOT NULL,
    PRIMARY KEY (user_id, message_id)
);

CREATE TABLE IF NOT EXISTS harness.schedules (
    schedule_id text PRIMARY KEY DEFAULT ('s_' || nextval('harness.schedule_seq')),
    user_id text NOT NULL,
    title text NOT NULL,
    task text NOT NULL,
    repeat text NOT NULL CHECK (repeat IN ('once', 'daily', 'weekdays', 'weekly')),
    next_at timestamptz NOT NULL,
    last_fired_at timestamptz,
    enabled boolean NOT NULL DEFAULT true,
    created_from bigint,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS harness.tool_effects (
    run_id text NOT NULL,
    tool text NOT NULL,
    tool_seq int NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (run_id, tool, tool_seq)
);

CREATE TABLE IF NOT EXISTS harness.run_steps (
    run_id text NOT NULL,
    step int NOT NULL,
    reply jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, step)
);
