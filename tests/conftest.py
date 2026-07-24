"""测试 fixture：为每个测试注入独立的内存 Store / Executor，避免状态泄漏。"""

import pytest
from fastapi.testclient import TestClient
from helpers import seed_test_tenants

from symphony.api import deps
from symphony.core.executor import InMemoryExecutor
from symphony.main import app
from symphony.store.base import InMemoryStore


@pytest.fixture()
def client():
    store = InMemoryStore()
    executor = InMemoryExecutor(store)
    app.dependency_overrides[deps.get_store] = lambda: store
    app.dependency_overrides[deps.get_executor] = lambda: executor
    # 严格准入：预建测试常用租户，业务测试无需逐个改动
    seed_test_tenants(store)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def store(client):
    """暴露当前测试注入的 store（需直接操作存储时用，如验证侧效应）。"""
    return app.dependency_overrides[deps.get_store]()


@pytest.fixture()
def tenant_headers():
    return {"X-Tenant-ID": "tenant-test"}


@pytest.fixture()
def other_tenant_headers():
    return {"X-Tenant-ID": "tenant-other"}
