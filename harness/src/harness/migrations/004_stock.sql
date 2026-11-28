CREATE TABLE IF NOT EXISTS harness.stock_master (
    code text PRIMARY KEY CHECK (code ~ '^[0-9]{6}$'),
    name text NOT NULL,
    market text NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
    standard_code text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS stock_master_name_idx ON harness.stock_master (name);

CREATE TABLE IF NOT EXISTS harness.stock_watches (
    user_id text NOT NULL,
    code text NOT NULL REFERENCES harness.stock_master (code),
    name text NOT NULL,
    heard_context text,
    trigger_id text NOT NULL,
    schedule_id text REFERENCES harness.schedules (schedule_id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, code)
);

CREATE TABLE IF NOT EXISTS harness.stock_alerts (
    user_id text NOT NULL,
    code text NOT NULL,
    trade_date date NOT NULL,
    trigger_id text NOT NULL,
    price bigint NOT NULL,
    prev_close bigint NOT NULL,
    change_pct numeric NOT NULL,
    as_of timestamptz NOT NULL,
    PRIMARY KEY (user_id, code, trade_date)
);

-- Cache is scoped to environment and a credential fingerprint, never the raw app secret.
CREATE TABLE IF NOT EXISTS harness.kis_tokens (
    cache_key text PRIMARY KEY,
    access_token text NOT NULL,
    expires_at timestamptz NOT NULL
);
