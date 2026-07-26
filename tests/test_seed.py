"""演示数据播种测试：幂等性、租户隔离、覆盖全部场景。"""

from symphony.core.seed import DEMO_TENANT, seed_demo_data, seed_tenants_from_env
from symphony.models.agent import RunStatus
from symphony.store.base import InMemoryStore


async def test_seed_creates_demo_data():
    """首次播种生成 demo-tenant 的 skills / agents / 历史运行。"""
    store = InMemoryStore()
    await store.init()
    await seed_demo_data(store)

    agents = await store.list_agents(DEMO_TENANT)
    skills = await store.list_skills(DEMO_TENANT)
    runs = await store.list_runs(DEMO_TENANT)
    mcp_servers = await store.list_mcp_servers(DEMO_TENANT)
    webhook_tools = await store.list_webhook_tools(DEMO_TENANT)

    assert len(agents) >= 7  # 覆盖各场景的 agent
    assert len(skills) == 2  # 2 个动态 skill（内置 skill 不入 store）
    assert len(runs) == 3  # 3 条历史 Run（单agent / pipeline / fanout）
    assert len(mcp_servers) == 1  # 示例 MCP server 资源
    assert len(webhook_tools) == 1  # 示例 webhook 工具资源
    # demo 租户注册为正式 Tenant（严格准入下演示数据可用）
    tenants = {t.id for t in await store.list_tenants()}
    assert DEMO_TENANT in tenants and "real-demo" in tenants
    # runner 抛异常时 save_run 已先创建 queued 记录，仅断言数量无法察觉僵尸 run
    # （曾因 run_agent 返回值升级为 3 元组、seed 仍按 2 元组解包而漏检）。
    assert all(r.status == RunStatus.COMPLETED for r in runs)
    assert all(r.output for r in runs)  # 每条 run 均有真实输出


async def test_seed_is_idempotent():
    """重复播种不产生重复数据（稳定 ID 去重）。"""
    store = InMemoryStore()
    await store.init()
    await seed_demo_data(store)
    a1 = await store.list_agents(DEMO_TENANT)
    r1 = await store.list_runs(DEMO_TENANT)

    await seed_demo_data(store)  # 再次播种
    a2 = await store.list_agents(DEMO_TENANT)
    r2 = await store.list_runs(DEMO_TENANT)

    assert {a.id for a in a1} == {a.id for a in a2}
    assert len(r1) == len(r2)


async def test_seed_does_not_pollute_other_tenants():
    """播种只影响 demo-tenant，其他租户保持空白（租户隔离）。"""
    store = InMemoryStore()
    await store.init()
    await seed_demo_data(store)

    assert await store.list_agents("tenant-test") == []
    assert await store.list_skills("tenant-test") == []


async def test_seed_covers_all_scenarios():
    """播种的数据足以覆盖全部演示场景（各 agent / skill / workflow 齐备）。"""
    store = InMemoryStore()
    await store.init()
    await seed_demo_data(store)

    by_id = {a.id: a for a in await store.list_agents(DEMO_TENANT)}

    # 单 agent（含工具）
    assert "calculator" in by_id["demo-math-agent"].tools
    # 内置 skill 挂载
    assert by_id["demo-analyst-agent"].skill_ids == ["data_analysis"]
    # 动态 skill 挂载
    assert "demo-skill-zh-writer" in by_id["demo-writer-agent"].skill_ids
    # webhook 工具引用（writer 挂载 demo webhook，build 无副作用、mock 不调用）
    assert by_id["demo-writer-agent"].webhook_tool_ids == ["demo-webhook-httpbin"]
    # MCP server 引用（content agent 挂载 demo MCP server，不被 seed run 触发连接）
    assert by_id["demo-content-agent"].mcp_server_ids == ["demo-mcp-server"]
    # 带 workflow 的 skill 挂载
    assert by_id["demo-content-agent"].skill_ids == ["demo-skill-content-pipeline"]
    # supervisor + 编排成员齐备
    for aid in (
        "demo-supervisor-agent",
        "demo-summarizer-agent",
        "demo-translator-agent",
    ):
        assert aid in by_id

    # workflow skill 配置完整
    skills = {s.id: s for s in await store.list_skills(DEMO_TENANT)}
    wf_skill = skills["demo-skill-content-pipeline"]
    assert wf_skill.workflow is not None
    assert wf_skill.workflow.type == "pipeline"
    assert wf_skill.workflow.agent_ids == ["demo-summarizer-agent", "demo-writer-agent"]


async def test_bootstrap_tenants_from_env(monkeypatch):
    """bootstrap 从 TENANTS env 幂等 upsert 首批租户。"""
    from symphony.config import settings

    store = InMemoryStore()
    await store.init()
    monkeypatch.setattr(settings, "tenants", "acme:Acme Inc.,globex")
    await seed_tenants_from_env(store)

    acme = await store.get_tenant("acme")
    assert acme is not None and acme.name == "Acme Inc."
    assert (await store.get_tenant("globex")).name == "globex"

    # 幂等：再次执行不重复、不改名（已存在跳过）
    monkeypatch.setattr(settings, "tenants", "acme:Changed,globex,newco")
    await seed_tenants_from_env(store)
    assert len(await store.list_tenants()) == 3
    assert (await store.get_tenant("acme")).name == "Acme Inc."  # 已存在不被覆盖


async def test_seed_admin_from_env_upsert(monkeypatch):
    """env 首超管幂等 upsert。"""
    from symphony.config import settings
    from symphony.core.auth import verify_password
    from symphony.core.seed import seed_admin_from_env

    monkeypatch.setattr(settings, "admin_email", "root@symphony.local")
    monkeypatch.setattr(settings, "admin_password", "admin12345")
    store = InMemoryStore()
    await store.init()
    await seed_admin_from_env(store)
    u = await store.get_user_by_email("root@symphony.local")
    assert u is not None and u.is_platform_admin is True
    assert verify_password("admin12345", u.password_hash)
    # 幂等：再次执行不重复、不改密
    monkeypatch.setattr(settings, "admin_password", "changed")
    await seed_admin_from_env(store)
    assert len(await store.list_users()) == 1
    assert verify_password(
        "admin12345", (await store.get_user_by_email("root@symphony.local")).password_hash
    )


async def test_seed_demo_user_and_membership():
    """demo-tenant 预置 demo 用户（owner），登录即可演示。"""
    from symphony.core.seed import DEMO_USER_EMAIL, seed_demo_data

    store = InMemoryStore()
    await store.init()
    await seed_demo_data(store)
    u = await store.get_user_by_email(DEMO_USER_EMAIL)
    assert u is not None
    m = await store.get_membership("demo-tenant", u.id)
    assert m is not None and m.role.value == "owner"
