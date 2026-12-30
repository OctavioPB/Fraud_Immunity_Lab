-- Each attack run now also sends ordinary payments to the detector. Flagging one is a
-- false alarm.

ALTER TABLE scenario_runs
    ADD COLUMN false_alarms     INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN normal_passed    INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN normal_no_answer INTEGER NOT NULL DEFAULT 0;

ALTER TABLE scenario_outcomes
    ADD COLUMN is_attack BOOLEAN NOT NULL DEFAULT TRUE,
    DROP CONSTRAINT scenario_outcomes_decision_check,
    ADD CONSTRAINT scenario_outcomes_decision_check CHECK (
        decision = 'no_answer'
        OR (is_attack AND decision IN ('caught', 'missed'))
        OR (NOT is_attack AND decision IN ('false_alarm', 'passed'))
    );
