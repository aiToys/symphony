"""租户上下文：基于 ContextVar 注入，贯穿单个请求的生命周期。

API 中间件从 `X-Tenant-ID` 请求头解析租户，写入 ContextVar；
后续所有存储 / 执行逻辑读取该上下文，实现行级隔离。
"""

from contextvars import ContextVar

# 当前请求的租户 ID
tenant_id_var: ContextVar[str | None] = ContextVar("tenant_id", default=None)


def set_tenant(tenant_id: str) -> None:
    """设置当前租户上下文。"""
    tenant_id_var.set(tenant_id)


def get_tenant() -> str | None:
    """获取当前租户 ID（可能为 None）。"""
    return tenant_id_var.get()


def require_tenant() -> str:
    """获取当前租户 ID，未设置则抛错。"""
    tenant_id = tenant_id_var.get()
    if tenant_id is None:
        raise RuntimeError("tenant context not set")
    return tenant_id
