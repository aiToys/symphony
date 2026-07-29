"""/users + memberships + tenants 权限矩阵。"""

import asyncio

from helpers import create_user, login

from symphony.models.tenant import Tenant


def _seed_tenant(store, tid):
    asyncio.run(store.save_tenant(Tenant(id=tid, name=tid)))


def test_create_user_requires_platform_admin_devmode_allows(client, store):
    """开发模式（admin_api_keys 为空）放行 /users 写入 -> 201。"""
    from symphony.config import settings

    # client fixture 默认开发模式（admin_api_keys == ""）；显式 pin 以避免被其他测试影响
    settings.admin_api_keys = ""
    resp = client.post("/users", json={"email": "new@x.com", "password": "password123"})
    assert resp.status_code == 201


def test_create_user_rejects_unauthenticated_when_auth_on(client, store, monkeypatch):
    """启用认证（admin_api_keys 非空）后，无有效凭证访问 /users 应被拒（401/403）。"""
    from symphony.config import settings

    monkeypatch.setattr(settings, "admin_api_keys", "super-admin-key")
    monkeypatch.setattr(settings, "api_keys", "k1:t1")
    resp = client.post("/users", json={"email": "x@y.com", "password": "password123"})
    assert resp.status_code in (401, 403)


def test_list_users(client, store):
    create_user(store, email="a@x.com", password="password123")
    resp = client.get("/users")
    assert resp.status_code == 200
    assert any(u["email"] == "a@x.com" for u in resp.json())


def test_create_tenant_with_owner(client, store):
    create_user(store, email="own@x.com", password="password123")
    resp = client.post("/tenants", json={"id": "tacme", "name": "Acme", "owner_email": "own@x.com"})
    assert resp.status_code == 201
    # owner membership 已建
    m = asyncio.run(
        store.get_membership("tacme", asyncio.run(store.get_user_by_email("own@x.com")).id)
    )
    assert m is not None and m.role.value == "owner"


def test_memberships_require_owner_not_member(client, store):
    _seed_tenant(store, "t1")
    create_user(store, email="owner@x.com", password="password123", tenant="t1")  # 默认 MEMBER
    # 把 owner@x.com 提为 owner
    from symphony.models.membership import Membership, Role

    u = asyncio.run(store.get_user_by_email("owner@x.com"))
    asyncio.run(store.save_membership(Membership(tenant_id="t1", user_id=u.id, role=Role.OWNER)))
    create_user(store, email="mem@x.com", password="password123", tenant="t1", role=Role.MEMBER)

    owner_h = login(client, email="owner@x.com")
    member_h = login(client, email="mem@x.com")

    # owner 可列
    assert client.get("/tenants/t1/memberships", headers=owner_h).status_code == 200
    # member 403
    assert client.get("/tenants/t1/memberships", headers=member_h).status_code == 403


def test_owner_can_add_and_update_member(client, store):
    _seed_tenant(store, "t1")
    create_user(store, email="owner@x.com", password="password123", tenant="t1")
    from symphony.models.membership import Membership, Role

    u = asyncio.run(store.get_user_by_email("owner@x.com"))
    asyncio.run(store.save_membership(Membership(tenant_id="t1", user_id=u.id, role=Role.OWNER)))
    create_user(store, email="mem@x.com", password="password123")  # 不挂 t1
    h = login(client, email="owner@x.com")

    # 邀请
    resp = client.post(
        "/tenants/t1/memberships", json={"user_email": "mem@x.com", "role": "member"}, headers=h
    )
    assert resp.status_code == 201
    # 改角色
    mem = asyncio.run(store.get_user_by_email("mem@x.com"))
    resp = client.patch(f"/tenants/t1/memberships/{mem.id}", json={"role": "owner"}, headers=h)
    assert resp.status_code == 200
    assert asyncio.run(store.get_membership("t1", mem.id)).role.value == "owner"
    # 移除（204，与其他资源 DELETE 一致）
    assert client.delete(f"/tenants/t1/memberships/{mem.id}", headers=h).status_code == 204
    assert asyncio.run(store.get_membership("t1", mem.id)) is None


def test_list_memberships_includes_user_email(client, store):
    """GET memberships 经 store 联表一次性带出 user_email（消除 N+1）。"""
    _seed_tenant(store, "t1")
    create_user(store, email="owner@x.com", password="password123", tenant="t1")
    from symphony.models.membership import Membership, Role

    u = asyncio.run(store.get_user_by_email("owner@x.com"))
    asyncio.run(store.save_membership(Membership(tenant_id="t1", user_id=u.id, role=Role.OWNER)))
    h = login(client, email="owner@x.com")
    resp = client.get("/tenants/t1/memberships", headers=h)
    assert resp.status_code == 200
    items = resp.json()
    assert items and items[0]["user_email"] == "owner@x.com"


def test_memberships_reject_api_key(client, store, monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "api_keys", "k1:t1")
    monkeypatch.setattr(settings, "admin_api_keys", "")
    _seed_tenant(store, "t1")
    h = {"X-API-Key": "k1", "X-Tenant-ID": "t1"}
    assert client.get("/tenants/t1/memberships", headers=h).status_code == 403


def test_create_tenant_unknown_owner_404_no_orphan(client, store):
    """owner_email 指向不存在的用户时 404，且不留下孤儿租户。"""
    resp = client.post(
        "/tenants",
        json={"id": "torphan", "name": "Orphan", "owner_email": "nobody@x.com"},
    )
    assert resp.status_code == 404
    # 确认租户未落库（无孤儿）
    assert asyncio.run(store.get_tenant("torphan")) is None


def test_create_user_duplicate_email_409(client, store):
    """email 重复注册返回 409。"""
    create_user(store, email="dup@x.com", password="password123")
    resp = client.post("/users", json={"email": "dup@x.com", "password": "password123"})
    assert resp.status_code == 409


def test_login_accepts_reserved_tld_email(client, store):
    """回归：demo/bootstrap 用 .local 等保留 TLD，登录入口（宽松校验）必须放行。

    曾因 LoginRequest.email 改 EmailStr 导致 demo@symphony.local 登录被 422 拒绝（数据已存 store）。
    """
    create_user(store, email="someone@symphony.local", password="password123")
    resp = client.post(
        "/auth/login", json={"email": "someone@symphony.local", "password": "password123"}
    )
    assert resp.status_code == 200


def test_create_user_rejects_malformed_email(client, store):
    """宽松校验仍拒绝明显非法邮箱（无 @ / 无域名点）-> 422。"""
    for bad in ("not-an-email", "foo@bar", "a@b.", "@x.com"):
        resp = client.post("/users", json={"email": bad, "password": "password123"})
        assert resp.status_code == 422, f"{bad!r} 应被拒绝"


def test_update_user_password(client, store):
    """PATCH 改密：hash 变更，新密码可登录、旧密码不可。"""
    u = create_user(store, email="pw@x.com", password="password123")
    resp = client.patch(f"/users/{u.id}", json={"password": "newpassword456"})
    assert resp.status_code == 200
    # 旧密码登录失败
    assert (
        client.post(
            "/auth/login", json={"email": "pw@x.com", "password": "password123"}
        ).status_code
        == 401
    )
    # 新密码登录成功
    assert (
        client.post(
            "/auth/login", json={"email": "pw@x.com", "password": "newpassword456"}
        ).status_code
        == 200
    )


def test_update_user_disable_revokes_sessions(client, store):
    """PATCH 置 disabled → 该用户存量 session 立即清场（spec 即时吊销）。"""
    u = create_user(store, email="dis@x.com", password="password123")
    # 登录拿 token
    tok = client.post("/auth/login", json={"email": "dis@x.com", "password": "password123"}).json()[
        "token"
    ]
    h = {"Authorization": f"Bearer {tok}"}
    # token 当前有效
    assert client.get("/auth/me", headers=h).status_code == 200
    # 禁用
    resp = client.patch(f"/users/{u.id}", json={"status": "disabled"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "disabled"
    # 旧 token 立即失效（session 已被 delete_user_sessions 清掉）
    assert client.get("/auth/me", headers=h).status_code == 401
    # store 层亦确认 session 已清场
    assert asyncio.run(store.get_session(tok)) is None


def test_update_user_password_revokes_sessions(client, store):
    """改密同样清场存量 session（旧 token 失效）。"""
    u = create_user(store, email="rp@x.com", password="password123")
    tok = client.post("/auth/login", json={"email": "rp@x.com", "password": "password123"}).json()[
        "token"
    ]
    h = {"Authorization": f"Bearer {tok}"}
    assert client.get("/auth/me", headers=h).status_code == 200
    client.patch(f"/users/{u.id}", json={"password": "newpassword789"})
    assert client.get("/auth/me", headers=h).status_code == 401


def test_update_user_no_fields_400(client, store):
    u = create_user(store, email="nf@x.com", password="password123")
    assert client.patch(f"/users/{u.id}", json={}).status_code == 400


def test_update_user_unknown_404(client, store):
    assert client.patch("/users/does-not-exist", json={"status": "disabled"}).status_code == 404


def test_update_user_rejects_unauthenticated_when_auth_on(client, store, monkeypatch):
    from symphony.config import settings

    monkeypatch.setattr(settings, "admin_api_keys", "super-admin-key")
    monkeypatch.setattr(settings, "api_keys", "k1:t1")
    u = create_user(store, email="au@x.com", password="password123")
    assert client.patch(f"/users/{u.id}", json={"status": "disabled"}).status_code in (401, 403)
