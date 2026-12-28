CREATE TABLE processed_event (
    event_id uuid PRIMARY KEY,
    event_type varchar(60) NOT NULL,
    processed_at timestamptz NOT NULL,
    created_at timestamptz DEFAULT now() NOT NULL,
    updated_at timestamptz DEFAULT now() NOT NULL
);
CREATE TABLE decision (
    rental_id varchar(40) NOT NULL,
    correction boolean NOT NULL,
    event_id uuid NOT NULL UNIQUE REFERENCES processed_event,
    PRIMARY KEY (rental_id, correction)
);
-- One credit per rental, regardless of delivery ID or correction.
CREATE TABLE ledger (
    rental_id varchar(40) PRIMARY KEY,
    event_id uuid NOT NULL UNIQUE REFERENCES decision (event_id),
    user_id uuid NOT NULL,
    tenant_id varchar(3) NOT NULL
);
CREATE TABLE balance (
    user_id uuid PRIMARY KEY,
    increments integer NOT NULL CHECK (increments > 0)
);
