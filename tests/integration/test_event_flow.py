"""
Sprint 11 gate: one event of each type travels from the producer through Kafka
into Neo4j, and nothing lands in the dead-letter topics.

Needs Kafka, Schema Registry, Neo4j and PostgreSQL, seeded and migrated:
    FIL_INTEGRATION=1 pytest tests/integration/test_event_flow.py -m integration
"""

import os
import subprocess
import sys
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


def test_two_tenants_can_share_ids_without_mixing_data() -> None:
    from ml.embeddings.pii_tokenizer import PIITokenizer
    from ml.graph.community_detection import CommunityDetector, FraudRing
    from ml.graph.graph_ingestion import BatchBackfillLoader, GraphIngestionConsumer
    from ml.graph.schema import GraphDB

    run = uuid.uuid4().hex[:8]
    tenants = [f"it-{run}-a", f"it-{run}-b"]
    tokenizer = PIITokenizer(secret=b"integration-test")
    now_ms = int(time.time() * 1000)

    def transaction(kind: str) -> dict:
        return {
            "transaction_id": f"tx-{kind}-{run}",
            "account_id": f"sender-{run}",
            "amount": 10.0,
            "currency": "USD",
            "merchant_id": f"shop-{run}",
            "timestamp": now_ms,
            "channel": "wire",
            "metadata": {
                "receiver_account_id": f"receiver-{run}",
                "synthetic": "true",
                "origin": "red_team",
            },
        }

    def login(account: str) -> dict:
        return {
            "session_id": f"session-{account}-{run}",
            "account_id": f"{account}-{run}",
            "ip_address": f"ip-{run}",
            "device_id": f"device-{run}",
            "os": "Android 14",
            "app_version": "1.0",
            "timestamp": now_ms,
            "success": True,
            "metadata": {"synthetic": "true", "device_id": f"device-{run}"},
        }

    driver = GraphDB.get_driver()
    try:
        for tenant in tenants:
            consumer = GraphIngestionConsumer(
                driver=driver, tokenizer=tokenizer, tenant_id=tenant
            )
            assert consumer.write_transaction(transaction("live"))
            loader = BatchBackfillLoader(
                driver=driver, tokenizer=tokenizer, tenant_id=tenant
            )
            result = loader.load_segment("retail_banking", [transaction("batch")])
            assert result["errors"] == 0
            for account in ("sender", "receiver"):
                assert consumer.write_login(login(account))

        members = [
            tokenizer.tokenize(f"sender-{run}"),
            tokenizer.tokenize(f"receiver-{run}"),
        ]
        detector = CommunityDetector(driver=driver)
        signals = detector._fetch_cluster_signals(members, now_ms - 1000, tenants[0])
        ring = FraudRing(
            ring_id=f"ring-{run}",
            community_id=1,
            member_account_ids=members,
            risk_score=0.9,
            signals=["unidirectional_flow"],
            total_flow=20.0,
            unidirectional_ratio=1.0,
            shared_ip_count=0,
            shared_device_count=0,
            synthetic=True,
            tenant_id=tenants[0],
        )
        detector._persist_fraud_ring(ring)

        counts = GraphDB.run_query(
            driver,
            """
            MATCH (n) WHERE n.tenant_id IN $tenants AND NOT n:FraudRing
            RETURN n.tenant_id AS tenant, labels(n)[0] AS label, count(*) AS total
            """,
            {"tenants": tenants},
        )
        owners = GraphDB.run_query(
            driver,
            """
            MATCH (r:FraudRing {ring_id: $ring_id})-[:INCLUDES]->(a:Account)
            RETURN r.tenant_id AS ring, collect(a.tenant_id) AS members
            """,
            {"ring_id": ring.ring_id},
        )
    finally:
        driver.close()

    totals = {(row["tenant"], row["label"]): row["total"] for row in counts}
    expected = {"Account": 2, "Merchant": 1, "Device": 1, "Transaction": 2}
    assert totals == {
        (tenant, label): total
        for tenant in tenants
        for label, total in expected.items()
    }
    assert owners == [{"ring": tenants[0], "members": [tenants[0]] * 2}]
    # Two transfers in this tenant only; the other tenant has the same IDs
    assert signals["total_flow"] == 20.0
    assert signals["edge_count"] == 2
    assert signals["shared_ip_count"] == 1
    assert signals["shared_device_count"] == 1


def test_ring_is_detected_and_returned_by_the_api() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import JWTAuthMiddleware, create_access_token
    from api.routers.fraud_rings import router
    from ml.embeddings.pii_tokenizer import PIITokenizer
    from ml.graph.community_detection import CommunityDetector
    from ml.graph.graph_ingestion import GraphIngestionConsumer
    from ml.graph.schema import GraphDB

    run = uuid.uuid4().hex[:8]
    tenant, other_tenant = f"it-{run}-a", f"it-{run}-b"
    tokenizer = PIITokenizer(secret=b"integration-test")
    now_ms = int(time.time() * 1000)

    def transaction(sender: str, receiver: str | None, number: int) -> dict:
        metadata = {"synthetic": "true", "origin": "red_team"}
        if receiver:
            metadata["receiver_account_id"] = receiver
        return {
            "transaction_id": f"tx-{run}-{number}",
            "account_id": sender,
            "amount": 100.0,
            "currency": "USD",
            "merchant_id": f"shop-{run}",
            "timestamp": now_ms,
            "channel": "wire",
            "metadata": metadata,
        }

    # Money moves one way through four accounts. There are no logins or devices.
    chain = [f"mule-{run}-{i}" for i in range(4)]
    events = [
        transaction(a, b, i)
        for i, (a, b) in enumerate(zip(chain, chain[1:], strict=False))
    ]
    # Unrelated customers of one shop are not a ring
    events += [transaction(f"shopper-{run}-{i}", None, 10 + i) for i in range(5)]

    driver = GraphDB.get_driver()
    try:
        consumer = GraphIngestionConsumer(
            driver=driver, tokenizer=tokenizer, tenant_id=tenant
        )
        assert all(consumer.write_transaction(event) for event in events)
        detector = CommunityDetector(driver=driver)
        summary = detector.detect(window_days=1)
        assert summary["rings_persisted"] == summary["rings_detected"] >= 1
        detector.detect(window_days=1)  # a repeat run must not add a second ring
    finally:
        driver.close()

    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(router)
    client = TestClient(app)

    def rings(tenant_id: str) -> list[dict]:
        token = create_access_token(subject="test", tenant_id=tenant_id)
        response = client.get(
            "/fraud-rings", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200
        return response.json()["rings"]

    [ring] = rings(tenant)
    assert sorted(ring["member_ids"]) == sorted(tokenizer.tokenize(a) for a in chain)
    assert ring["signals"] == ["unidirectional_flow", "synthetic_injection"]
    assert ring["detected_at_ms"] >= now_ms
    assert rings(other_tenant) == []


def test_high_risk_ring_reaches_the_live_alert_feed() -> None:
    import redis
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.middleware.auth import JWTAuthMiddleware, create_access_token
    from api.routers.alerts import router
    from ml.embeddings.pii_tokenizer import PIITokenizer
    from ml.graph.community_detection import CommunityDetector
    from ml.graph.graph_ingestion import GraphIngestionConsumer
    from ml.graph.schema import GraphDB

    run = uuid.uuid4().hex[:8]
    tenant = f"it-{run}"
    now_ms = int(time.time() * 1000)
    metadata = {"synthetic": "true", "origin": "red_team"}
    chain = [f"mule-{run}-{i}" for i in range(4)]

    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware)
    app.include_router(router)
    client = TestClient(app)
    login = create_access_token(subject="test", tenant_id=tenant)
    ticket = client.post(
        "/ws/ticket", headers={"Authorization": f"Bearer {login}"}
    ).json()["ticket"]

    store = redis.from_url(os.environ["REDIS_URL"])
    forwarder = subprocess.Popen([sys.executable, "-m", "ingestion.run", "alerts"])
    driver = GraphDB.get_driver()
    try:
        with client.websocket_connect(f"/ws/alerts?ticket={ticket}") as feed:
            assert feed.receive_json() == {"type": "ready"}

            consumer = GraphIngestionConsumer(
                driver=driver,
                tokenizer=PIITokenizer(secret=b"integration-test"),
                tenant_id=tenant,
            )
            for i, (sender, receiver) in enumerate(zip(chain, chain[1:], strict=False)):
                assert consumer.write_transaction(
                    {
                        "transaction_id": f"tx-{run}-{i}",
                        "account_id": sender,
                        "amount": 100.0,
                        "currency": "USD",
                        "merchant_id": "none",
                        "timestamp": now_ms,
                        "channel": "wire",
                        "metadata": {**metadata, "receiver_account_id": receiver},
                    }
                )
            # Three shared IP addresses raise the score above the alert threshold
            for ip in range(3):
                for account in chain:
                    assert consumer.write_login(
                        {
                            "session_id": f"{account}-{ip}",
                            "account_id": account,
                            "ip_address": f"ip-{run}-{ip}",
                            "timestamp": now_ms,
                            "metadata": metadata,
                        }
                    )
            CommunityDetector(driver=driver).detect(window_days=1)

            deadline = time.time() + 30
            while not store.xlen(f"alerts:{tenant}"):
                assert time.time() < deadline, "the alert never reached Redis"
                time.sleep(0.2)
            alert = feed.receive_json()
    finally:
        forwarder.terminate()
        forwarder.wait(timeout=10)
        driver.close()

    assert alert["tenant_id"] == tenant
    assert alert["attack_type"] == "fraud_ring"
    assert alert["severity"] == "high"
    assert alert["synthetic"] is True
    assert alert["member_count"] == 4
    assert store.xlen(f"alerts:{tenant}") == 1


def test_seeding_again_replaces_demo_data_and_keeps_real_data() -> None:
    from api.routers.admin import _seed_neo4j
    from ml.graph.schema import GraphDB

    tenant, other = (f"it-{uuid.uuid4().hex[:8]}" for _ in range(2))
    driver = GraphDB.get_driver()

    def totals(tenant_id: str) -> dict[str, int]:
        rows = GraphDB.run_query(
            driver,
            "MATCH (n {tenant_id: $tenant}) "
            "RETURN labels(n)[0] AS label, count(*) AS n",
            {"tenant": tenant_id},
        )
        return {row["label"]: row["n"] for row in rows}

    try:
        # A detected ring, and demo data from before the `demo` flag existed
        GraphDB.run_query(
            driver,
            """
            CREATE (:FraudRing {tenant_id: $tenant, ring_id: $real, risk_score: 0.9})
                   -[:INCLUDES]->(:Account {tenant_id: $tenant, account_id: 'real'})
            CREATE (:FraudRing {tenant_id: $tenant, ring_id: 'ring-old'})
                   -[:INCLUDES]->(:Account {
                     tenant_id: $tenant, account_id: 'old', created_at_ms: 1
                   })
            """,
            {"tenant": tenant, "real": str(uuid.uuid4())},
        )
        _seed_neo4j(other)
        for _ in range(2):
            _seed_neo4j(tenant)
        assert totals(tenant) == {"FraudRing": 5 + 1, "Account": 20 + 1}
        assert totals(other) == {"FraudRing": 5, "Account": 20}
    finally:
        driver.close()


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
