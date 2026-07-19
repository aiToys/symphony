"""API Key 认证测试。"""

import pytest
from fastapi.testclient import TestClient

from symphony.api import deps
from symphony.core.executor import InMemoryExecutor
from symphony.main import app
from symphony.store.base import InMemoryStore

TENANT = {"X-Tenant-ID": "t1"}


@pytest.fixture()
def client_with_auth(monkeypatch):
    """启用认证（注入有效 API key 集合），使用独立内存存储。"""
    monkeypatch.setattr(deps.settings, "api_keys", "secret-key-1,secret-key-2")
    store = InMemoryStore()
    executor = InMemoryExecutor(store)
    app.dependency_overrides[deps.get_store] = lambda: store
    app.dependency_overrides[deps.get_executor] = lambda: executor
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_health_open_without_api_key(client_with_auth):
    """健康检查免认证。"""
    resp = client_with_auth.get("/health")
    assert resp.status_code == 200
    assert resp.json()["auth_enabled"] == "on"


def test_protected_route_rejects_missing_key(client_with_auth):
    resp = client_with_auth.post("/agents", json={"name": "a"}, headers=TENANT)
    assert resp.status_code == 401


def test_protected_route_rejects_wrong_key(client_with_auth):
    resp = client_with_auth.post(
        "/agents", json={"name": "a"}, headers={**TENANT, "X-API-Key": "wrong"}
    )
    assert resp.status_code == 401


def test_protected_route_accepts_valid_key(client_with_auth):
    resp = client_with_auth.post(
        "/agents",
        json={"name": "a", "model": "mock"},
        headers={**TENANT, "X-API-Key": "secret-key-1"},
    )
    assert resp.status_code == 201
