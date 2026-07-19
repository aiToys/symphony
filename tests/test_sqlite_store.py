"""SQLite 持久化测试：验证数据跨实例持久化（模拟重启不丢）。"""

from symphony.models.agent import AgentConfig, Run, RunStatus
from symphony.models.skill import SkillConfig
from symphony.store.sqlite import SQLiteStore


async def test_sqlite_persistence_across_instances(tmp_path):
    """写入后用新实例读取，验证文件级持久化（进程重启数据不丢）。"""
    path = str(tmp_path / "test.db")

    # 实例 1：写入数据
    store1 = SQLiteStore(path)
    await store1.init()
    agent = AgentConfig(
        tenant_id="t1", name="a", system_prompt="p", tools=["echo"], model="mock"
    )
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


async def test_sqlite_builtin_skill_visible_to_all_tenants(tmp_path):
    """_builtin 租户的 skill 对任意租户可见。"""
    path = str(tmp_path / "builtin_skill.db")
    store = SQLiteStore(path)
    await store.init()
    builtin = SkillConfig(
        tenant_id="_builtin", name="BuiltinSkill", tools=["tool1"]
    )
    await store.save_skill(builtin)

    # get_skill 对任意租户可见
    fetched_t1 = await store.get_skill("t1", builtin.id)
    assert fetched_t1 is not None
    assert fetched_t1.name == "BuiltinSkill"
    fetched_t2 = await store.get_skill("t2", builtin.id)
    assert fetched_t2 is not None

    # list_skills 包含 builtin skill
    skills_t1 = await store.list_skills("t1")
    assert len(skills_t1) == 1
    assert skills_t1[0].tenant_id == "_builtin"
    skills_t2 = await store.list_skills("t2")
    assert len(skills_t2) == 1

    await store.dispose()
