"""依赖注入：单例 Store / Executor，租户上下文解析。

Store 与 Executor 为进程级单例（模块级变量）；
存储后端按配置在 memory / sqlite 间切换，API 层无需改动（依赖抽象）。
"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException

from symphony.config import settings
from symphony.core.executor import Executor, InMemoryExecutor
from symphony.store.base import InMemoryStore, Store
from symphony.tenants.context import set_tenant


def _build_store() -> Store:
    """根据配置选择存储后端（memory | sqlite | postgres）。"""
    if settings.storage_backend == "sqlite":
        from symphony.store.sqlite import SQLiteStore

        return SQLiteStore(settings.sqlite_path)
    if settings.storage_backend == "postgres":
        from symphony.store.sqlite import PostgresStore

        if not settings.database_url:
            raise RuntimeError(
                "DATABASE_URL 未配置；STORAGE_BACKEND=postgres 时需要"
            )
        return PostgresStore(settings.database_url)
    return InMemoryStore()


# 进程级单例
_store: Store = _build_store()
_executor: Executor = InMemoryExecutor(_store)


def get_store() -> Store:
    return _store


def get_executor() -> Executor:
    return _executor


StoreDep = Annotated[Store, Depends(get_store)]
ExecutorDep = Annotated[Executor, Depends(get_executor)]


async def tenant_id(
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-ID")] = None,
) -> str:
    """从请求头解析租户并注入上下文；缺失则拒绝。"""
    if not x_tenant_id:
        raise HTTPException(status_code=400, detail="X-Tenant-ID header required")
    set_tenant(x_tenant_id)
    return x_tenant_id


TenantDep = Annotated[str, Depends(tenant_id)]
