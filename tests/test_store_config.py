"""存储后端配置测试。"""

import pytest


def test_build_store_memory(monkeypatch):
    from symphony.api import deps
    from symphony.store.base import InMemoryStore

    monkeypatch.setattr(deps.settings, "storage_backend", "memory")
    assert isinstance(deps._build_store(), InMemoryStore)


def test_build_store_sqlite(monkeypatch):
    from symphony.api import deps
    from symphony.store.sqlite import SQLiteStore

    monkeypatch.setattr(deps.settings, "storage_backend", "sqlite")
    monkeypatch.setattr(deps.settings, "sqlite_path", ":memory:")
    assert isinstance(deps._build_store(), SQLiteStore)


def test_build_store_postgres_requires_database_url(monkeypatch):
    """postgres 后端未配 DATABASE_URL 时应报清晰错误（无需真实 Postgres 服务）。"""
    from symphony.api import deps

    monkeypatch.setattr(deps.settings, "storage_backend", "postgres")
    monkeypatch.setattr(deps.settings, "database_url", "")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        deps._build_store()
