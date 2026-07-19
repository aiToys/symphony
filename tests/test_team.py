"""multi-agent supervisor 协作测试。"""

from fastapi.testclient import TestClient


def _create_agent(client: TestClient, tenant_headers, name: str) -> str:
    resp = client.post(
        "/agents",
        json={"name": name, "model": "mock", "tools": ["calculator", "echo"]},
        headers=tenant_headers,
    )
    return resp.json()["id"]


def test_team_supervisor_delegates_to_worker(client: TestClient, tenant_headers):
    """supervisor 委派子任务给 worker 并汇总（mock 闭环）。"""
    worker_id = _create_agent(client, tenant_headers, "math_worker")
    supervisor_id = _create_agent(client, tenant_headers, "supervisor")

    resp = client.post(
        "/teams/runs",
        json={
            "supervisor_id": supervisor_id,
            "worker_ids": [worker_id],
            "input": "帮我算点东西",
            "mode": "sync",
        },
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["status"] == "completed", run

    # supervisor 应通过 tool call 委派给 worker
    tool_steps = [s for s in run["steps"] if s["role"] == "tool"]
    assert len(tool_steps) >= 1
    assert tool_steps[0]["name"] == "math_worker"
    # worker 内部又会调 calculator -> "5.0"，最终被 supervisor 汇总
    assert run["output"]


def test_team_missing_worker_returns_404(client: TestClient, tenant_headers):
    supervisor_id = _create_agent(client, tenant_headers, "supervisor")
    resp = client.post(
        "/teams/runs",
        json={
            "supervisor_id": supervisor_id,
            "worker_ids": ["nonexistent"],
            "input": "x",
            "mode": "sync",
        },
        headers=tenant_headers,
    )
    assert resp.status_code == 404
