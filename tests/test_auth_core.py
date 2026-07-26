"""auth 核心：密码哈希往返 + Principal 四态解析。"""

from datetime import timedelta

from symphony.core.auth import hash_password, resolve_principal, verify_password
from symphony.models.session import Session
from symphony.models.user import User
from symphony.store.base import InMemoryStore
from symphony.utils import utc_now


def test_password_hash_roundtrip_and_constant():
    h = hash_password("secret123")
    assert h != "secret123"
    assert verify_password("secret123", h) is True
    assert verify_password("wrong", h) is False


async def _store_with_user(email="u@x.com", admin=False):
    store = InMemoryStore()
    await store.init()
    u = User(email=email, password_hash=hash_password("pw"), is_platform_admin=admin)
    await store.save_user(u)
    return store, u


async def test_resolve_anonymous_dev_when_no_keys(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "")
    monkeypatch.setattr(settings, "admin_api_keys", "")
    store = InMemoryStore()
    await store.init()
    p = resolve_principal({}, store, settings)
    assert p.kind == "anonymous_dev"
    assert p.is_platform_admin is True


async def test_resolve_user_session(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k1:t1")
    store, u = await _store_with_user()
    sess = Session(user_id=u.id, expires_at=utc_now() + timedelta(days=1))
    await store.save_session(sess)
    headers = {"Authorization": f"Bearer {sess.token}"}
    p = resolve_principal(headers, store, settings)
    assert p.kind == "user_session"
    assert p.user.id == u.id
    assert p.is_platform_admin is False


async def test_resolve_expired_session(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k1:t1")
    store, u = await _store_with_user()
    sess = Session(user_id=u.id, expires_at=utc_now() - timedelta(seconds=1))
    await store.save_session(sess)
    p = resolve_principal({"Authorization": f"Bearer {sess.token}"}, store, settings)
    # 过期视为未认证：kind 回退 anonymous_dev 且无 user（认证开启下 is_platform_admin=False）
    assert p.kind == "anonymous_dev"
    assert p.user is None
    assert p.is_platform_admin is False


async def test_resolve_admin_key(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "")
    monkeypatch.setattr(settings, "admin_api_keys", "adm1")
    store = InMemoryStore()
    await store.init()
    p = resolve_principal({"X-API-Key": "adm1"}, store, settings)
    assert p.kind == "admin_key"
    assert p.is_platform_admin is True


async def test_resolve_api_key_bound_tenant(monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k1:t1")
    store = InMemoryStore()
    await store.init()
    p = resolve_principal({"X-API-Key": "k1"}, store, settings)
    assert p.kind == "api_key"
    assert p.tenant_scope == "t1"
    assert p.is_platform_admin is False


async def test_resolve_dev_mode_with_valid_token_returns_user(monkeypatch):
    """开发模式下带有效 token 应解析为 user_session（登录闭环），而非 short-circuit anonymous_dev。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "")
    monkeypatch.setattr(settings, "admin_api_keys", "")

    store = InMemoryStore()
    await store.init()
    u = User(email="dev@x.com", password_hash=hash_password("pw"))
    await store.save_user(u)
    sess = Session(user_id=u.id, expires_at=utc_now() + timedelta(days=1))
    await store.save_session(sess)

    p = resolve_principal({"Authorization": f"Bearer {sess.token}"}, store, settings)
    assert p.kind == "user_session"
    assert p.user is not None and p.user.id == u.id
