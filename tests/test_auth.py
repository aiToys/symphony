"""API Key 认证测试。"""

import pytest
from fastapi.testclient import TestClient
from helpers import ensure_tenant, seed_test_tenants

from symphony.api import deps
from symphony.core.executor import InMemoryExecutor
from symphony.main import app
from symphony.store.base import InMemoryStore

TENANT = {"X-Tenant-ID": "t1"}


@pytest.fixture()
def client_with_auth(monkeypatch):
    """启用认证（注入有效 API key 集合），使用独立内存存储。

    用未绑定 key 测基础认证，故显式开启 allow_unbound_key（生产默认关闭）。
    """
    monkeypatch.setattr(deps.settings, "api_keys", "secret-key-1,secret-key-2")
    monkeypatch.setattr(deps.settings, "allow_unbound_key", True)
    store = InMemoryStore()
    executor = InMemoryExecutor(store)
    app.dependency_overrides[deps.get_store] = lambda: store
    app.dependency_overrides[deps.get_executor] = lambda: executor
    # 严格准入：预建测试用租户（t1/t2/tenant-a/tenant-b 等）
    seed_test_tenants(store)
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


@pytest.fixture()
def client_with_bound_keys(monkeypatch):
    """启用绑定租户的认证：key-a 绑 t1，key-b 绑 t2，key-free 不绑定。"""
    monkeypatch.setattr(deps.settings, "api_keys", "key-a:t1,key-b:t2,key-free")
    store = InMemoryStore()
    executor = InMemoryExecutor(store)
    app.dependency_overrides[deps.get_store] = lambda: store
    app.dependency_overrides[deps.get_executor] = lambda: executor
    seed_test_tenants(store)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_bound_key_matches_its_tenant(client_with_bound_keys):
    """key-a 绑 t1，带正确 X-Tenant-ID=t1 → 通过。"""
    resp = client_with_bound_keys.post(
        "/agents",
        json={"name": "a", "model": "mock"},
        headers={"X-Tenant-ID": "t1", "X-API-Key": "key-a"},
    )
    assert resp.status_code == 201


def test_bound_key_rejects_other_tenant(client_with_bound_keys):
    """key-a 绑 t1，却访问 t2 → 403（防 key 改 header 跨租户越权）。"""
    resp = client_with_bound_keys.post(
        "/agents",
        json={"name": "a", "model": "mock"},
        headers={"X-Tenant-ID": "t2", "X-API-Key": "key-a"},
    )
    assert resp.status_code == 403


def test_unbound_key_rejected_by_default(client_with_bound_keys):
    """未绑定 key（裸 key-free）默认拒绝：防"裸 key 泄露即超级权限"。"""
    resp = client_with_bound_keys.post(
        "/agents",
        json={"name": "a", "model": "mock"},
        headers={"X-Tenant-ID": "t1", "X-API-Key": "key-free"},
    )
    assert resp.status_code == 403


def test_unbound_key_allowed_when_opted_in(monkeypatch):
    """显式开启 ALLOW_UNBOUND_KEY 后，未绑定 key 可访问任意租户（兼容旧模式）。"""
    monkeypatch.setattr(deps.settings, "api_keys", "key-free")
    monkeypatch.setattr(deps.settings, "allow_unbound_key", True)
    store = InMemoryStore()
    executor = InMemoryExecutor(store)
    app.dependency_overrides[deps.get_store] = lambda: store
    app.dependency_overrides[deps.get_executor] = lambda: executor
    seed_test_tenants(store)
    ensure_tenant(store, "t3")
    with TestClient(app) as c:
        for tenant in ("t1", "t2", "t3"):
            resp = c.post(
                "/agents",
                json={"name": "a", "model": "mock"},
                headers={"X-Tenant-ID": tenant, "X-API-Key": "key-free"},
            )
            assert resp.status_code == 201, f"tenant={tenant} 应通过"
    app.dependency_overrides.clear()


def test_parse_api_keys_format():
    """parse_api_keys 正确解析 'key:tenant' 绑定与无冒号的自由 key。"""
    from symphony.config import Settings

    s = Settings(api_keys="ka:tenant-a, kb:tenant-b ,kc,")
    assert s.parse_api_keys() == {"ka": "tenant-a", "kb": "tenant-b", "kc": None}
