"""依赖注入：单例 Store / Executor，租户上下文解析。

Store 与 Executor 为进程级单例（模块级变量）；
存储后端按配置在 memory / sqlite 间切换，API 层无需改动（依赖抽象）。
"""

import re
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request

from symphony.config import settings
from symphony.core.auth import Principal
from symphony.core.executor import Executor, InMemoryExecutor
from symphony.models.membership import Role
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


def current_principal(request: Request) -> Principal:
    """取中间件写入的 Principal（fallback 为最小权限 anonymous_dev）。

    中间件总会写入 ``request.state.principal``；此 fallback 仅在异常/测试
    路径触发，按最小权限原则默认**非超管**。开发模式（无 key）放行由各
    ``require_*`` 依赖的 ``kind == "anonymous_dev" and not _auth_enabled()``
    分支处理，不依赖此处的 ``is_platform_admin``——避免任何未走中间件的
    路径意外获得超管权限（防御式默认）。
    """
    return getattr(request.state, "principal", None) or Principal(
        kind="anonymous_dev", user=None, is_platform_admin=False
    )


def _auth_enabled() -> bool:
    """认证是否开启（任一类 key 配置即开启）。"""
    return bool(settings.api_keys_set or settings.admin_api_keys_set)


async def tenant_id(
    request: Request,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-ID")] = None,
    store: StoreDep = None,  # type: ignore[assignment]  # StoreDep 含 Depends，运行时由 FastAPI 注入
) -> str:
    """解析租户头 + 准入校验（格式/存在/未禁用）+ 成员校验。

    成员校验仅 user_session 模式触发：超管豁免；api_key 沿用 L1 绑定校验
    （中间件已做绑定一致性）；anonymous_dev 放行。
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

    principal = current_principal(request)
    if principal.kind == "user_session" and not principal.is_platform_admin:
        m = await store.get_membership(x_tenant_id, principal.user.id)  # type: ignore[union-attr]
        if m is None:
            raise HTTPException(status_code=403, detail="not a member of this tenant")
    return x_tenant_id


TenantDep = Annotated[str, Depends(tenant_id)]


async def require_platform_admin(request: Request) -> None:
    """保护跨租户治理（/tenants、/users）：超管用户 token 或 admin key。

    开发模式（两类 key 均未配）放行，兼容零配置 demo。
    """
    principal = current_principal(request)
    if principal.kind == "anonymous_dev" and not _auth_enabled():
        return
    if principal.is_platform_admin:
        return
    raise HTTPException(status_code=403, detail="platform admin required")


PlatformAdminDep = Annotated[None, Depends(require_platform_admin)]


async def require_owner(request: Request, store: StoreDep) -> None:  # type: ignore[assignment]
    """保护本租户成员管理：owner 用户或平台超管。

    api_key / anonymous_dev(认证开启) 拒绝——成员管理只接受人登录。
    租户 id 经 ``request.path_params["tenant_id"]`` 读取（路由声明该路径参数）。
    """
    principal = current_principal(request)
    if principal.kind == "anonymous_dev" and not _auth_enabled():
        return
    if principal.is_platform_admin:
        return
    if principal.kind != "user_session" or principal.user is None:
        raise HTTPException(status_code=403, detail="member management requires user login")
    tid = request.path_params.get("tenant_id", "")
    tenant = await store.get_tenant(tid)
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    if tenant.status == TenantStatus.DISABLED:
        raise HTTPException(status_code=403, detail="tenant disabled")
    m = await store.get_membership(tid, principal.user.id)
    if m is None or m.role != Role.OWNER:
        raise HTTPException(status_code=403, detail="owner role required")


OwnerDep = Annotated[None, Depends(require_owner)]


async def purge_agent_reference(store: Store, tenant: str, field: str, removed_id: str) -> None:
    """删除租户资源后，级联清理 agent 的引用列表（避免悬空 id 残留）。

    ``field`` 为 ``AgentConfig`` 上的引用列表属性名（mcp_server_ids / webhook_tool_ids）。
    只重写引用了 ``removed_id`` 的 agent，避免全量写放大。
    """
    for agent in await store.list_agents(tenant):
        refs = getattr(agent, field)
        if removed_id in refs:
            setattr(agent, field, [i for i in refs if i != removed_id])
            await store.save_agent(agent)
