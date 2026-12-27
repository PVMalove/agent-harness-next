-- The schema of the store at version 9, as the release before the `saga_steps` table of version
-- 10 wrote it. The upgrade test builds a store from this text and checks that `upgrade` reaches
-- the schema `create` writes.
CREATE TABLE store_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
) STRICT;

CREATE TABLE batch (
    id                             TEXT PRIMARY KEY,
    state                          TEXT NOT NULL,
    revision                       INTEGER NOT NULL DEFAULT 1,
    risk_reassessment_required     INTEGER,
    risk_reassessment_candidate    TEXT,
    risk_reassessment_pending_next INTEGER,
    body_json                      TEXT NOT NULL,
    kind TEXT,
    bugfix_stage TEXT CHECK ((COALESCE(kind, '') = 'bugfix') = (bugfix_stage IS NOT NULL)
        AND (bugfix_stage IS NULL
        OR bugfix_stage IN ('diagnose', 'confirm-cause', 'developer', 'code-review', 'changelog',
                            'qa', 'publish', 'release-gate'))),
    -- Issue #781: a batch that owes a risk reassessment names its candidate or is pending.
    CHECK (NOT (
        risk_reassessment_required = 1
        AND COALESCE(risk_reassessment_candidate, '') = ''
        AND COALESCE(risk_reassessment_pending_next, 0) != 1
    ))
) STRICT;

CREATE TABLE plan (
    id        TEXT PRIMARY KEY,
    body_json TEXT NOT NULL
) STRICT;

CREATE TABLE dispatch (
    id        TEXT PRIMARY KEY,
    batch_id  TEXT NOT NULL REFERENCES batch (id),
    state     TEXT NOT NULL,
    revision  INTEGER NOT NULL DEFAULT 1,
    body_json TEXT NOT NULL
) STRICT;

-- A read filtered by batch selects the dispatches of one batch (ADR 0020, section 3).
CREATE INDEX dispatch_batch_id ON dispatch (batch_id);

CREATE TABLE dispatch_status (
    id        TEXT PRIMARY KEY REFERENCES dispatch (id),
    state     TEXT NOT NULL,
    revision  INTEGER NOT NULL DEFAULT 1,
    body_json TEXT NOT NULL,
    execution_state TEXT CHECK (execution_state IS NULL OR (
        execution_state IN ('launching', 'running', 'stopping', 'exited', 'lost', 'unknown')
        AND NOT (
            execution_state IN ('unknown', 'launching', 'running')
            AND state IN ('reported', 'failed', 'blocked', 'cancelled', 'abandoned')
        )))
) STRICT;

CREATE TABLE risk_assessment (
    id        TEXT PRIMARY KEY,
    body_json TEXT NOT NULL
) STRICT;

CREATE TABLE context_package (
    id        TEXT PRIMARY KEY,
    body_json TEXT NOT NULL
) STRICT;

CREATE TABLE checkpoint (
    id        TEXT PRIMARY KEY,
    body_json TEXT NOT NULL
) STRICT;

CREATE TABLE qa_lane (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    revision            INTEGER NOT NULL DEFAULT 1,
    fencing_token       INTEGER NOT NULL DEFAULT 0,
    body_json           TEXT NOT NULL,
    owner_kind          TEXT,
    owner_id            TEXT,
    acquired_at         TEXT,
    expires_at          TEXT,
    heartbeat_at        TEXT,
    host                TEXT,
    boot_id             TEXT,
    pid_namespace       TEXT,
    pid                 INTEGER,
    start_time          TEXT,
    owner_pid_namespace TEXT,
    CHECK ((owner_kind IS NULL) = (owner_id IS NULL)
       AND (owner_id IS NULL) = (acquired_at IS NULL)
       AND (owner_id IS NULL) = (expires_at IS NULL)
       AND (owner_id IS NULL) = (heartbeat_at IS NULL)),
    CHECK ((host IS NULL) = (pid IS NULL) AND (pid IS NULL) = (start_time IS NULL)),
    CHECK (owner_id IS NOT NULL OR (host IS NULL AND boot_id IS NULL AND pid_namespace IS NULL
       AND owner_pid_namespace IS NULL))
) STRICT;

CREATE TABLE qa_queue (
    id        TEXT PRIMARY KEY,
    revision  INTEGER NOT NULL DEFAULT 1,
    body_json TEXT NOT NULL
) STRICT;

CREATE TABLE record (
    path       TEXT PRIMARY KEY,
    collection TEXT NOT NULL,
    revision   INTEGER NOT NULL DEFAULT 1,
    body_json  TEXT NOT NULL
) STRICT;

-- A read of one collection selects its records without scanning the table.
CREATE INDEX record_collection ON record (collection);

CREATE TABLE artifact (
    path   TEXT PRIMARY KEY,
    bytes  BLOB NOT NULL,
    sha256 TEXT NOT NULL
) STRICT;

CREATE TABLE legacy_generation (
    generation TEXT NOT NULL,
    path       TEXT NOT NULL,
    bytes      BLOB NOT NULL,
    sha256     TEXT NOT NULL,
    PRIMARY KEY (generation, path)
) STRICT;

CREATE TABLE legacy_audit (
    path                TEXT PRIMARY KEY,
    bytes               BLOB NOT NULL,
    sha256              TEXT NOT NULL,
    record_sha256_valid INTEGER NOT NULL
) STRICT;

CREATE TABLE import_manifest (
    path   TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL
) STRICT;

CREATE TABLE audit (
    seq               INTEGER PRIMARY KEY,
    at                TEXT NOT NULL,
    action            TEXT NOT NULL,
    details_json      TEXT NOT NULL,
    record_sha256     TEXT NOT NULL,
    prev_chain_sha256 TEXT NOT NULL,
    chain_sha256      TEXT NOT NULL
) STRICT;

-- One row: the last audit record that an ordinary command need not verify again.
CREATE TABLE audit_checkpoint (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    seq          INTEGER NOT NULL,
    chain_sha256 TEXT NOT NULL
) STRICT;

-- The idempotent writes (ADR 0021, section 4): one row per operation id.
CREATE TABLE operations (
    operation_id   TEXT PRIMARY KEY,
    operation      TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    state          TEXT NOT NULL CHECK (state IN ('intent', 'committed', 'failed')),
    result_json    TEXT,
    created_at     TEXT NOT NULL,
    completed_at   TEXT
) STRICT;

-- The singleton revision of the shared state (ADR 0020, section 3).
CREATE TABLE generation (
    id       INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL
) STRICT;
INSERT INTO generation (id, revision) VALUES (1, 1);

-- The executions of the process supervisor (ADR 0022, section 2).
CREATE TABLE executions (
    id                    TEXT PRIMARY KEY,
    dispatch_id           TEXT NOT NULL REFERENCES dispatch (id),
    attempt               INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
    state                 TEXT NOT NULL CHECK (state IN
        ('launching', 'running', 'stopping', 'exited', 'lost', 'unknown')),
    revision              INTEGER NOT NULL DEFAULT 1,
    kind                  TEXT NOT NULL DEFAULT 'process'
        CHECK (kind IN ('process', 'container', 'qa')),
    engine                TEXT CHECK (engine IN ('docker', 'podman')),
    container_id          TEXT,
    launch_json           TEXT NOT NULL,
    execution_deadline    TEXT NOT NULL,
    stop_grace_seconds    INTEGER NOT NULL,
    poll_interval_seconds INTEGER NOT NULL,
    host                  TEXT,
    boot_id               TEXT,
    pid_namespace         TEXT,
    pid                   INTEGER,
    start_time            TEXT,
    pgid                  INTEGER,
    receipt_json          TEXT,
    exit_json             TEXT,
    observation_json      TEXT,
    lease_owner_json      TEXT NOT NULL,
    lease_released_at     TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    UNIQUE (dispatch_id, attempt),
    CHECK ((pid IS NULL) = (start_time IS NULL)),
    CHECK ((kind IN ('container', 'qa')) = (engine IS NOT NULL)),
    CHECK (kind = 'container' OR container_id IS NULL),
    CHECK (state NOT IN ('running', 'stopping', 'exited')
        OR (kind = 'process' AND pid IS NOT NULL)
        OR (kind = 'container' AND container_id IS NOT NULL)
        OR (kind = 'qa' AND receipt_json IS NOT NULL)),
    CHECK (state <> 'exited' OR exit_json IS NOT NULL),
    CHECK (lease_released_at IS NULL OR state IN ('exited', 'lost'))
) STRICT;
CREATE TRIGGER executions_terminal BEFORE UPDATE ON executions
WHEN OLD.state IN ('exited', 'lost')
BEGIN SELECT RAISE(ABORT, 'a terminal execution never changes'); END;
CREATE TRIGGER executions_transition BEFORE UPDATE OF state ON executions
WHEN OLD.state <> NEW.state AND NOT (
       (OLD.state = 'launching' AND NEW.state IN ('running', 'exited', 'lost', 'unknown'))
    OR (OLD.state = 'running' AND NEW.state IN ('stopping', 'exited', 'lost', 'unknown'))
    OR (OLD.state = 'stopping' AND NEW.state IN ('exited', 'lost', 'unknown'))
    OR (OLD.state = 'unknown' AND NEW.state IN ('running', 'exited', 'lost')))
BEGIN SELECT RAISE(ABORT, 'the execution state does not allow this transition'); END;
