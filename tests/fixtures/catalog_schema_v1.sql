-- ============================================================================
--  01_catalog.sql  |  BD catálogo de la nube privada (postgres-catalog)
--
--  Metadatos del SISTEMA DISTRIBUIDO (no del negocio):
--    pipeline_runs   corridas del pipeline (una saga coreografiada por eventos)
--    pipeline_steps  máquina de estados de cada paso: queued -> running ->
--                    completed | failed | skipped
--    outbox          Transactional Outbox: los mensajes se escriben en la MISMA
--                    transacción local que el cambio de estado y un relay los
--                    publica en RabbitMQ (sin escritura dual BD+broker)
--    tx_decisions    log de decisiones del coordinador 2PC (durable): permite
--                    resolver transacciones "in-doubt" tras una caída
--    gold_loads      registro de cada carga Gold confirmada (participante 2PC)
--
--  Idempotente: se aplica al arrancar cada servicio (minsa_dist.db.apply_catalog_schema).
-- ============================================================================

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id        UUID PRIMARY KEY,
    status        VARCHAR(20)  NOT NULL DEFAULT 'running'
                  CHECK (status IN ('running', 'completed', 'partial')),
    sources       TEXT[]       NOT NULL,
    sample_mode   BOOLEAN      NOT NULL DEFAULT TRUE,
    with_ml       BOOLEAN      NOT NULL DEFAULT FALSE,
    fail_point    VARCHAR(30),
    requested_by  VARCHAR(120),
    requested_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS pipeline_steps (
    run_id       UUID         NOT NULL REFERENCES pipeline_runs(run_id) ON DELETE CASCADE,
    step         VARCHAR(60)  NOT NULL,
    status       VARCHAR(20)  NOT NULL
                 CHECK (status IN ('queued', 'running', 'completed', 'failed', 'skipped')),
    worker       VARCHAR(120),
    attempts     INT          NOT NULL DEFAULT 0,
    detail       JSONB,
    queued_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    started_at   TIMESTAMPTZ,
    finished_at  TIMESTAMPTZ,
    PRIMARY KEY (run_id, step)
);

CREATE TABLE IF NOT EXISTS outbox (
    id            BIGSERIAL    PRIMARY KEY,
    event_id      UUID         NOT NULL UNIQUE,
    exchange      VARCHAR(60)  NOT NULL,
    routing_key   VARCHAR(120) NOT NULL,
    body          JSONB        NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    published_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_outbox_pending ON outbox (id) WHERE published_at IS NULL;

CREATE TABLE IF NOT EXISTS tx_decisions (
    gid           VARCHAR(200) PRIMARY KEY,
    decision      VARCHAR(10)  NOT NULL CHECK (decision IN ('commit', 'abort')),
    participants  TEXT[]       NOT NULL,
    coordinator   VARCHAR(120),
    decided_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    completed_at  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS gold_loads (
    run_id     UUID         NOT NULL,
    loader     VARCHAR(40)  NOT NULL,
    rows       BIGINT       NOT NULL,
    gid        VARCHAR(200) NOT NULL,
    loaded_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, loader)
);
