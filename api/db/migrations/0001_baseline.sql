-- Baseline schema. IF NOT EXISTS keeps it safe on databases where the
-- application created some of these tables before migrations existed.

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id              VARCHAR(64)  PRIMARY KEY,
    display_name           VARCHAR(128) NOT NULL,
    monthly_llm_budget_usd REAL         NOT NULL DEFAULT 100.0,
    active                 BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at_ms          BIGINT       NOT NULL
);

CREATE TABLE IF NOT EXISTS immunity_score_history (
    id                    BIGSERIAL        PRIMARY KEY,
    tenant_id             VARCHAR(64)      NOT NULL,
    score                 DOUBLE PRECISION NOT NULL,
    detection_coverage    DOUBLE PRECISION NOT NULL,
    false_positive_health DOUBLE PRECISION NOT NULL,
    model_freshness       DOUBLE PRECISION NOT NULL,
    scenario_diversity    DOUBLE PRECISION NOT NULL,
    recorded_at_ms        BIGINT           NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_score_history_tenant_time
    ON immunity_score_history (tenant_id, recorded_at_ms);

CREATE TABLE IF NOT EXISTS llm_cost_log (
    id                SERIAL       PRIMARY KEY,
    tenant_id         VARCHAR(64)  NOT NULL,
    model             VARCHAR(64)  NOT NULL,
    prompt_tokens     INTEGER      NOT NULL DEFAULT 0,
    completion_tokens INTEGER      NOT NULL DEFAULT 0,
    cost_usd          REAL         NOT NULL,
    dag_run_id        VARCHAR(128),
    recorded_at_ms    BIGINT       NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_llm_cost_tenant_time
    ON llm_cost_log (tenant_id, recorded_at_ms);

CREATE TABLE IF NOT EXISTS nps_responses (
    id              SERIAL      PRIMARY KEY,
    tenant_id       VARCHAR(64) NOT NULL,
    score           SMALLINT    NOT NULL,
    label           VARCHAR(16) NOT NULL,
    comment         TEXT        NOT NULL DEFAULT '',
    submitted_at_ms BIGINT      NOT NULL
);
