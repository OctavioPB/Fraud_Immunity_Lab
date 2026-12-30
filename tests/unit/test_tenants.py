"""Unit tests for tenant provisioning and the /tenants API."""

import base64
import json
import unittest.mock as mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.middleware.auth import ADMIN_SCOPE, JWTAuthMiddleware, create_access_token
from api.routers import auth as auth_router
from api.routers import tenants as router_module
from api.services import tenant_provisioner
from api.services.tenant_provisioner import TenantProvisioner
from tests.unit.fakes import FakeRedis, fake_postgres

_RECORD = {
    "tenant_id": "acme",
    "display_name": "Acme",
    "monthly_llm_budget_usd": 50.0,
    "active": True,
    "created_at_ms": 1,
}


@pytest.fixture
def services():
    """Every service a tenant needs, all healthy."""
    redis = FakeRedis()
    with (
        mock.patch("psycopg2.connect", return_value=fake_postgres([_RECORD])) as pg,
        mock.patch("redis.from_url", return_value=redis),
        mock.patch("neo4j.GraphDatabase.driver") as neo4j,
        mock.patch("pinecone.Pinecone") as pinecone,
        mock.patch("urllib.request.urlopen") as urlopen,
    ):
        urlopen.return_value.__enter__.return_value.status = 200
        yield mock.Mock(
            pg=pg, redis=redis, neo4j=neo4j, pinecone=pinecone, urlopen=urlopen
        )


class TestProvision:
    def test_everything_ready(
        self, services: mock.Mock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(tenant_provisioner, "_AIRFLOW_PASSWORD", "own")
        status = TenantProvisioner().provision("acme-bank", "Acme", 50.0)
        assert status.errors == []
        assert status.fully_provisioned
        assert status.neo4j_constraints_ready
        assert status.pinecone_namespace_ready
        assert status.airflow_variable_set

        services.neo4j.return_value.close.assert_called_once()
        assert services.redis.data["tenant:acme-bank:active"] == "1"
        params = services.pg.return_value.cursor.return_value.execute.call_args.args[1]
        assert params[:3] == ("acme-bank", "Acme", 50.0)
        services.pg.return_value.commit.assert_called_once()

        request = services.urlopen.call_args.args[0]
        assert json.loads(request.data) == {
            "key": "TENANT_ACME_BANK_ID",
            "value": "acme-bank",
        }
        scheme, credentials = request.get_header("Authorization").split()
        assert scheme == "Basic"
        assert base64.b64decode(credentials) == b"admin:own"

    def test_unreachable_neo4j_is_reported(self, services: mock.Mock) -> None:
        services.neo4j.return_value.verify_connectivity.side_effect = OSError("down")
        status = TenantProvisioner().provision("acme", "Acme", 50.0)
        assert not status.neo4j_constraints_ready
        assert not status.fully_provisioned
        assert [e.split()[0] for e in status.errors] == ["Neo4j"]

    def test_one_failure_does_not_stop_the_others(self, services: mock.Mock) -> None:
        services.pg.side_effect = OSError("no database")
        services.pinecone.side_effect = OSError("no key")
        services.urlopen.side_effect = OSError("no Airflow")
        with mock.patch("redis.from_url", side_effect=OSError("no Redis")):
            status = TenantProvisioner().provision("acme", "Acme", 50.0)
        assert len(status.errors) == 4
        assert status.neo4j_constraints_ready
        assert not status.fully_provisioned

    def test_airflow_url_must_be_http(self, services: mock.Mock) -> None:
        with mock.patch.object(
            tenant_provisioner, "_AIRFLOW_API_URL", "file:///etc/passwd"
        ):
            status = TenantProvisioner().provision("acme", "Acme", 50.0)
        assert not status.airflow_variable_set
        services.urlopen.assert_not_called()


class TestRecords:
    def test_list_and_get(self, services: mock.Mock) -> None:
        assert TenantProvisioner().list_tenants() == [_RECORD]
        assert TenantProvisioner().get_tenant("acme") == _RECORD

    def test_unknown_tenant(self, services: mock.Mock) -> None:
        services.pg.return_value = fake_postgres()
        assert TenantProvisioner().get_tenant("nobody") is None

    def test_database_down(self, services: mock.Mock) -> None:
        services.pg.side_effect = OSError("down")
        assert TenantProvisioner().list_tenants() == []
        assert TenantProvisioner().get_tenant("acme") is None

    def test_deactivate_clears_the_active_flag(self, services: mock.Mock) -> None:
        services.redis.data["tenant:acme:active"] = "1"
        assert TenantProvisioner().deactivate("acme") is True
        assert services.redis.data == {}

    def test_deactivate_unknown_tenant(self, services: mock.Mock) -> None:
        services.pg.return_value = fake_postgres(rowcount=0)
        assert TenantProvisioner().deactivate("nobody") is False

    def test_deactivate_with_everything_down(self, services: mock.Mock) -> None:
        services.pg.side_effect = OSError("down")
        with mock.patch("redis.from_url", side_effect=OSError("down")):
            assert TenantProvisioner().deactivate("acme") is False


def _app(*, enforce: bool = True) -> FastAPI:
    app = FastAPI()
    app.add_middleware(JWTAuthMiddleware, enforce=enforce)
    app.include_router(auth_router.router)
    app.include_router(router_module.router)
    return app


class TestAdminOnly:
    @pytest.mark.parametrize(
        ("method", "path"),
        [
            (method, route.path)
            for route in router_module.router.routes
            for method in sorted(route.methods)
        ],
    )
    def test_other_users_are_refused(
        self, services: mock.Mock, method: str, path: str
    ) -> None:
        """Also for their own tenant, and before anything is read or changed."""
        token = create_access_token("analyst", "acme", scopes=["read", "write"])
        response = TestClient(_app()).request(
            method,
            path.format(tenant_id="acme"),
            headers={"Authorization": f"Bearer {token}"},
            json={"tenant_id": "acme", "display_name": "Acme"},
        )
        assert response.status_code == 403
        services.pg.assert_not_called()

    def test_refused_without_auth_middleware(self, services: mock.Mock) -> None:
        app = FastAPI()
        app.include_router(router_module.router)
        assert TestClient(app).get("/tenants").status_code == 403

    @pytest.mark.parametrize(("username", "expected"), [("admin", 200), ("eve", 403)])
    def test_login_decides_access(
        self, services: mock.Mock, username: str, expected: int
    ) -> None:
        client = TestClient(_app())
        users = {"admin": "pw", "eve": "pw"}
        with mock.patch.object(auth_router, "_DEMO_USERS", users):
            body = {"username": username, "password": users[username]}
            login = client.post("/auth/token", json=body)
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        assert client.get("/tenants", headers=headers).status_code == expected

    def test_local_development_without_login(self, services: mock.Mock) -> None:
        assert TestClient(_app(enforce=False)).get("/tenants").status_code == 200


class TestTenantsApi:
    @pytest.fixture
    def client(self, services: mock.Mock) -> TestClient:
        client = TestClient(_app())
        token = create_access_token("admin", "default", scopes=[ADMIN_SCOPE])
        client.headers["Authorization"] = f"Bearer {token}"
        return client

    def test_create(self, client: TestClient) -> None:
        body = {"tenant_id": "acme", "display_name": "Acme"}
        response = client.post("/tenants", json=body)
        assert response.status_code == 201
        assert response.json()["provisioning"]["postgres_record_ready"] is True

    def test_create_without_database(
        self, client: TestClient, services: mock.Mock
    ) -> None:
        services.pg.side_effect = OSError("down")
        body = {"tenant_id": "acme", "display_name": "Acme"}
        assert client.post("/tenants", json=body).status_code == 503

    @pytest.mark.parametrize("tenant_id", ["Acme", "-acme", "a b", "a"])
    def test_create_rejects_bad_ids(self, client: TestClient, tenant_id: str) -> None:
        body = {"tenant_id": tenant_id, "display_name": "Acme"}
        assert client.post("/tenants", json=body).status_code == 422

    def test_read(self, client: TestClient) -> None:
        assert client.get("/tenants").json() == [_RECORD]
        assert client.get("/tenants/acme").json()["display_name"] == "Acme"

    def test_delete(self, client: TestClient, services: mock.Mock) -> None:
        assert client.delete("/tenants/acme").status_code == 204
        services.pg.return_value = fake_postgres(rowcount=0)
        assert client.delete("/tenants/acme").status_code == 404

    def test_spend_and_budget(self, client: TestClient) -> None:
        with mock.patch.object(router_module, "_cost_tracker") as tracker:
            tracker.get_spend_summary.return_value = {"total_usd": 1.0}
            tracker.get_monthly_spend.return_value = 45.0
            tracker.check_budget_alert.return_value = True
            assert client.get("/tenants/acme/spend?days=7").json()["total_usd"] == 1.0
            alert = client.get("/tenants/acme/budget-alert").json()
        tracker.get_spend_summary.assert_called_once_with("acme", days=7)
        assert alert["fraction"] == 0.9
        assert alert["alert_firing"] is True

    @pytest.mark.parametrize("path", ["", "/spend", "/budget-alert"])
    def test_unknown_tenant(
        self, client: TestClient, services: mock.Mock, path: str
    ) -> None:
        services.pg.return_value = fake_postgres()
        assert client.get(f"/tenants/nobody{path}").status_code == 404
