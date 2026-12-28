-- One locked decision per rental. Event IDs are evidence, never idempotency keys.
CREATE TABLE rental_earn (
    rental_id varchar(40) PRIMARY KEY,
    user_id uuid NOT NULL,
    tenant_id varchar(3) NOT NULL,
    first_received_at timestamptz,
    first_event_id uuid,
    first_end_reason text,
    correction_received_at timestamptz,
    correction_event_id uuid,
    is_correction_applied boolean NOT NULL DEFAULT false,
    CHECK (first_received_at IS NOT NULL OR correction_received_at IS NOT NULL),
    CHECK ((first_received_at IS NULL) = (first_event_id IS NULL)),
    CHECK ((first_received_at IS NULL) = (first_end_reason IS NULL)),
    CHECK ((correction_received_at IS NULL) = (correction_event_id IS NULL)),
    CHECK (NOT is_correction_applied OR correction_received_at IS NOT NULL)
);
-- One simulated business effect, not separate amounts for rent and return.
CREATE TABLE ledger (
    rental_id varchar(40) PRIMARY KEY REFERENCES rental_earn,
    event_id uuid NOT NULL,
    user_id uuid NOT NULL,
    tenant_id varchar(3) NOT NULL
);
CREATE TABLE balance (
    user_id uuid PRIMARY KEY,
    increments integer NOT NULL CHECK (increments > 0)
);
