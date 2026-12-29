"""
Sprint 11 gate: one event of each type travels from the producer through Kafka
into Neo4j, and nothing lands in the dead-letter topics.

Needs Kafka, Schema Registry, Neo4j and PostgreSQL, seeded and migrated:
    FIL_INTEGRATION=1 pytest tests/integration/test_event_flow.py -m integration
"""

import os
import time
import uuid

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.getenv("FIL_INTEGRATION"), reason="set FIL_INTEGRATION=1 to run"
    ),
]


def _topic_size(topic: str) -> int:
    from confluent_kafka import Consumer, TopicPartition

    consumer = Consumer(
        {
            "bootstrap.servers": os.environ["KAFKA_BOOTSTRAP_SERVERS"],
            "group.id": f"size-{uuid.uuid4()}",
        }
    )
    try:
        metadata = consumer.list_topics(topic, timeout=10).topics[topic]
        offsets = [
            consumer.get_watermark_offsets(TopicPartition(topic, p), timeout=10)
            for p in metadata.partitions
        ]
        return sum(high - low for low, high in offsets)
    finally:
        consumer.close()


def test_each_event_type_reaches_the_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    from ingestion.producers.synthetic_producer import SyntheticProducer
    from ml.embeddings.pii_tokenizer import PIITokenizer
    from ml.graph.graph_ingestion import GraphIngestionConsumer
    from ml.graph.schema import GraphDB

    monkeypatch.setenv("SYNTHETIC_INJECTION_DRY_RUN", "false")
    topics = ["transactions", "logins", "devices"]
    dead_before = [_topic_size(f"{t}.dead_letter") for t in topics]
    backlog = sum(_topic_size(t) for t in topics)

    account = f"it-{uuid.uuid4()}"
    producer = SyntheticProducer()
    tx = producer.produce_transaction(account_id=account, amount=12.5)
    login = producer.produce_login(account_id=account, success=True)
    device = producer.produce_device(account_id=account)
    producer.flush()
    assert producer.stats.errors == 0

    tenant = f"it-{uuid.uuid4().hex[:8]}"  # new tenant means a new consumer group
    tokenizer = PIITokenizer(secret=b"integration-test")
    stats = GraphIngestionConsumer(tokenizer=tokenizer, tenant_id=tenant).run(
        max_messages=backlog + 3
    )
    assert stats.dlq_sent == 0

    token = tokenizer.tokenize(account)
    driver = GraphDB.get_driver()
    try:
        row = GraphDB.run_query(
            driver,
            """
            MATCH (a:Account {account_id: $token, tenant_id: $tenant})
            OPTIONAL MATCH (a)-[s:SENT_TO {transaction_id: $tx}]->()
            OPTIONAL MATCH (a)-[l:LOGGED_IN_FROM {session_id: $session}]->()
            OPTIONAL MATCH (a)-[:USED_DEVICE]->(d:Device)
            RETURN s.amount AS amount, s.synthetic AS synthetic,
                   l.success AS login, collect(DISTINCT d.device_id) AS devices
            """,
            {
                "token": token,
                "tenant": tenant,
                "tx": tx["transaction_id"],
                "session": login["session_id"],
            },
        )[0]
    finally:
        driver.close()

    assert row["amount"] == 12.5
    assert row["synthetic"] is True
    assert row["login"] is True
    assert row["devices"] == [device["device_id"]]
    assert [_topic_size(f"{t}.dead_letter") for t in topics] == dead_before


def test_score_history_can_be_written_and_read() -> None:
    from api.schemas.immunity_score import ScoreComponents
    from api.services.score_calculator import ScoreCalculator

    calculator = ScoreCalculator(pg_conn_string=os.environ["DATABASE_URL"])
    tenant = f"it-{uuid.uuid4().hex[:8]}"
    components = ScoreComponents(
        detection_coverage=0.5,
        false_positive_health=0.9,
        model_freshness=1.0,
        scenario_diversity=0.4,
    )
    calculator._persist_score(tenant, 71.0, components, int(time.time() * 1000))
    assert [row["score"] for row in calculator.get_history(tenant)] == [71.0]
