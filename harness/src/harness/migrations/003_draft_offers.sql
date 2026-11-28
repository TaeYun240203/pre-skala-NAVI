CREATE TABLE IF NOT EXISTS harness.draft_offers (
    user_id text NOT NULL,
    message_id bigint NOT NULL,
    draft_id text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, message_id, draft_id)
);
