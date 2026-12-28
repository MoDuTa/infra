-- Installed independently in each regional schema.
CREATE TABLE rental (
    rental_id varchar(40) PRIMARY KEY,
    ended_at timestamptz
);
CREATE TABLE rental_end_record (
    rental_id varchar(40) PRIMARY KEY REFERENCES rental,
    event_id uuid NOT NULL UNIQUE,
    ended_at timestamptz NOT NULL
);
CREATE TABLE outbox_event (
    event_id uuid PRIMARY KEY,
    event_type varchar(60) NOT NULL,
    schema_version integer NOT NULL,
    topic varchar(120) NOT NULL,
    message_key varchar(80) NOT NULL,
    tenant_id varchar(3) CHECK (tenant_id ~ '^[0-9]{3}$'),
    payload jsonb NOT NULL,
    occurred_at timestamptz NOT NULL,
    status varchar(20) NOT NULL CHECK (status IN ('PENDING', 'SENT', 'FAILED')),
    attempt_count integer NOT NULL CHECK (attempt_count >= 0),
    next_attempt_at timestamptz,
    sent_at timestamptz,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL
);
CREATE INDEX ix_outbox_pending ON outbox_event (next_attempt_at) WHERE status = 'PENDING';
