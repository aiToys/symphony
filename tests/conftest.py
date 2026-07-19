"""测试 fixture：为每个测试注入独立的内存 Store / Executor，避免状态泄漏。"""

import pytest
from fastapi.testclient import TestClient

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
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def tenant_headers():
    return {"X-Tenant-ID": "tenant-test"}


@pytest.fixture()
def other_tenant_headers():
    return {"X-Tenant-ID": "tenant-other"}
