-- What the detector decided about each injected attack. The Immunity Score's recall
-- figures come from these tables; Redis only holds the latest totals.

CREATE TABLE scenario_runs (
    tenant_id      VARCHAR(64)  NOT NULL,
    scenario_id    VARCHAR(64)  NOT NULL,
    attack_type    VARCHAR(64)  NOT NULL,
    detector       VARCHAR(64)  NOT NULL,
    dag_run_id     VARCHAR(250),
    caught         INTEGER      NOT NULL,
    missed         INTEGER      NOT NULL,
    no_answer      INTEGER      NOT NULL,
    injected_at_ms BIGINT       NOT NULL,
    PRIMARY KEY (tenant_id, scenario_id)
);
CREATE INDEX idx_scenario_runs_type_time
    ON scenario_runs (tenant_id, attack_type, injected_at_ms);

CREATE TABLE scenario_outcomes (
    tenant_id      VARCHAR(64)  NOT NULL,
    scenario_id    VARCHAR(64)  NOT NULL,
    transaction_id VARCHAR(64)  NOT NULL,
    decision       VARCHAR(16)  NOT NULL
        CHECK (decision IN ('caught', 'missed', 'no_answer')),
    latency_ms     INTEGER      NOT NULL,
    PRIMARY KEY (tenant_id, scenario_id, transaction_id),
    FOREIGN KEY (tenant_id, scenario_id)
        REFERENCES scenario_runs (tenant_id, scenario_id) ON DELETE CASCADE
);
