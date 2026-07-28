"""权限依赖：tenant_id 成员校验 + require_platform_admin + require_owner。"""

import pytest
from fastapi import HTTPException, Request

from symphony.api.deps import require_owner, require_platform_admin, tenant_id
from symphony.core.auth import Principal
from symphony.models.membership import Membership, Role
from symphony.models.tenant import Tenant
from symphony.models.user import User
from symphony.store.base import InMemoryStore


def _req(principal: Principal, tenant_id: str = "t1") -> Request:
    """构造测试用 Request：注入 principal + path_params（供 require_owner 读取）。"""
    req = Request({"type": "http", "path_params": {"tenant_id": tenant_id}})
    req.state.principal = principal
    return req


async def _store_with_member():
    """建 store + 用户 u（t1 的 member）+ 预建 t1/t2 租户。"""
    store = InMemoryStore()
    await store.init()
    await store.save_tenant(Tenant(id="t1", name="t1"))
    await store.save_tenant(Tenant(id="t2", name="t2"))
    u = User(email="m@x.com", password_hash="h")
    await store.save_user(u)
    await store.save_membership(Membership(tenant_id="t1", user_id=u.id, role=Role.MEMBER))
    return store, u


async def test_tenant_id_rejects_non_member(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")  # 开启认证
    store, u = await _store_with_member()
    principal = Principal(kind="user_session", user=u, is_platform_admin=False)
    req = _req(principal)
    # u 不是 t2 的成员
    with pytest.raises(HTTPException) as exc:
        await tenant_id(req, "t2", store)
    assert exc.value.status_code == 403


async def test_tenant_id_accepts_member(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")  # 开启认证
    store, u = await _store_with_member()
    principal = Principal(kind="user_session", user=u, is_platform_admin=False)
    req = _req(principal)
    assert await tenant_id(req, "t1", store) == "t1"


async def test_require_platform_admin_allows_admin_key():
    p = Principal(kind="admin_key", user=None, is_platform_admin=True)
    await require_platform_admin(_req(p))  # 不抛


async def test_require_platform_admin_rejects_user(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")  # 开启认证
    u = User(email="a@x.com", password_hash="h")
    p = Principal(kind="user_session", user=u, is_platform_admin=False)
    with pytest.raises(HTTPException) as exc:
        await require_platform_admin(_req(p))
    assert exc.value.status_code == 403


async def test_require_owner_rejects_member(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")  # 开启认证
    store, u = await _store_with_member()
    p = Principal(kind="user_session", user=u, is_platform_admin=False)
    with pytest.raises(HTTPException) as exc:
        await require_owner(_req(p), store)
    assert exc.value.status_code == 403


async def test_require_owner_rejects_api_key(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")  # 开启认证
    store, _ = await _store_with_member()
    p = Principal(kind="api_key", user=None, is_platform_admin=False, tenant_scope="t1")
    with pytest.raises(HTTPException) as exc:
        await require_owner(_req(p), store)
    assert exc.value.status_code == 403


async def test_require_owner_allows_owner(monkeypatch):
    """owner 角色的 user_session 应放行。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")
    store = InMemoryStore()
    await store.init()
    await store.save_tenant(Tenant(id="t1", name="t1"))
    u = User(email="o@x.com", password_hash="h")
    await store.save_user(u)
    await store.save_membership(Membership(tenant_id="t1", user_id=u.id, role=Role.OWNER))
    p = Principal(kind="user_session", user=u, is_platform_admin=False)
    await require_owner(_req(p), store)  # 不抛


async def test_require_owner_allows_platform_admin(monkeypatch):
    """平台超管豁免。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")
    store, _ = await _store_with_member()
    p = Principal(kind="user_session", user=None, is_platform_admin=True)
    await require_owner(_req(p), store)  # 不抛


def test_current_principal_fallback_is_least_privilege():
    """未走中间件的请求（异常/测试路径）fallback 必须是最小权限非超管。"""
    from symphony.api.deps import current_principal

    req = Request({"type": "http", "path_params": {}})  # 不写 state.principal
    p = current_principal(req)
    assert p.kind == "anonymous_dev"
    assert p.is_platform_admin is False


async def test_require_owner_tenant_not_found_returns_404(monkeypatch):
    """tenant 不存在返 404（精确错误码，而非笼统 403 owner role required）。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k:t1")  # 开启认证
    store = InMemoryStore()
    await store.init()
    u = User(email="o@x.com", password_hash="h")
    await store.save_user(u)
    p = Principal(kind="user_session", user=u, is_platform_admin=False)
    with pytest.raises(HTTPException) as exc:
        await require_owner(_req(p, "ghost-tenant"), store)
    assert exc.value.status_code == 404
