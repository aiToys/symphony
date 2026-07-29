"""租户管理面 + 严格准入测试。

开发模式（两类 key 均未配置）下 /tenants 放行，便于覆盖业务逻辑；
准入校验（404/403）经 TenantDep 在所有租户路由自动生效。
"""

from symphony.models.tenant import TenantStatus


def test_create_list_get_tenant(client):
    r = client.post("/tenants", json={"id": "acme", "name": "Acme"})
    assert r.status_code == 201, r.text
    assert r.json()["id"] == "acme"
    assert r.json()["status"] == "active"

    listed = client.get("/tenants").json()
    assert any(t["id"] == "acme" for t in listed)

    got = client.get("/tenants/acme").json()
    assert got["name"] == "Acme"


def test_create_auto_id_when_unspecified(client):
    r = client.post("/tenants", json={"name": "Auto"})
    assert r.status_code == 201
    assert r.json()["id"]  # 自动生成
    assert client.get(f"/tenants/{r.json()['id']}").status_code == 200


def test_create_duplicate_id_conflicts(client):
    client.post("/tenants", json={"id": "acme", "name": "Acme"})
    r = client.post("/tenants", json={"id": "acme", "name": "Other"})
    assert r.status_code == 409


def test_create_invalid_id_rejected(client):
    r = client.post("/tenants", json={"id": "bad id!", "name": "X"})
    assert r.status_code == 400


def test_update_tenant_status(client):
    client.post("/tenants", json={"id": "acme", "name": "Acme"})
    r = client.patch("/tenants/acme", json={"name": "Acme", "status": "disabled"})
    assert r.status_code == 200
    assert r.json()["status"] == TenantStatus.DISABLED.value


def test_update_unknown_tenant_404(client):
    r = client.patch("/tenants/ghost", json={"name": "G", "status": "active"})
    assert r.status_code == 404


def test_strict_admission_rejects_unregistered(client):
    """未注册的 X-Tenant-ID 经 TenantDep 一律 404（不再隐式创建）。"""
    r = client.get("/agents", headers={"X-Tenant-ID": "ghost"})
    assert r.status_code == 404


def test_registered_tenant_admitted(client):
    """已注册租户正常放行（tenant-test 由 conftest 预建）。"""
    r = client.get("/agents", headers={"X-Tenant-ID": "tenant-test"})
    assert r.status_code == 200


def test_disabled_tenant_rejected(client):
    """软删除：disabled 租户的请求被 403 拒绝。"""
    client.post("/tenants", json={"id": "acme", "name": "Acme"})
    client.patch("/tenants/acme", json={"name": "Acme", "status": "disabled"})
    r = client.get("/agents", headers={"X-Tenant-ID": "acme"})
    assert r.status_code == 403
