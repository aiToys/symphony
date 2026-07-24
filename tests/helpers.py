"""测试公共辅助函数（fixture 不适合的纯函数 helper 放这里复用）。"""

import asyncio

from fastapi.testclient import TestClient

from symphony.models.tenant import Tenant

# 严格准入下，现有测试使用的租户标识集合（conftest fixture 预建，业务测试零改动）。
TEST_TENANTS = (
    "tenant-test",
    "tenant-other",
    "t1",
    "t2",
    "tenant-a",
    "tenant-b",
    "demo",
    "demo-tenant",
)


async def _seed(store, ids) -> None:
    await store.init()
    for tid in ids:
        if await store.get_tenant(tid) is None:
            await store.save_tenant(Tenant(id=tid, name=tid))


def seed_test_tenants(store, ids=TEST_TENANTS) -> None:
    """同步包装：在 fixture setup 阶段预建测试租户（严格准入前置条件）。"""
    asyncio.run(_seed(store, ids))


def ensure_tenant(store, tenant_id: str) -> str:
    """同步包装：幂等确保单个租户存在。返回 tenant_id。"""
    asyncio.run(_seed(store, (tenant_id,)))
    return tenant_id


def create_agent(
    client: TestClient,
    headers: dict,
    name: str = "a",
    tools=("calculator", "echo"),
) -> str:
    """创建一个 mock 模型 agent，返回其 id。

    默认挂载 calculator + echo 工具，保证 MockChatModel 预设的 {a, b, op} /
    文本入参可命中真实工具，闭环稳定可跑通。
    """
    body = {"name": name, "model": "mock", "tools": list(tools)}
    resp = client.post("/agents", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]
