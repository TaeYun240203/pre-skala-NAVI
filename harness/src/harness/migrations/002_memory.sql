-- Never creates the extension: without type `vector` nothing is created and the memory tools
-- answer `memory_unavailable`. The column is unsized because HARNESS_EMBED_DIMS is runtime config.
DO $$
BEGIN
    IF to_regtype('vector') IS NULL THEN
        RAISE NOTICE 'type vector is missing; harness.memory not created';
        RETURN;
    END IF;
    CREATE SEQUENCE IF NOT EXISTS harness.memory_seq;
    EXECUTE $ddl$
        CREATE TABLE IF NOT EXISTS harness.memory (
            id bigint PRIMARY KEY DEFAULT nextval('harness.memory_seq'),
            user_id text NOT NULL,
            text text NOT NULL,
            embedding vector NOT NULL,
            when_start timestamptz NOT NULL,
            when_end timestamptz NOT NULL,
            trigger_id text NOT NULL,
            idem text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (user_id, idem)
        )
    $ddl$;
    CREATE INDEX IF NOT EXISTS memory_user_idx ON harness.memory (user_id, created_at);
END
$$;
