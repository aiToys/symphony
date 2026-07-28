"""SQLite 持久化测试：验证数据跨实例持久化（模拟重启不丢）。"""

from datetime import UTC, datetime

import pytest

from symphony.models.agent import AgentConfig, MCPServerSpec, Run, RunStatus, WebhookToolSpec
from symphony.models.skill import SkillConfig
from symphony.store.sqlite import SQLiteStore


async def test_sqlite_persistence_across_instances(tmp_path):
    """写入后用新实例读取，验证文件级持久化（进程重启数据不丢）。"""
    path = str(tmp_path / "test.db")

    # 实例 1：写入数据
    store1 = SQLiteStore(path)
    await store1.init()
    agent = AgentConfig(tenant_id="t1", name="a", system_prompt="p", tools=["echo"], model="mock")
    await store1.save_agent(agent)
    run = Run(tenant_id="t1", agent_id=agent.id, input="hi")
    await store1.save_run(run)
    await store1.update_run("t1", run.id, status=RunStatus.COMPLETED, output="done")
    await store1.dispose()

    # 实例 2：读取（模拟进程重启）
    store2 = SQLiteStore(path)
    await store2.init()
    agent2 = await store2.get_agent("t1", agent.id)
    assert agent2 is not None
    assert agent2.name == "a"
    assert agent2.tools == ["echo"]

    run2 = await store2.get_run("t1", run.id)
    assert run2 is not None
    assert run2.status == RunStatus.COMPLETED
    assert run2.output == "done"
    await store2.dispose()


async def test_sqlite_timestamps_are_timezone_aware(tmp_path):
    """DateTime(timezone=True)：tz-aware 写入读回仍 aware，跨 tz 比较不抛 TypeError。"""
    from symphony.utils import utc_now

    path = str(tmp_path / "tz.db")
    store = SQLiteStore(path)
    await store.init()
    agent = AgentConfig(tenant_id="t1", name="a", system_prompt="p")
    await store.save_agent(agent)
    run = Run(tenant_id="t1", agent_id=agent.id, input="hi")
    await store.save_run(run)
    await store.update_run(
        "t1", run.id, status=RunStatus.COMPLETED, output="done", finished_at=utc_now()
    )

    back = await store.get_run("t1", run.id)
    assert back is not None
    assert back.created_at.tzinfo is not None, "created_at 丢失时区信息"
    assert back.finished_at is not None
    assert back.finished_at.tzinfo is not None, "finished_at 丢失时区信息"
    # 与 aware utc_now 比较不抛 TypeError（naive vs aware 比较会抛）
    assert back.finished_at <= utc_now()
    await store.dispose()


async def test_sqlite_tenant_isolation(tmp_path):
    """SQLite 存储同样遵循租户行级隔离。"""
    path = str(tmp_path / "iso.db")
    store = SQLiteStore(path)
    await store.init()
    agent = AgentConfig(tenant_id="t1", name="a", system_prompt="p")
    await store.save_agent(agent)
    assert await store.get_agent("t2", agent.id) is None
    assert await store.get_agent("t1", agent.id) is not None
    await store.dispose()


async def test_sqlite_skill_persistence(tmp_path):
    path = str(tmp_path / "skill.db")
    store = SQLiteStore(path)
    await store.init()
    skill = SkillConfig(tenant_id="t1", name="Analyzer", tools=["calculator"])
    await store.save_skill(skill)

    fetched = await store.get_skill("t1", skill.id)
    assert fetched is not None
    assert fetched.name == "Analyzer"
    assert fetched.tools == ["calculator"]

    skills = await store.list_skills("t1")
    assert len(skills) == 1

    await store.delete_skill("t1", skill.id)
    assert await store.get_skill("t1", skill.id) is None
    await store.dispose()


async def test_sqlite_webhook_tool_resource_persistence(tmp_path):
    """webhook 工具资源跨实例持久化（method + params JSON Schema 保留）+ 租户隔离。"""
    path = str(tmp_path / "wh.db")
    store = SQLiteStore(path)
    await store.init()
    tool = WebhookToolSpec(
        tenant_id="t1",
        name="w",
        url="http://x",
        method="GET",
        params={"q": {"type": "string"}},
    )
    await store.save_webhook_tool(tool)
    await store.dispose()

    store2 = SQLiteStore(path)
    await store2.init()
    got = await store2.get_webhook_tool("t1", tool.id)
    assert got is not None
    assert got.name == "w"
    assert got.method == "GET"
    assert got.params == {"q": {"type": "string"}}
    assert len(await store2.list_webhook_tools("t1")) == 1
    assert await store2.get_webhook_tool("t2", tool.id) is None  # 租户隔离
    await store2.dispose()


async def test_sqlite_mcp_server_resource_persistence(tmp_path):
    """MCP server 资源跨实例持久化（transport + headers 保留）+ agent 引用持久化。"""
    path = str(tmp_path / "mcp.db")
    store = SQLiteStore(path)
    await store.init()
    server = MCPServerSpec(
        tenant_id="t1", name="gh", transport="sse", url="http://x", headers={"k": "v"}
    )
    await store.save_mcp_server(server)
    # agent 引用该 server（独立资源 -> agent 仅持 id 引用，避免重复配置）
    agent = AgentConfig(
        tenant_id="t1", name="a", tools=["echo"], mcp_server_ids=[server.id], model="mock"
    )
    await store.save_agent(agent)
    await store.dispose()

    store2 = SQLiteStore(path)
    await store2.init()
    got_server = await store2.get_mcp_server("t1", server.id)
    assert got_server is not None
    assert got_server.transport == "sse"
    assert got_server.headers == {"k": "v"}
    # agent 引用跨实例保留
    got_agent = await store2.get_agent("t1", agent.id)
    assert got_agent is not None
    assert got_agent.mcp_server_ids == [server.id]
    # 引用可解析回完整 spec
    resolved = await store2.get_mcp_server("t1", got_agent.mcp_server_ids[0])
    assert resolved is not None and resolved.name == "gh"
    await store2.dispose()


async def test_sqlite_skill_ids_persistence(tmp_path):
    """skill_ids 跨实例持久化（回归：曾因 AgentRow 缺列而静默丢失）。"""
    path = str(tmp_path / "skill_ids.db")
    store = SQLiteStore(path)
    await store.init()
    agent = AgentConfig(
        tenant_id="t1", name="a", tools=["echo"], skill_ids=["skill-x", "skill-y"], model="mock"
    )
    await store.save_agent(agent)
    await store.dispose()

    store2 = SQLiteStore(path)
    await store2.init()
    got = await store2.get_agent("t1", agent.id)
    assert got is not None
    assert got.skill_ids == ["skill-x", "skill-y"]
    await store2.dispose()


async def test_tenant_crud_and_upsert(tmp_path):
    """租户顶层实体 CRUD：单列主键 id，upsert 更新，跨实例持久化。"""
    from symphony.models.tenant import Tenant, TenantStatus

    path = str(tmp_path / "tenants.db")
    store = SQLiteStore(path)
    await store.init()

    await store.save_tenant(Tenant(id="acme", name="Acme"))
    assert (await store.get_tenant("acme")).name == "Acme"
    assert await store.get_tenant("nope") is None

    # upsert：同名 id 更新字段
    await store.save_tenant(Tenant(id="acme", name="Acme Inc.", status=TenantStatus.DISABLED))
    got = await store.get_tenant("acme")
    assert got.name == "Acme Inc."
    assert got.status == TenantStatus.DISABLED

    await store.save_tenant(Tenant(id="globex", name="Globex"))
    ids = {t.id for t in await store.list_tenants()}
    assert ids == {"acme", "globex"}
    await store.dispose()

    # 跨实例持久化（重启不丢）
    store2 = SQLiteStore(path)
    await store2.init()
    assert (await store2.get_tenant("acme")).status == TenantStatus.DISABLED
    await store2.dispose()


async def test_sqlite_save_user_rejects_duplicate_email(tmp_path):
    """SQLiteStore.save_user 与 InMemoryStore 对称：同 email 不同 id 抛 ValueError。"""
    from symphony.models.user import User

    store = SQLiteStore(str(tmp_path / "dup.db"))
    await store.init()
    u1 = User(email="dup@x.com", password_hash="h")
    await store.save_user(u1)
    # 同 email 不同 id → 冲突
    with pytest.raises(ValueError, match="duplicate email"):
        await store.save_user(User(email="dup@x.com", password_hash="h"))
    # 同 id 再存（upsert，email 变更）不视为冲突
    u1.email = "changed@x.com"
    await store.save_user(u1)  # 不抛
    await store.dispose()


async def test_sqlite_user_membership_session(tmp_path):
    """SQLite 三张表与 InMemory 行为等价。"""
    from symphony.models.membership import Membership, Role
    from symphony.models.session import Session
    from symphony.models.user import User, UserStatus
    from symphony.store.sqlite import SQLiteStore

    store = SQLiteStore(str(tmp_path / "u.db"))
    await store.init()

    u = User(email="x@y.com", password_hash="h")
    await store.save_user(u)
    assert (await store.get_user(u.id)).email == "x@y.com"
    assert (await store.get_user_by_email("x@y.com")).id == u.id
    assert len(await store.list_users()) == 1

    await store.save_membership(Membership(tenant_id="t1", user_id=u.id, role=Role.OWNER))
    assert (await store.get_membership("t1", u.id)).role == Role.OWNER
    assert await store.get_membership("t2", u.id) is None
    assert len(await store.list_memberships("t1")) == 1
    assert len(await store.list_user_memberships(u.id)) == 1

    sess = Session(user_id=u.id, expires_at=datetime.now(UTC))
    await store.save_session(sess)
    assert (await store.get_session(sess.token)).user_id == u.id
    await store.delete_user_sessions(u.id)
    assert await store.get_session(sess.token) is None

    # 禁用用户状态持久化
    await store.save_user(u.model_copy(update={"status": UserStatus.DISABLED}))
    assert (await store.get_user(u.id)).status == UserStatus.DISABLED
    await store.dispose()
