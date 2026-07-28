"""list 分页统一测试：验证 store 层 limit/offset 切片 + 向后兼容（不传即全量）。

覆盖 InMemoryStore 与 SQLiteStore（两者协议等价），并校验路由层
``GET /agents?limit=...`` 透传到 store。所有现有调用（不传 limit/offset）
行为必须不变——这是迁移的安全网。
"""

import pytest

from symphony.models.agent import AgentConfig
from symphony.models.membership import Membership, Role
from symphony.models.skill import SkillConfig
from symphony.models.tenant import Tenant
from symphony.models.user import User
from symphony.store.base import InMemoryStore
from symphony.store.sqlite import SQLiteStore


@pytest.fixture(params=["memory", "sqlite"])
def paged_store(request, tmp_path):
    """参数化：同一组断言跑两遍（内存 + SQLite），保证协议等价。"""
    if request.param == "memory":
        store = InMemoryStore()
    else:
        store = SQLiteStore(str(tmp_path / "paged.db"))

    import asyncio

    asyncio.run(store.init())
    yield store
    asyncio.run(store.dispose())


async def _seed_agents(store, tenant: str, n: int) -> list[str]:
    ids = []
    for i in range(n):
        a = AgentConfig(tenant_id=tenant, name=f"a{i}", system_prompt="p", model="mock")
        await store.save_agent(a)
        ids.append(a.id)
    return ids


async def test_list_agents_pagination_inmemory():
    """InMemoryStore: limit/offset 切片正确，不传即全量（向后兼容）。"""
    store = InMemoryStore()
    await store.init()
    ids = await _seed_agents(store, "t1", 5)

    # 全量（不传 limit/offset）——现有调用路径
    all_agents = await store.list_agents("t1")
    assert {a.id for a in all_agents} == set(ids)

    # limit=2 → 前两个
    first_two = await store.list_agents("t1", limit=2)
    assert len(first_two) == 2

    # limit=2, offset=1 → 跳过第一个取两个
    window = await store.list_agents("t1", limit=2, offset=1)
    assert len(window) == 2
    # 切片内容应与 Python 切片一致（dict 插入顺序稳定）
    expected = [a.id for a in all_agents][1:3]
    assert [a.id for a in window] == expected

    # offset 超出 → 空列表
    assert await store.list_agents("t1", limit=10, offset=100) == []

    # limit=None, offset=2 → 跳过前两个，剩余全返回（向后兼容语义）
    tail = await store.list_agents("t1", limit=None, offset=2)
    assert len(tail) == 3


async def test_list_agents_pagination_sqlite(tmp_path):
    """SQLiteStore: limit/offset 下推 SQL，与 InMemory 行为一致。"""
    store = SQLiteStore(str(tmp_path / "paged.db"))
    await store.init()
    await _seed_agents(store, "t1", 5)

    all_agents = await store.list_agents("t1")
    assert len(all_agents) == 5

    paged = await store.list_agents("t1", limit=2, offset=1)
    assert len(paged) == 2
    expected = [a.id for a in all_agents][1:3]
    assert [a.id for a in paged] == expected

    # 租户隔离不受分页影响
    await store.save_agent(
        AgentConfig(tenant_id="t2", name="other", system_prompt="p", model="mock")
    )
    assert len(await store.list_agents("t1", limit=100)) == 5
    assert len(await store.list_agents("t2", limit=100)) == 1
    await store.dispose()


async def test_list_skills_pagination(paged_store):
    """list_skills 同模式（验证动态 skill 也分页）。"""
    for i in range(4):
        await paged_store.save_skill(
            SkillConfig(tenant_id="t1", name=f"s{i}", tools=["calculator"])
        )
    assert len(await paged_store.list_skills("t1")) == 4
    assert len(await paged_store.list_skills("t1", limit=2)) == 2
    assert len(await paged_store.list_skills("t1", limit=2, offset=3)) == 1


async def test_list_top_level_entities_pagination(paged_store):
    """list_tenants / list_users 顶层实体分页。"""
    for i in range(3):
        await paged_store.save_tenant(Tenant(id=f"tn{i}", name=f"tn{i}"))
        await paged_store.save_user(User(email=f"u{i}@x.com", password_hash="h"))

    assert len(await paged_store.list_tenants()) == 3
    assert len(await paged_store.list_tenants(limit=2)) == 2
    assert len(await paged_store.list_tenants(limit=2, offset=2)) == 1

    assert len(await paged_store.list_users()) == 3
    assert len(await paged_store.list_users(limit=1)) == 1


async def test_list_memberships_pagination(paged_store):
    """list_memberships / list_memberships_with_user / list_user_memberships 分页。"""
    # 三用户 + 三成员（同一租户），外加一个其他租户成员验证 where 不被分页干扰
    users = []
    for i in range(3):
        u = User(email=f"m{i}@x.com", password_hash="h")
        await paged_store.save_user(u)
        users.append(u)
        await paged_store.save_membership(
            Membership(tenant_id="t1", user_id=u.id, role=Role.MEMBER)
        )
    await paged_store.save_membership(
        Membership(tenant_id="t2", user_id=users[0].id, role=Role.MEMBER)
    )

    assert len(await paged_store.list_memberships("t1")) == 3
    assert len(await paged_store.list_memberships("t1", limit=2)) == 2
    assert len(await paged_store.list_memberships("t1", limit=2, offset=2)) == 1
    # t2 不受 t1 分页影响
    assert len(await paged_store.list_memberships("t2", limit=10)) == 1

    # list_memberships_with_user 同步分页
    full = await paged_store.list_memberships_with_user("t1")
    assert len(full) == 3
    assert len(await paged_store.list_memberships_with_user("t1", limit=2)) == 2
    # 元组第二位 email 仍正确解析
    assert all(isinstance(email, str) for _, email in full)

    # list_user_memberships：users[0] 在 t1 + t2 共 2 条
    assert len(await paged_store.list_user_memberships(users[0].id)) == 2
    assert len(await paged_store.list_user_memberships(users[0].id, limit=1)) == 1


async def test_list_mcp_servers_and_webhook_tools_pagination(paged_store):
    """资源类（mcp_servers / webhook_tools）同样分页。"""
    from symphony.models.agent import MCPServerSpec, WebhookToolSpec

    for i in range(3):
        await paged_store.save_mcp_server(
            MCPServerSpec(tenant_id="t1", name=f"s{i}", url="http://x")
        )
        await paged_store.save_webhook_tool(
            WebhookToolSpec(tenant_id="t1", name=f"w{i}", url="http://y")
        )

    assert len(await paged_store.list_mcp_servers("t1")) == 3
    assert len(await paged_store.list_mcp_servers("t1", limit=2, offset=1)) == 2

    assert len(await paged_store.list_webhook_tools("t1")) == 3
    assert len(await paged_store.list_webhook_tools("t1", limit=1)) == 1


def test_agents_route_pagination(client, tenant_headers):
    """GET /agents?limit=1&offset=1 路由层透传分页。"""
    # 创建 3 个 agent
    for i in range(3):
        client.post(
            "/agents",
            json={"name": f"a{i}", "model": "mock", "tools": ["echo"]},
            headers=tenant_headers,
        )

    # 不传 → 全量（向后兼容）
    r = client.get("/agents", headers=tenant_headers)
    assert r.status_code == 200
    assert len(r.json()) == 3

    # limit=1 → 1
    r = client.get("/agents?limit=1", headers=tenant_headers)
    assert r.status_code == 200
    assert len(r.json()) == 1

    # limit=1 offset=1 → 第二个
    r = client.get("/agents?limit=1&offset=1", headers=tenant_headers)
    assert r.status_code == 200
    assert len(r.json()) == 1

    # 非法参数被 Query 校验拦截
    r = client.get("/agents?limit=0", headers=tenant_headers)
    assert r.status_code == 422
    r = client.get("/agents?limit=501", headers=tenant_headers)
    assert r.status_code == 422
    r = client.get("/agents?offset=-1", headers=tenant_headers)
    assert r.status_code == 422
