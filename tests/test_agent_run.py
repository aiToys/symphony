"""端到端闭环测试：创建 agent -> 提交 run -> 验证 mock ReAct 循环。"""

import time

from fastapi.testclient import TestClient


def test_health(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    # 健康检查字段完备即可，具体取值随 .env 配置变化（mock/真实 LLM 均合法）
    assert body["status"] == "ok"
    assert body["llm_mode"] in {"mock", "openai", "anthropic", "openai_compatible"}
    assert "storage" in body and "auth_enabled" in body
    assert body["version"]  # 版本号非空（开源惯例，便于排查/监控）


def test_create_and_get_agent(client: TestClient, tenant_headers):
    body = {
        "name": "calc-agent",
        "system_prompt": "You can compute.",
        "tools": ["calculator", "echo"],
        "model": "mock",
    }
    resp = client.post("/agents", json=body, headers=tenant_headers)
    assert resp.status_code == 201
    agent = resp.json()
    assert agent["name"] == "calc-agent"
    assert agent["tenant_id"] == "tenant-test"
    agent_id = agent["id"]

    resp = client.get(f"/agents/{agent_id}", headers=tenant_headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == agent_id


def test_tenant_isolation(client: TestClient, tenant_headers, other_tenant_headers):
    resp = client.post(
        "/agents", json={"name": "private-agent", "model": "mock"}, headers=tenant_headers
    )
    agent_id = resp.json()["id"]

    # 另一租户不可见（行级隔离）
    resp = client.get(f"/agents/{agent_id}", headers=other_tenant_headers)
    assert resp.status_code == 404


def test_missing_tenant_header_rejected(client: TestClient):
    resp = client.get("/agents/some-id")
    assert resp.status_code == 400


def test_sync_run_completes_mock_loop(client: TestClient, tenant_headers):
    """同步模式：验证 mock 完整跑通 决策->工具调用->观察->收尾 循环。"""
    resp = client.post(
        "/agents", json={"name": "mock-agent", "model": "mock"}, headers=tenant_headers
    )
    agent_id = resp.json()["id"]

    resp = client.post(
        f"/agents/{agent_id}/runs",
        json={"input": "算一下 2+3", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run = resp.json()
    assert run["status"] == "completed", run

    # mock 按 calculator schema 自动生成参数 a=1,b=1,op=add，结果为 2.0
    tool_steps = [s for s in run["steps"] if s["role"] == "tool"]
    assert len(tool_steps) >= 1
    assert tool_steps[0]["content"] == "2.0"

    # 应有 ai 决策步骤（含 tool_calls）
    ai_steps = [s for s in run["steps"] if s["role"] == "ai"]
    assert any(s["tool_calls"] for s in ai_steps)


def test_async_run_eventually_completes(client: TestClient, tenant_headers):
    resp = client.post(
        "/agents", json={"name": "async-agent", "model": "mock"}, headers=tenant_headers
    )
    agent_id = resp.json()["id"]

    resp = client.post(
        f"/agents/{agent_id}/runs",
        json={"input": "hello", "mode": "async"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run_id = resp.json()["id"]

    # 轮询直到后台任务完成
    status = "queued"
    for _ in range(30):
        resp = client.get(f"/runs/{run_id}", headers=tenant_headers)
        status = resp.json()["status"]
        if status in ("completed", "failed"):
            break
        time.sleep(0.1)
    assert status == "completed", resp.json()


def test_sync_run_with_skill_uses_namespaced_tool(client: TestClient, tenant_headers):
    """挂载 skill 的 agent 应能调用带 namespace 的 skill 工具。"""
    resp = client.post(
        "/skills",
        json={
            "name": "Math Skill",
            "tools": ["calculator"],
            "prompt_fragment": "Always use calculator.",
        },
        headers=tenant_headers,
    )
    skill_id = resp.json()["id"]

    resp = client.post(
        "/agents",
        json={"name": "skill-agent", "model": "mock", "skill_ids": [skill_id]},
        headers=tenant_headers,
    )
    agent_id = resp.json()["id"]

    resp = client.post(
        f"/agents/{agent_id}/runs",
        json={"input": "算一下 2+3", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run = resp.json()
    assert run["status"] == "completed"

    # 步骤中应出现带 namespace 的工具名
    tool_steps = [s for s in run["steps"] if s["role"] == "tool"]
    assert any("math_skill__calculator" in (s.get("name") or "") for s in tool_steps)


def test_dynamic_skill_change_takes_effect_immediately(client: TestClient, tenant_headers):
    """动态 skill 修改后，已挂载的 agent 下次执行应使用新配置。"""
    resp = client.post(
        "/skills",
        json={"name": "Empty Skill", "tools": ["echo"], "prompt_fragment": "Old."},
        headers=tenant_headers,
    )
    skill_id = resp.json()["id"]

    resp = client.post(
        "/agents",
        json={"name": "dynamic-agent", "model": "mock", "skill_ids": [skill_id]},
        headers=tenant_headers,
    )
    agent_id = resp.json()["id"]

    # 更新 skill：增加 calculator
    client.patch(
        f"/skills/{skill_id}",
        json={
            "name": "Empty Skill",
            "tools": ["calculator"],
            "prompt_fragment": "Use calculator.",
        },
        headers=tenant_headers,
    )

    resp = client.post(
        f"/agents/{agent_id}/runs",
        json={"input": "算一下 2+3", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run = resp.json()
    assert run["status"] == "completed"
    tool_steps = [s for s in run["steps"] if s["role"] == "tool"]
    assert any("empty_skill__calculator" in (s.get("name") or "") for s in tool_steps)
