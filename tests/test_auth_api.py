"""/auth 端点：login / logout / me。"""

import pytest
from helpers import create_user, login


@pytest.fixture(autouse=True)
def _clear_login_failures():
    """每个用例前清空登录失败计数器（模块级单机状态，防测试间污染）。"""
    from symphony.api.routes import auth as auth_mod

    auth_mod._LOGIN_FAILURES.clear()
    yield
    auth_mod._LOGIN_FAILURES.clear()


def test_login_success_returns_token_and_memberships(client, store):
    import asyncio

    from symphony.models.tenant import Tenant

    asyncio.run(store.save_tenant(Tenant(id="t1", name="t1")))
    create_user(store, email="u@x.com", password="password123", tenant="t1")
    resp = client.post("/auth/login", json={"email": "u@x.com", "password": "password123"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "token" in body and body["user"]["email"] == "u@x.com"
    assert any(m["tenant_id"] == "t1" for m in body["memberships"])


def test_login_wrong_password_401(client, store):
    create_user(store, email="u@x.com", password="password123")
    resp = client.post("/auth/login", json={"email": "u@x.com", "password": "wrong"})
    assert resp.status_code == 401


def test_login_unknown_user_401(client, store):
    resp = client.post("/auth/login", json={"email": "nope@x.com", "password": "whatever"})
    assert resp.status_code == 401  # 恒定时间，同样 401


def test_login_disabled_user_403(client, store):
    from symphony.models.user import UserStatus

    u = create_user(store, email="d@x.com", password="password123")
    import asyncio

    asyncio.run(store.save_user(u.model_copy(update={"status": UserStatus.DISABLED})))
    resp = client.post("/auth/login", json={"email": "d@x.com", "password": "password123"})
    assert resp.status_code == 403


def test_me_requires_token(client):
    resp = client.get("/auth/me")
    assert resp.status_code in (401, 403)


def test_me_returns_user(client, store):
    import asyncio

    from symphony.models.tenant import Tenant

    asyncio.run(store.save_tenant(Tenant(id="t1", name="t1")))
    create_user(store, email="u@x.com", password="password123", tenant="t1")
    h = login(client)
    resp = client.get("/auth/me", headers=h)
    assert resp.status_code == 200
    assert resp.json()["user"]["email"] == "u@x.com"


def test_logout_invalidates_token(client, store):
    create_user(store, email="u@x.com", password="password123")
    h = login(client)
    assert client.get("/auth/me", headers=h).status_code == 200
    assert client.post("/auth/logout", headers=h).status_code == 200
    assert client.get("/auth/me", headers=h).status_code == 401


def test_login_rate_limited_after_max_failures(client, store, monkeypatch):
    """同一 email 窗口内失败达上限后返回 429。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "login_max_attempts", 3)
    create_user(store, email="rl@x.com", password="password123")
    body = {"email": "rl@x.com", "password": "wrong"}
    # 前 3 次失败返回 401
    for _ in range(3):
        assert client.post("/auth/login", json=body).status_code == 401
    # 第 4 次被限流
    assert client.post("/auth/login", json=body).status_code == 429


def test_login_rate_limit_does_not_leak_existence(client, store, monkeypatch):
    """限流后无论密码对错一律 429（不泄漏账号是否存在/凭证是否正确）。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "login_max_attempts", 2)
    create_user(store, email="rl2@x.com", password="password123")
    for _ in range(2):
        client.post("/auth/login", json={"email": "rl2@x.com", "password": "wrong"})
    # 已锁定：正确密码也 429（且不签发 token）
    assert (
        client.post(
            "/auth/login", json={"email": "rl2@x.com", "password": "password123"}
        ).status_code
        == 429
    )
    # 不存在的账号同样锁定路径（先累计失败再 429）
    for _ in range(2):
        client.post("/auth/login", json={"email": "ghost@x.com", "password": "wrong"})
    assert (
        client.post("/auth/login", json={"email": "ghost@x.com", "password": "wrong"}).status_code
        == 429
    )


def test_login_success_clears_failure_counter(client, store, monkeypatch):
    """成功登录清零失败计数，之后可继续失败。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "login_max_attempts", 3)
    create_user(store, email="ok@x.com", password="password123")
    # 2 次失败（未达上限 3）
    for _ in range(2):
        client.post("/auth/login", json={"email": "ok@x.com", "password": "wrong"})
    # 成功登录清零
    assert (
        client.post(
            "/auth/login", json={"email": "ok@x.com", "password": "password123"}
        ).status_code
        == 200
    )
    # 再次失败不应立即被限流（计数已重置）
    assert (
        client.post("/auth/login", json={"email": "ok@x.com", "password": "wrong"}).status_code
        == 401
    )


# ---------- 自助改密 POST /auth/password ----------
def test_change_password_success_issues_new_token(client, store):
    """成功改密：返回新 token，旧 token 立即失效，新 token 可用。"""
    create_user(store, email="cp@x.com", password="password123")
    h = login(client, email="cp@x.com")
    old_token = h["Authorization"].removeprefix("Bearer ")
    resp = client.post(
        "/auth/password",
        json={"old_password": "password123", "new_password": "newpassword456"},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    new_token = resp.json()["token"]
    assert new_token != old_token
    # 旧 token 已清场
    assert client.get("/auth/me", headers=h).status_code == 401
    # 新 token 可用，且新密码可登录
    assert (
        client.get("/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    )
    assert (
        client.post(
            "/auth/login", json={"email": "cp@x.com", "password": "newpassword456"}
        ).status_code
        == 200
    )


def test_change_password_wrong_old_401(client, store):
    create_user(store, email="cp2@x.com", password="password123")
    h = login(client, email="cp2@x.com")
    resp = client.post(
        "/auth/password",
        json={"old_password": "wrong-old", "new_password": "newpassword456"},
        headers=h,
    )
    assert resp.status_code == 401


def test_change_password_counts_to_rate_limit(client, store, monkeypatch):
    """旧密码连续错触发 429（复用登录限流计数）。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "login_max_attempts", 3)
    create_user(store, email="cp3@x.com", password="password123")
    h = login(client, email="cp3@x.com")
    body = {"old_password": "wrong", "new_password": "newpassword456"}
    for _ in range(3):
        assert client.post("/auth/password", json=body, headers=h).status_code == 401
    assert client.post("/auth/password", json=body, headers=h).status_code == 429


def test_change_password_disabled_user_403(client, store):
    import asyncio

    from symphony.models.user import UserStatus

    u = create_user(store, email="cp4@x.com", password="password123")
    h = login(client, email="cp4@x.com")
    asyncio.run(store.save_user(u.model_copy(update={"status": UserStatus.DISABLED})))
    # 中间件对 disabled 用户存量 session 直接拒（即时吊销语义）→ 401
    resp = client.post(
        "/auth/password",
        json={"old_password": "password123", "new_password": "newpassword456"},
        headers=h,
    )
    assert resp.status_code in (401, 403)


def test_change_password_validates_min_length(client, store):
    create_user(store, email="cp5@x.com", password="password123")
    h = login(client, email="cp5@x.com")
    resp = client.post(
        "/auth/password",
        json={"old_password": "password123", "new_password": "short"},
        headers=h,
    )
    assert resp.status_code == 422
