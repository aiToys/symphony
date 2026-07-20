"""SQLite 持久化存储实现。

文件级持久化，无需外部数据库服务，适合单机部署与开发验证。
生产可替换为 PostgresStore（同样实现 Store Protocol，零改动上层）。
"""

import json

from sqlalchemy import Column, DateTime, Integer, String, Text, or_, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from symphony.models.agent import AgentConfig, Run, RunStatus, RunStep
from symphony.models.skill import SkillConfig, SkillWorkflow


class Base(DeclarativeBase):
    pass


class AgentRow(Base):
    """Agent 配置表。"""

    __tablename__ = "agents"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)
    system_prompt = Column(Text, nullable=False)
    tools = Column(Text, nullable=False, default="[]")  # JSON 序列化
    model = Column(String, nullable=False, default="mock")
    created_at = Column(DateTime, nullable=False)


class RunRow(Base):
    """运行记录表。"""

    __tablename__ = "runs"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, index=True, nullable=False)
    agent_id = Column(String, index=True, nullable=False)
    input = Column(Text, nullable=False)
    output = Column(Text, nullable=False, default="")
    status = Column(String, nullable=False, default="queued")
    steps = Column(Text, nullable=False, default="[]")  # JSON 序列化
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class SkillRow(Base):
    """Skill 配置表。"""

    __tablename__ = "skills"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="")
    namespace = Column(String, nullable=False)
    priority = Column(Integer, nullable=False, default=0)
    tools = Column(Text, nullable=False, default="[]")
    prompt_fragment = Column(Text, nullable=False, default="")
    params = Column(Text, nullable=False, default="{}")
    workflow = Column(Text, nullable=True)
    builtin = Column(String, nullable=False, default="false")  # sqlite 无 bool
    source = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)


class SQLiteStore:
    """SQLite 异步存储。首次使用前需调用 init() 建表。"""

    def __init__(self, path: str = "symphony.db") -> None:
        self._engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        self._sessionmaker = async_sessionmaker(self._engine, expire_on_commit=False)
        self._initialized = False

    async def init(self) -> None:
        """建表（幂等）。"""
        if self._initialized:
            return
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self._initialized = True

    async def dispose(self) -> None:
        """释放数据库连接（优雅关闭，测试与生产均用）。"""
        await self._engine.dispose()

    async def save_agent(self, agent: AgentConfig) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_agent_to_row(agent))
            await session.commit()

    async def get_agent(self, tenant_id: str, agent_id: str) -> AgentConfig | None:
        async with self._sessionmaker() as session:
            row = await session.get(AgentRow, agent_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return _agent_from_row(row)

    async def list_agents(self, tenant_id: str) -> list[AgentConfig]:
        async with self._sessionmaker() as session:
            rows = (
                (await session.execute(select(AgentRow).where(AgentRow.tenant_id == tenant_id)))
                .scalars()
                .all()
            )
            return [_agent_from_row(r) for r in rows]

    async def list_runs(self, tenant_id: str) -> list[Run]:
        async with self._sessionmaker() as session:
            rows = (
                (await session.execute(select(RunRow).where(RunRow.tenant_id == tenant_id)))
                .scalars()
                .all()
            )
            return [_run_from_row(r) for r in rows]

    async def save_run(self, run: Run) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_run_to_row(run))
            await session.commit()

    async def get_run(self, tenant_id: str, run_id: str) -> Run | None:
        async with self._sessionmaker() as session:
            row = await session.get(RunRow, run_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return _run_from_row(row)

    async def update_run(
        self,
        tenant_id: str,
        run_id: str,
        *,
        status: RunStatus,
        output: str | None = None,
        steps: list[RunStep] | None = None,
        error: str | None = None,
        started_at=None,
        finished_at=None,
    ) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(RunRow, run_id)
            if row is None or row.tenant_id != tenant_id:
                return
            row.status = status.value
            if output is not None:
                row.output = output
            if steps is not None:
                row.steps = json.dumps([s.model_dump() for s in steps])
            if error is not None:
                row.error = error
            if started_at is not None:
                row.started_at = started_at
            if finished_at is not None:
                row.finished_at = finished_at
            await session.commit()

    async def save_skill(self, skill: SkillConfig) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_skill_to_row(skill))
            await session.commit()

    async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None:
        async with self._sessionmaker() as session:
            row = await session.get(SkillRow, skill_id)
            if row is None or (row.tenant_id != tenant_id and row.tenant_id != "_builtin"):
                return None
            return _skill_from_row(row)

    async def list_skills(self, tenant_id: str) -> list[SkillConfig]:
        async with self._sessionmaker() as session:
            rows = (
                (
                    await session.execute(
                        select(SkillRow).where(
                            or_(
                                SkillRow.tenant_id == tenant_id,
                                SkillRow.tenant_id == "_builtin",
                            )
                        )
                    )
                )
                .scalars()
                .all()
            )
            return [_skill_from_row(r) for r in rows]

    async def delete_skill(self, tenant_id: str, skill_id: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(SkillRow, skill_id)
            if row is None or row.tenant_id != tenant_id:
                return
            await session.delete(row)
            await session.commit()


class PostgresStore(SQLiteStore):
    """PostgreSQL 存储（生产级，需 Postgres 服务 + DATABASE_URL）。

    复用 SQLiteStore 的全部 CRUD 逻辑（SQLAlchemy 抽象，方言无关），
    仅重写连接构造。JSON 以 Text + json 序列化存储，Postgres 同样支持。
    """

    def __init__(self, url: str) -> None:
        # 不调用 super().__init__（其使用 sqlite 路径），自行初始化引擎
        self._engine = create_async_engine(url, pool_pre_ping=True)
        self._sessionmaker = async_sessionmaker(self._engine, expire_on_commit=False)
        self._initialized = False


def _agent_to_row(agent: AgentConfig) -> AgentRow:
    return AgentRow(
        id=agent.id,
        tenant_id=agent.tenant_id,
        name=agent.name,
        system_prompt=agent.system_prompt,
        tools=json.dumps(agent.tools),
        model=agent.model,
        created_at=agent.created_at,
    )


def _agent_from_row(row: AgentRow) -> AgentConfig:
    return AgentConfig(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        system_prompt=row.system_prompt,
        tools=json.loads(row.tools or "[]"),
        model=row.model,
        created_at=row.created_at,
    )


def _run_to_row(run: Run) -> RunRow:
    return RunRow(
        id=run.id,
        tenant_id=run.tenant_id,
        agent_id=run.agent_id,
        input=run.input,
        output=run.output,
        status=run.status.value,
        steps=json.dumps([s.model_dump() for s in run.steps]),
        error=run.error,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


def _run_from_row(row: RunRow) -> Run:
    return Run(
        id=row.id,
        tenant_id=row.tenant_id,
        agent_id=row.agent_id,
        input=row.input,
        output=row.output,
        status=RunStatus(row.status),
        steps=[RunStep(**s) for s in json.loads(row.steps or "[]")],
        error=row.error,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def _skill_to_row(skill: SkillConfig) -> SkillRow:
    return SkillRow(
        id=skill.id,
        tenant_id=skill.tenant_id,
        name=skill.name,
        description=skill.description,
        namespace=skill.namespace,
        priority=skill.priority,
        tools=json.dumps(skill.tools),
        prompt_fragment=skill.prompt_fragment,
        params=json.dumps(skill.params),
        workflow=json.dumps(skill.workflow.model_dump()) if skill.workflow else None,
        builtin="true" if skill.builtin else "false",
        source=skill.source,
        created_at=skill.created_at,
    )


def _skill_from_row(row: SkillRow) -> SkillConfig:
    return SkillConfig(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        description=row.description,
        namespace=row.namespace,
        priority=row.priority,
        tools=json.loads(row.tools or "[]"),
        prompt_fragment=row.prompt_fragment,
        params=json.loads(row.params or "{}"),
        workflow=SkillWorkflow(**json.loads(row.workflow)) if row.workflow else None,
        builtin=row.builtin == "true",
        source=row.source,
        created_at=row.created_at,
    )
