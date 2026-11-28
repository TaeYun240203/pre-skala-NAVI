CREATE TABLE IF NOT EXISTS harness.hospital_offers (
    offer_id text NOT NULL,
    user_id text NOT NULL,
    trigger_id text NOT NULL,
    patient text NOT NULL,
    symptom text NOT NULL,
    department text NOT NULL,
    clinic jsonb NOT NULL,
    start_at timestamptz NOT NULL,
    end_at timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'requested')),
    message_id bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, offer_id)
);
