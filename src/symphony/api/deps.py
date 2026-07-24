"""依赖注入：单例 Store / Executor，租户上下文解析。

Store 与 Executor 为进程级单例（模块级变量）；
存储后端按配置在 memory / sqlite 间切换，API 层无需改动（依赖抽象）。
"""

import re
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request

from symphony.config import settings
from symphony.core.executor import Executor, InMemoryExecutor
from symphony.models.tenant import TenantStatus
from symphony.store.base import InMemoryStore, Store
from symphony.utils import ID_RE

# 租户标识格式：1-64 位字母/数字/下划线/连字符，拒绝超长或含特殊字符的输入
_TENANT_RE = re.compile(ID_RE)


def _build_store() -> Store:
    """根据配置选择存储后端（memory | sqlite | postgres）。"""
    if settings.storage_backend == "sqlite":
        from symphony.store.sqlite import SQLiteStore

        return SQLiteStore(settings.sqlite_path)
    if settings.storage_backend == "postgres":
        from symphony.store.sqlite import PostgresStore

        if not settings.database_url:
            raise RuntimeError("DATABASE_URL 未配置；STORAGE_BACKEND=postgres 时需要")
        return PostgresStore(settings.database_url)
    return InMemoryStore()


# 进程级单例
_store: Store = _build_store()
_executor: Executor = InMemoryExecutor(
    _store, settings.max_concurrency, settings.max_concurrency_per_tenant
)


def get_store() -> Store:
    return _store


def get_executor() -> Executor:
    return _executor


StoreDep = Annotated[Store, Depends(get_store)]
ExecutorDep = Annotated[Executor, Depends(get_executor)]


async def tenant_id(
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-ID")] = None,
    store: StoreDep = None,  # type: ignore[assignment]  # StoreDep 含 Depends，运行时由 FastAPI 注入
) -> str:
    """解析租户头并做准入校验：格式合法 + 已注册 + 未禁用。

    严格准入：未注册租户 404（不再隐式创建）；disabled 403（软删除生效）。
    所有路由经 TenantDep 自动获得准入校验，无需逐个改动。
    """
    if not x_tenant_id:
        raise HTTPException(status_code=400, detail="X-Tenant-ID header required")
    if not _TENANT_RE.match(x_tenant_id):
        raise HTTPException(
            status_code=400,
            detail="X-Tenant-ID must be 1-64 chars of [A-Za-z0-9_-]",
        )
    tenant = await store.get_tenant(x_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    if tenant.status == TenantStatus.DISABLED:
        raise HTTPException(status_code=403, detail="tenant disabled")
    return x_tenant_id


TenantDep = Annotated[str, Depends(tenant_id)]


async def require_admin(request: Request) -> None:
    """保护管理面（/tenants）：仅管理 API Key 可访问。

    开发模式（两类 key 均未配置）放行，与全局无认证策略一致，便于零配置 demo。
    """
    if not settings.api_keys_set and not settings.admin_api_keys_set:
        return
    if not getattr(request.state, "admin", False):
        raise HTTPException(status_code=403, detail="admin api key required")


AdminDep = Annotated[None, Depends(require_admin)]
