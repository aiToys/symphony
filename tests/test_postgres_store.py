"""PostgresStore CRUD 验证。

验证 ``PostgresStore``（继承 SQLiteStore 的全部 CRUD）在真实 Postgres 下行为正确，
兑现“SQLAlchemy 方言无关、零改动上层切换”的承诺。

本地默认跳过（无 Postgres 服务）；CI 的 postgres job 通过 ``POSTGRES_TEST_URL``
环境变量启用。每用例使用唯一 tenant_id，避免跨用例数据污染。
"""

import os
import uuid

import pytest

from symphony.models.agent import AgentConfig, Run, RunStatus
from symphony.models.skill import SkillConfig
from symphony.store.sqlite import PostgresStore

_URL = os.getenv("POSTGRES_TEST_URL")
pytestmark = pytest.mark.skipif(not _URL, reason="需 POSTGRES_TEST_URL 才跑 PostgresStore 验证")


def _tid() -> str:
    return "t" + uuid.uuid4().hex[:8]


@pytest.fixture
async def store():
    s = PostgresStore(_URL)
    await s.init()
    yield s
    await s.dispose()


async def test_pg_agent_crud_and_tenant_isolation(store: PostgresStore):
    t1, t2 = _tid(), _tid()
    a = AgentConfig(tenant_id=t1, name="a", system_prompt="p", tools=["echo"], model="mock")
    await store.save_agent(a)
    assert await store.get_agent(t1, a.id) is not None
    assert await store.get_agent(t2, a.id) is None  # 复合主键跨租户隔离
    assert len(await store.list_agents(t1)) == 1
    await store.delete_agent(t1, a.id)
    assert await store.get_agent(t1, a.id) is None
    # 删除幂等
    await store.delete_agent(t1, a.id)


async def test_pg_run_lifecycle(store: PostgresStore):
    t = _tid()
    run = Run(tenant_id=t, agent_id="a", input="hi")
    await store.save_run(run)
    await store.update_run(t, run.id, status=RunStatus.RUNNING, started_at=run.created_at)
    await store.update_run(
        t, run.id, status=RunStatus.COMPLETED, output="done", finished_at=run.created_at
    )
    got = await store.get_run(t, run.id)
    assert got is not None
    assert got.status == RunStatus.COMPLETED
    assert got.output == "done"
    assert len(await store.list_runs(t)) == 1


async def test_pg_skill_crud(store: PostgresStore):
    t = _tid()
    skill = SkillConfig(tenant_id=t, name="Sk", tools=["calculator"])
    await store.save_skill(skill)
    fetched = await store.get_skill(t, skill.id)
    assert fetched is not None
    assert fetched.name == "Sk"
    assert fetched.tools == ["calculator"]
    assert len(await store.list_skills(t)) == 1
    await store.delete_skill(t, skill.id)
    assert await store.get_skill(t, skill.id) is None


async def test_pg_model_params_roundtrip(store: PostgresStore):
    """model_params JSON 列在 Postgres 上正确序列化/反序列化。"""
    t = _tid()
    a = AgentConfig(
        tenant_id=t,
        name="mp",
        model="openai_compatible",
        model_params={"temperature": 0.3, "max_tokens": 100},
    )
    await store.save_agent(a)
    got = await store.get_agent(t, a.id)
    assert got is not None
    assert got.model_params == {"temperature": 0.3, "max_tokens": 100}
