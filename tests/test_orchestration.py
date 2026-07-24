"""编排模式测试：pipeline 串行 + fan-out 并行聚合。"""

from fastapi.testclient import TestClient
from helpers import create_agent


def test_pipeline_chains_agents(client: TestClient, tenant_headers):
    a1 = create_agent(client, tenant_headers, "p1")
    a2 = create_agent(client, tenant_headers, "p2")
    resp = client.post(
        "/orchestration/pipeline",
        json={"agent_ids": [a1, a2], "input": "step", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["status"] == "completed"
    # 两个 agent 的步骤都应出现（每个 mock 至少 ai+tool+ai）
    assert len(run["steps"]) >= 4
    assert run["output"]
    # 每个步骤都应标注所属 agent（agent_name 独立字段，不污染 content）
    agent_names = {s.get("agent_name") for s in run["steps"]}
    assert agent_names == {"p1", "p2"}


def test_pipeline_requires_two_agents(client: TestClient, tenant_headers):
    a1 = create_agent(client, tenant_headers, "p1")
    resp = client.post(
        "/orchestration/pipeline",
        json={"agent_ids": [a1], "input": "x", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 422


def test_fanout_aggregates_agents(client: TestClient, tenant_headers):
    a1 = create_agent(client, tenant_headers, "f1")
    a2 = create_agent(client, tenant_headers, "f2")
    resp = client.post(
        "/orchestration/fanout",
        json={"agent_ids": [a1, a2], "input": "hi", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["status"] == "completed"
    # 聚合输出应包含两个 agent 的标识
    assert "f1" in run["output"]
    assert "f2" in run["output"]
