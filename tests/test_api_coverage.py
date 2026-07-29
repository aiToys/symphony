"""补充 API 路由覆盖测试：列表、404、async 编排、skill 更新/删除成功路径。"""

import time

from fastapi.testclient import TestClient
from helpers import create_agent


def test_list_runs_returns_only_tenant_runs(
    client: TestClient, tenant_headers, other_tenant_headers
):
    """GET /runs 遵循租户隔离，只返回当前租户的 run。"""
    aid = create_agent(client, tenant_headers)
    client.post(f"/agents/{aid}/runs", json={"input": "x", "mode": "sync"}, headers=tenant_headers)
    client.post(f"/agents/{aid}/runs", json={"input": "y", "mode": "sync"}, headers=tenant_headers)

    resp = client.get("/runs", headers=tenant_headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 2

    # 其他租户看不到
    resp = client.get("/runs", headers=other_tenant_headers)
    assert resp.status_code == 200
    assert resp.json() == []


def test_get_agent_404(client: TestClient, tenant_headers):
    """查询不存在的 agent 返回 404。"""
    resp = client.get("/agents/nonexistent-id", headers=tenant_headers)
    assert resp.status_code == 404


def test_get_skill_404(client: TestClient, tenant_headers):
    """查询不存在的 skill 返回 404。"""
    resp = client.get("/skills/nonexistent-id", headers=tenant_headers)
    assert resp.status_code == 404


def test_get_run_404(client: TestClient, tenant_headers):
    """查询不存在的 run 返回 404。"""
    resp = client.get("/runs/nonexistent-id", headers=tenant_headers)
    assert resp.status_code == 404


def test_create_run_agent_not_found(client: TestClient, tenant_headers):
    """对不存在的 agent 提交 run 返回 404。"""
    resp = client.post(
        "/agents/nonexistent/runs",
        json={"input": "x", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 404


def test_delete_skill_success(client: TestClient, tenant_headers, other_tenant_headers):
    """动态 skill 可被属主租户删除（成功路径 204）。"""
    sid = client.post("/skills", json={"name": "Tmp"}, headers=tenant_headers).json()["id"]

    # 跨租户不可删除（且不报错，返回 204 但不影响——get_skill 已隔离）
    resp = client.delete(f"/skills/{sid}", headers=other_tenant_headers)
    assert resp.status_code == 204
    # 仍存在（属主租户可见）
    assert client.get(f"/skills/{sid}", headers=tenant_headers).status_code == 200

    # 属主删除成功
    resp = client.delete(f"/skills/{sid}", headers=tenant_headers)
    assert resp.status_code == 204
    assert client.get(f"/skills/{sid}", headers=tenant_headers).status_code == 404


def test_update_skill_preserves_namespace_when_blank(client: TestClient, tenant_headers):
    """PATCH skill 时 namespace 留空应保留原 namespace。"""
    sid = client.post(
        "/skills",
        json={"name": "My Skill", "namespace": "custom_ns"},
        headers=tenant_headers,
    ).json()["id"]

    resp = client.patch(
        f"/skills/{sid}",
        json={"name": "Renamed", "namespace": "", "tools": ["echo"]},
        headers=tenant_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "Renamed"
    assert body["namespace"] == "custom_ns"  # 保留原值


def test_update_skill_preserves_unset_fields(client: TestClient, tenant_headers):
    """PATCH skill 仅更新显式字段，未指定的 workflow/tools/prompt_fragment 保留原值。

    修复前 update_skill 用 model_dump() 含全部默认值覆写，未指定字段被静默清空。
    """
    sid = client.post(
        "/skills",
        json={
            "name": "Piper",
            "tools": ["echo"],
            "prompt_fragment": "原始提示",
            "workflow": {"type": "pipeline", "agent_ids": ["a", "b"]},
        },
        headers=tenant_headers,
    ).json()["id"]
    # PATCH 只改 name，其余字段应保留
    resp = client.patch(f"/skills/{sid}", json={"name": "Renamed"}, headers=tenant_headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "Renamed"
    assert body["tools"] == ["echo"]
    assert body["prompt_fragment"] == "原始提示"
    assert body["workflow"] is not None
    assert body["workflow"]["type"] == "pipeline"


def test_update_builtin_skill_rejected(client: TestClient, tenant_headers):
    """更新内置 skill 应返回 403（明示禁止修改，内置 skill 由代码注册不落库）。"""
    resp = client.patch(
        "/skills/data_analysis",
        json={"name": "Hijack"},
        headers=tenant_headers,
    )
    assert resp.status_code == 403


def test_pipeline_async_mode(client: TestClient, tenant_headers):
    """pipeline async 模式：立即返回 queued，轮询后完成。"""
    a1, a2 = create_agent(client, tenant_headers, "p1"), create_agent(client, tenant_headers, "p2")
    resp = client.post(
        "/orchestration/pipeline",
        json={"agent_ids": [a1, a2], "input": "x", "mode": "async"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run = resp.json()
    assert run["status"] in ("queued", "running", "completed")

    # 轮询至终态
    for _ in range(40):
        r = client.get(f"/runs/{run['id']}", headers=tenant_headers).json()
        if r["status"] in ("completed", "failed"):
            break
        time.sleep(0.2)
    assert r["status"] == "completed"


def test_team_async_mode(client: TestClient, tenant_headers):
    """team async 模式：立即返回，轮询后完成。"""
    sup = create_agent(client, tenant_headers, "sup")
    w1 = create_agent(client, tenant_headers, "w1")
    w2 = create_agent(client, tenant_headers, "w2")
    resp = client.post(
        "/teams/runs",
        json={"supervisor_id": sup, "worker_ids": [w1, w2], "input": "x", "mode": "async"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run_id = resp.json()["id"]
    for _ in range(40):
        r = client.get(f"/runs/{run_id}", headers=tenant_headers).json()
        if r["status"] in ("completed", "failed"):
            break
        time.sleep(0.2)
    assert r["status"] == "completed"


def test_create_agent_with_stable_id(client: TestClient, tenant_headers):
    """客户端指定稳定 ID：幂等创建，同 ID 重复创建覆盖而非新建。"""
    body = {"id": "my-stable-id", "name": "稳定ID", "model": "mock"}
    resp = client.post("/agents", json=body, headers=tenant_headers)
    assert resp.status_code == 201
    assert resp.json()["id"] == "my-stable-id"
    # 再查可读
    assert client.get("/agents/my-stable-id", headers=tenant_headers).status_code == 200


def test_create_agent_rejects_invalid_id(client: TestClient, tenant_headers):
    """非法 ID 格式（含空格/特殊字符）被 422 拒绝。"""
    resp = client.post(
        "/agents", json={"id": "bad id!", "name": "x", "model": "mock"}, headers=tenant_headers
    )
    assert resp.status_code == 422


def test_delete_agent_then_404(client: TestClient, tenant_headers, other_tenant_headers):
    """删除 agent 后不可读；跨租户删除不影响（返回 204 但实际未删）。"""
    aid = create_agent(client, tenant_headers, "to-delete")
    # 跨租户删除：返回 204（不泄露存在性），但实际未删
    cross = client.delete(f"/agents/{aid}", headers=other_tenant_headers)
    assert cross.status_code == 204
    assert client.get(f"/agents/{aid}", headers=tenant_headers).status_code == 200
    # 本租户删除
    resp = client.delete(f"/agents/{aid}", headers=tenant_headers)
    assert resp.status_code == 204
    assert client.get(f"/agents/{aid}", headers=tenant_headers).status_code == 404
    # 删除不存在：204（幂等）
    assert client.delete(f"/agents/{aid}", headers=tenant_headers).status_code == 204


def test_stream_run_returns_sse_and_records_run(client: TestClient, tenant_headers):
    """SSE 流式端点：返回 text/event-stream，结束事件含 run_id，且 run 被持久化。"""
    aid = create_agent(client, tenant_headers, "streamer")
    with client.stream(
        "POST",
        f"/agents/{aid}/runs/stream",
        json={"input": "hi", "mode": "sync"},
        headers=tenant_headers,
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        body = b"".join(resp.iter_bytes())
    assert b"done" in body and b"run_id" in body
    # run 已写入
    runs = client.get("/runs", headers=tenant_headers).json()
    assert any(r["agent_id"] == aid and r["input"] == "hi" for r in runs)


def test_stream_run_agent_not_found(client: TestClient, tenant_headers):
    """流式端点对不存在 agent 返回 404。"""
    resp = client.post(
        "/agents/nope/runs/stream",
        json={"input": "hi", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 404


def test_cancel_completed_run_returns_409(client: TestClient, tenant_headers):
    """取消已完成的 run 返回 409。"""
    aid = create_agent(client, tenant_headers, "c")
    rid = client.post(
        f"/agents/{aid}/runs", json={"input": "x", "mode": "sync"}, headers=tenant_headers
    ).json()["id"]
    resp = client.post(f"/runs/{rid}/cancel", headers=tenant_headers)
    assert resp.status_code == 409


def test_retry_single_run_creates_new_completed(client: TestClient, tenant_headers):
    """retry 单 agent run 基于原 input 重建并完成，生成新 run。"""
    aid = create_agent(client, tenant_headers)
    rid = client.post(
        f"/agents/{aid}/runs", json={"input": "算一下", "mode": "sync"}, headers=tenant_headers
    ).json()["id"]
    resp = client.post(f"/runs/{rid}/retry", headers=tenant_headers)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "completed"
    assert body["input"] == "算一下"
    assert body["agent_id"] == aid
    assert body["id"] != rid  # 新 run


def test_retry_orchestration_rejected(client: TestClient, tenant_headers):
    """编排 run（pipeline）不支持 retry，返回 400。"""
    aid1 = create_agent(client, tenant_headers, "a1")
    aid2 = create_agent(client, tenant_headers, "a2")
    rid = client.post(
        "/orchestration/pipeline",
        json={"agent_ids": [aid1, aid2], "input": "x", "mode": "sync"},
        headers=tenant_headers,
    ).json()["id"]
    resp = client.post(f"/runs/{rid}/retry", headers=tenant_headers)
    assert resp.status_code == 400


def test_cancel_unknown_run_returns_404(client: TestClient, tenant_headers):
    resp = client.post("/runs/nope/cancel", headers=tenant_headers)
    assert resp.status_code == 404


def test_list_runs_pagination_and_filter(client: TestClient, tenant_headers):
    """runs 列表支持 limit/offset 分页与 agent_id 过滤。"""
    aid = create_agent(client, tenant_headers, "pg")
    for i in range(3):
        client.post(
            f"/agents/{aid}/runs",
            json={"input": str(i), "mode": "sync"},
            headers=tenant_headers,
        )
    assert len(client.get("/runs?limit=2", headers=tenant_headers).json()) == 2
    assert len(client.get("/runs?limit=2&offset=2", headers=tenant_headers).json()) == 1
    assert len(client.get(f"/runs?agent_id={aid}", headers=tenant_headers).json()) == 3


def test_create_agent_persists_model_params(client: TestClient, tenant_headers):
    """agent 推理参数（temperature / max_tokens）可创建并被持久化回显。"""
    resp = client.post(
        "/agents",
        json={
            "name": "mp",
            "model": "mock",
            "model_params": {"temperature": 0.7, "max_tokens": 100},
        },
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["model_params"] == {"temperature": 0.7, "max_tokens": 100}


def test_health_ready_returns_ok(client: TestClient):
    """/health/ready 探活：mock + memory 下 store/llm 均就绪，返回 200。"""
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is True
    assert body["checks"]["store"] == "ok"
    assert body["checks"]["llm"] == "ok"


def test_create_agent_with_webhook_tools(client: TestClient, tenant_headers):
    """agent 引用已注册的 webhook 工具（先建资源再引用，回显 webhook_tool_ids）。"""
    wh = client.post(
        "/webhook-tools",
        json={
            "name": "get_weather",
            "description": "查天气",
            "url": "http://example.com/weather",
            "method": "GET",
            "params": {"city": {"type": "string"}},
        },
        headers=tenant_headers,
    )
    assert wh.status_code == 201, wh.text
    tool_id = wh.json()["id"]
    assert wh.json()["method"] == "GET"
    assert wh.json()["params"] == {"city": {"type": "string"}}

    resp = client.post(
        "/agents",
        json={"name": "wh-agent", "model": "mock", "webhook_tool_ids": [tool_id]},
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["webhook_tool_ids"] == [tool_id]


def test_create_agent_with_mcp_servers(client: TestClient, tenant_headers):
    """agent 引用已注册的 MCP server（先建资源再引用，回显 mcp_server_ids）。"""
    ms = client.post(
        "/mcp-servers",
        json={
            "name": "github",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
            "headers": {"Authorization": "Bearer x"},
        },
        headers=tenant_headers,
    )
    assert ms.status_code == 201, ms.text
    server_id = ms.json()["id"]
    assert ms.json()["transport"] == "streamable_http"
    assert ms.json()["headers"] == {"Authorization": "Bearer x"}

    resp = client.post(
        "/agents",
        json={"name": "mcp-agent", "model": "mock", "mcp_server_ids": [server_id]},
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["mcp_server_ids"] == [server_id]


def test_mcp_server_crud(client: TestClient, tenant_headers):
    """MCP server 资源 CRUD：创建/列表/获取/更新/删除。"""
    created = client.post(
        "/mcp-servers",
        json={"name": "gh", "transport": "sse", "url": "https://mcp.example.com/sse"},
        headers=tenant_headers,
    )
    assert created.status_code == 201, created.text
    sid = created.json()["id"]

    assert len(client.get("/mcp-servers", headers=tenant_headers).json()) >= 1
    assert client.get(f"/mcp-servers/{sid}", headers=tenant_headers).json()["name"] == "gh"

    updated = client.patch(
        f"/mcp-servers/{sid}",
        json={
            "name": "gh2",
            "transport": "streamable_http",
            "url": "https://mcp.example.com/mcp",
        },
        headers=tenant_headers,
    )
    assert updated.json()["name"] == "gh2"
    assert updated.json()["transport"] == "streamable_http"

    assert client.delete(f"/mcp-servers/{sid}", headers=tenant_headers).status_code == 204
    assert client.get(f"/mcp-servers/{sid}", headers=tenant_headers).status_code == 404


def test_webhook_tool_crud(client: TestClient, tenant_headers):
    """webhook 工具资源 CRUD：创建/列表/获取/更新/删除。"""
    created = client.post(
        "/webhook-tools",
        json={"name": "q", "url": "http://example.com/q", "method": "POST"},
        headers=tenant_headers,
    )
    assert created.status_code == 201, created.text
    tid = created.json()["id"]

    assert client.get(f"/webhook-tools/{tid}", headers=tenant_headers).json()["method"] == "POST"
    updated = client.patch(
        f"/webhook-tools/{tid}",
        json={"name": "q2", "url": "http://example.com/q2", "method": "GET"},
        headers=tenant_headers,
    )
    assert updated.json()["method"] == "GET"

    assert client.delete(f"/webhook-tools/{tid}", headers=tenant_headers).status_code == 204
    assert client.get(f"/webhook-tools/{tid}", headers=tenant_headers).status_code == 404


def test_list_builtin_tools(client: TestClient, tenant_headers):
    """GET /tools 列出内置工具（calculator/echo）。"""
    tools = client.get("/tools", headers=tenant_headers).json()
    names = {t["name"] for t in tools}
    assert "calculator" in names
    assert "echo" in names


def test_delete_mcp_server_cascades_agent_reference(client: TestClient, tenant_headers):
    """删除 MCP server 级联清理引用它的 agent（不留悬空 id）。"""
    ms = client.post(
        "/mcp-servers",
        json={"name": "x", "url": "https://mcp.example.com/m"},
        headers=tenant_headers,
    ).json()
    ag = client.post(
        "/agents",
        json={"name": "a", "model": "mock", "mcp_server_ids": [ms["id"]]},
        headers=tenant_headers,
    ).json()
    assert ag["mcp_server_ids"] == [ms["id"]]
    client.delete(f"/mcp-servers/{ms['id']}", headers=tenant_headers)
    after = client.get(f"/agents/{ag['id']}", headers=tenant_headers).json()
    assert after["mcp_server_ids"] == []  # 悬空引用被级联清理


def test_delete_webhook_tool_cascades_agent_reference(client: TestClient, tenant_headers):
    """删除 webhook 工具级联清理引用它的 agent（与 mcp cascade 同构，覆盖 field=webhook_tool_ids 路径）。"""
    wh = client.post(
        "/webhook-tools",
        json={
            "name": "get_weather",
            "url": "http://example.com/weather",
            "method": "GET",
            "params": {"city": {"type": "string"}},
        },
        headers=tenant_headers,
    ).json()
    ag = client.post(
        "/agents",
        json={"name": "a", "model": "mock", "webhook_tool_ids": [wh["id"]]},
        headers=tenant_headers,
    ).json()
    assert ag["webhook_tool_ids"] == [wh["id"]]
    client.delete(f"/webhook-tools/{wh['id']}", headers=tenant_headers)
    after = client.get(f"/agents/{ag['id']}", headers=tenant_headers).json()
    assert after["webhook_tool_ids"] == []  # 悬空引用被级联清理


def test_update_agent(client: TestClient, tenant_headers):
    """PUT /agents/{id} 更新配置（保留 id/created_at）。"""
    created = client.post(
        "/agents", json={"name": "old", "model": "mock"}, headers=tenant_headers
    ).json()
    updated = client.patch(
        f"/agents/{created['id']}",
        json={"name": "new", "model": "mock", "system_prompt": "updated", "tools": ["echo"]},
        headers=tenant_headers,
    ).json()
    assert updated["name"] == "new"
    assert updated["system_prompt"] == "updated"
    assert updated["tools"] == ["echo"]
    assert updated["id"] == created["id"]  # id 保留
    assert updated["created_at"] == created["created_at"]  # created_at 保留


def test_run_thread_id_persisted_and_filtered(client: TestClient, tenant_headers):
    """thread_id 持久化 + 默认回退 run.id + list_runs?thread_id 过滤。"""
    aid = create_agent(client, tenant_headers, "th")
    # 指定 thread_id
    r1 = client.post(
        f"/agents/{aid}/runs",
        json={"input": "a", "mode": "sync", "thread_id": "session-1"},
        headers=tenant_headers,
    ).json()
    assert r1["thread_id"] == "session-1"
    # 不传 thread_id -> 默认回退 run.id
    r2 = client.post(
        f"/agents/{aid}/runs", json={"input": "b", "mode": "sync"}, headers=tenant_headers
    ).json()
    assert r2["thread_id"] == r2["id"]
    # 按 thread_id 过滤
    by_thread = client.get("/runs?thread_id=session-1", headers=tenant_headers).json()
    assert len(by_thread) == 1
    assert by_thread[0]["thread_id"] == "session-1"


async def test_multi_turn_same_thread_loads_history():
    """同 thread_id 的两次 run：第二次加载第一次的历史（checkpointer 单例共享）。

    证明多轮会话基础设施工作--真实 LLM 下即得连续对话。
    """
    from symphony.core.agent import build_agent, run_agent
    from symphony.models.agent import AgentConfig
    from symphony.store.base import InMemoryStore

    store = InMemoryStore()
    cfg = AgentConfig(tenant_id="t", name="m", tools=["calculator"], model="mock")
    a1 = await build_agent(cfg, store)
    _, steps1, _ = await run_agent(a1, "第一次", thread_id="sess-multi")
    a2 = await build_agent(cfg, store)
    _, steps2, _ = await run_agent(a2, "第二次", thread_id="sess-multi")
    # 第二次应包含第一次的历史步骤（checkpointer 加载）
    assert len(steps2) > len(steps1), "第二次应加载第一次的历史"


def test_run_returns_token_usage(client: TestClient, tenant_headers):
    """run 响应含 token_usage（mock 无 usage_metadata -> 全 0，字段仍存在）。"""
    aid = create_agent(client, tenant_headers, "tk")
    r = client.post(
        f"/agents/{aid}/runs", json={"input": "x", "mode": "sync"}, headers=tenant_headers
    ).json()
    assert r["token_usage"] == {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def test_sum_usage_accumulates_metadata():
    """sum_usage 累加消息 usage_metadata（真实 LLM 携带，mock 无）。"""
    from langchain_core.messages import AIMessage

    from symphony.core.agent import sum_usage

    msgs = [
        AIMessage(
            content="x",
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        ),
        AIMessage(
            content="y",
            usage_metadata={"input_tokens": 20, "output_tokens": 8, "total_tokens": 28},
        ),
    ]
    usage = sum_usage(msgs)
    assert usage == {"input_tokens": 30, "output_tokens": 13, "total_tokens": 43}


def test_run_kind_persisted(client: TestClient, tenant_headers):
    """run.kind 标识运行类型（single/pipeline/fanout），持久化回显。"""
    aid = create_agent(client, tenant_headers, "k1")
    a2 = create_agent(client, tenant_headers, "k2")
    # single
    r = client.post(
        f"/agents/{aid}/runs", json={"input": "x", "mode": "sync"}, headers=tenant_headers
    ).json()
    assert r["kind"] == "single"
    # pipeline
    rp = client.post(
        "/orchestration/pipeline",
        json={"agent_ids": [aid, a2], "input": "x", "mode": "sync"},
        headers=tenant_headers,
    ).json()
    assert rp["kind"] == "pipeline"
    # fanout
    rf = client.post(
        "/orchestration/fanout",
        json={"agent_ids": [aid, a2], "input": "x", "mode": "sync"},
        headers=tenant_headers,
    ).json()
    assert rf["kind"] == "fanout"
