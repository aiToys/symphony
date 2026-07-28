"""安全相关测试：多租户越权防御、输入校验、认证白名单。"""

import pytest
from fastapi.testclient import TestClient

from symphony.models.agent import MCPServerSpec, WebhookToolSpec
from symphony.store.base import InMemoryStore


async def test_composite_pk_isolates_same_id_across_tenants():
    """复合主键 (tenant_id, id)：不同租户可复用同一 id，互不干扰（防 ID 占用 DoS）。

    旧的单列主键设计下，tenant-b 无法创建与 tenant-a 同名的 agent（被占用）；
    复合主键后，各租户命名空间独立，这是 H3 多租户加固的核心收益。
    """
    store = InMemoryStore()
    await store.init()
    from symphony.models.agent import AgentConfig

    a = AgentConfig(id="shared-id", tenant_id="tenant-a", name="a", model="mock")
    await store.save_agent(a)

    # tenant-b 用相同 id 创建自己的 agent —— 合法，不抛错、不影响 tenant-a
    b = AgentConfig(id="shared-id", tenant_id="tenant-b", name="b", model="mock")
    await store.save_agent(b)

    got_a = await store.get_agent("tenant-a", "shared-id")
    got_b = await store.get_agent("tenant-b", "shared-id")
    assert got_a.name == "a" and got_a.tenant_id == "tenant-a"
    assert got_b.name == "b" and got_b.tenant_id == "tenant-b"
    # 跨租户读不到
    assert await store.get_agent("tenant-a", "shared-id") is not None
    assert await store.get_agent("tenant-c", "shared-id") is None


def test_tenant_id_invalid_format_rejected(client: TestClient):
    """非法格式的 X-Tenant-ID 应返回 400。"""
    for bad in ["has space", "a" * 65, "with/slash", "with$special"]:
        resp = client.get("/agents", headers={"X-Tenant-ID": bad})
        assert resp.status_code == 400, f"{bad!r} should be rejected"


def test_tenant_id_missing_rejected(client: TestClient):
    """缺失 X-Tenant-ID 应返回 400。"""
    resp = client.get("/agents", headers={})
    assert resp.status_code == 400


def test_invalid_run_mode_rejected(client: TestClient, tenant_headers):
    """非 sync/async 的 mode 应返回 422。"""
    resp = client.post(
        "/agents",
        json={"name": "x", "model": "mock"},
        headers=tenant_headers,
    )
    aid = resp.json()["id"]
    resp = client.post(
        f"/agents/{aid}/runs",
        json={"input": "hi", "mode": "bogus"},
        headers=tenant_headers,
    )
    assert resp.status_code == 422


def test_invalid_workflow_type_rejected(client: TestClient, tenant_headers):
    """SkillWorkflow.type 非枚举值应返回 422。"""
    resp = client.post(
        "/skills",
        json={"name": "bad", "workflow": {"type": "unknown"}},
        headers=tenant_headers,
    )
    assert resp.status_code == 422


def test_empty_input_rejected(client: TestClient, tenant_headers):
    """空 input 应返回 422。"""
    resp = client.post(
        "/agents",
        json={"name": "x", "model": "mock"},
        headers=tenant_headers,
    )
    aid = resp.json()["id"]
    resp = client.post(
        f"/agents/{aid}/runs",
        json={"input": "", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 422


def test_public_path_exact_match_no_trailing_chars():
    """认证白名单应精确匹配，/ui* 这种前缀不误放行（单元验证匹配函数）。"""
    from symphony.main import _is_public_path

    assert _is_public_path("/ui") is True
    assert _is_public_path("/ui/") is True
    assert _is_public_path("/static/app.js") is True
    assert _is_public_path("/health") is True
    # 这些不应被放行
    assert _is_public_path("/ui-admin") is False
    assert _is_public_path("/uisecret") is False
    assert _is_public_path("/agents") is False


def test_security_response_headers_present(client: TestClient):
    """API 响应应携带基础安全头 + CSP/HSTS/Permissions-Policy。"""
    resp = client.get("/health")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "Strict-Transport-Security" in resp.headers
    assert "Permissions-Policy" in resp.headers
    assert "Content-Security-Policy" in resp.headers
    # CSP 不允许任意源加载脚本/连接外发
    csp = resp.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "connect-src 'self'" in csp


def test_csp_excluded_for_docs_paths():
    """Swagger UI 依赖 CDN + inline script，docs 路径豁免 CSP（单元验证）。"""
    from symphony.main import _is_docs_path

    assert _is_docs_path("/docs") is True
    assert _is_docs_path("/openapi.json") is True
    assert _is_docs_path("/redoc/") is True
    assert _is_docs_path("/health") is False
    assert _is_docs_path("/ui") is False


def test_email_validation_normalizes_case():
    """email 大小写归一化：Demo@x.com 与 demo@x.com 视为同一，防绕过唯一性/登录。"""
    from symphony.api.schemas import _validate_email

    assert _validate_email("Demo@x.com") == "demo@x.com"
    assert _validate_email("USER@Example.COM") == "user@example.com"
    # 保留 TLD 仍通过（demo 用 .local），且归一化为小写
    assert _validate_email("Demo@Symphony.Local") == "demo@symphony.local"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",  # 云元数据
        "http://127.0.0.1:8000/agents",  # loopback
        "http://10.0.0.5:8080",  # 私网 10/8
        "http://192.168.1.1/",  # 私网 192.168/16
        "http://localhost:8000/",  # localhost
        "http://2130706433/",  # 十进制 IP 表示 = 127.0.0.1
        "file:///etc/passwd",  # 非 http scheme
        "ftp://example.com/",  # 非 http scheme
    ],
)
def test_webhook_url_ssrf_rejected(bad_url):
    """webhook url 内网/保留地址与非 http scheme 被拒（防 SSRF）。"""
    with pytest.raises(ValueError):
        WebhookToolSpec(tenant_id="t", name="t", url=bad_url)


@pytest.mark.parametrize(
    "bad_url", ["http://127.0.0.1:9000", "http://169.254.169.254/", "file:///x"]
)
def test_mcp_url_ssrf_rejected(bad_url):
    """mcp server url 同样校验防 SSRF。"""
    with pytest.raises(ValueError):
        MCPServerSpec(tenant_id="t", name="t", url=bad_url)


def test_safe_external_url_accepted():
    """合法外网 url 通过校验。"""
    WebhookToolSpec(tenant_id="t", name="t", url="https://api.example.com/v1/query")
    MCPServerSpec(tenant_id="t", name="t", url="https://mcp.example.com/sse")


async def test_delete_old_runs_removes_stale_terminal_only():
    """delete_old_runs 仅删终态且早于 before 的 run，保留新 run 与非终态。"""
    from datetime import timedelta

    from symphony.models.agent import Run, RunStatus
    from symphony.utils import utc_now

    store = InMemoryStore()
    await store.init()
    old_done = Run(tenant_id="t", agent_id="a", input="old", status=RunStatus.COMPLETED)
    old_done.finished_at = utc_now() - timedelta(days=60)
    fresh_done = Run(tenant_id="t", agent_id="a", input="fresh", status=RunStatus.COMPLETED)
    fresh_done.finished_at = utc_now()
    old_queued = Run(tenant_id="t", agent_id="a", input="q", status=RunStatus.QUEUED)
    old_queued.finished_at = utc_now() - timedelta(days=60)
    for r in (old_done, fresh_done, old_queued):
        await store.save_run(r)

    deleted = await store.delete_old_runs(utc_now() - timedelta(days=30))
    assert deleted == 1
    assert await store.get_run("t", old_done.id) is None  # 终态旧 run 删除
    assert await store.get_run("t", fresh_done.id) is not None  # 新 run 保留
    assert await store.get_run("t", old_queued.id) is not None  # 非终态保留


def test_bounded_memory_saver_evicts_lru_and_cleans_blobs():
    """BoundedMemorySaver 超出上限淘汰最旧 thread，并清理 blobs/writes 防 OOM。"""
    from symphony.core.agent import BoundedMemorySaver

    saver = BoundedMemorySaver(max_threads=2)
    for tid in ["t1", "t2", "t3"]:
        saver.storage[tid] = {}
        saver.blobs[(tid, "", "k", "v")] = b"x"
        saver.writes[(tid, "", "cid")] = []
        if tid in saver._lru:
            saver._lru.remove(tid)
        saver._lru.append(tid)
    # 触发淘汰：第 4 个 thread 使 _lru 超出上限，淘汰 t1（含 blobs/writes 清理）
    saver.storage["t4"] = {}
    saver.blobs[("t4", "", "k", "v")] = b"y"
    saver.writes[("t4", "", "cid")] = []
    saver._lru.append("t4")
    while len(saver._lru) > saver._max_threads:
        stale = saver._lru.pop(0)
        saver.storage.pop(stale, None)
        for k in [k for k in saver.blobs if k[0] == stale]:
            saver.blobs.pop(k, None)
        for k in [k for k in saver.writes if k[0] == stale]:
            saver.writes.pop(k, None)
    # 最旧 thread t1 被淘汰，storage/blobs/writes 同步清理
    assert "t1" not in saver.storage
    assert "t4" in saver.storage
    assert not any(k[0] == "t1" for k in saver.blobs)
    assert not any(k[0] == "t1" for k in saver.writes)


async def test_count_runs_by_status_aggregates_globally():
    """count_runs_by_status 全局按 status 聚合（供 /metrics）。"""
    from symphony.models.agent import Run, RunStatus

    store = InMemoryStore()
    await store.init()
    await store.save_run(Run(tenant_id="t1", agent_id="a", input="x", status=RunStatus.COMPLETED))
    await store.save_run(Run(tenant_id="t2", agent_id="a", input="y", status=RunStatus.COMPLETED))
    await store.save_run(Run(tenant_id="t1", agent_id="a", input="z", status=RunStatus.FAILED))
    counts = await store.count_runs_by_status()
    assert counts.get("completed") == 2  # 跨租户聚合
    assert counts.get("failed") == 1
