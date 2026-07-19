"""Agent 列表接口测试。"""

from fastapi.testclient import TestClient


def test_list_agents_returns_only_tenant_agents(
    client: TestClient, tenant_headers, other_tenant_headers
):
    """list_agents 遵循租户隔离，只返回当前租户的 agent。"""
    client.post("/agents", json={"name": "a1", "model": "mock"}, headers=tenant_headers)
    client.post("/agents", json={"name": "a2", "model": "mock"}, headers=tenant_headers)
    client.post("/agents", json={"name": "b1", "model": "mock"}, headers=other_tenant_headers)

    resp = client.get("/agents", headers=tenant_headers)
    assert resp.status_code == 200
    names = [a["name"] for a in resp.json()]
    assert names == ["a1", "a2"]
