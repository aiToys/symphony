"""SQLite 持久化存储实现。

文件级持久化，无需外部数据库服务，适合单机部署与开发验证。
生产可替换为 PostgresStore（同样实现 Store Protocol，零改动上层）。
"""

import json
from datetime import datetime
from typing import Literal, cast

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, event, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from symphony.models.agent import (
    AgentConfig,
    MCPServerSpec,
    Run,
    RunStatus,
    RunStep,
    WebhookToolSpec,
)
from symphony.models.membership import Membership, Role
from symphony.models.session import Session
from symphony.models.skill import SkillConfig, SkillWorkflow
from symphony.models.tenant import Tenant, TenantStatus
from symphony.models.user import User, UserStatus
from symphony.utils import aware_utc


class Base(DeclarativeBase):
    pass


def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:
    """每个新连接设置 WAL 与忙等待，提升并发写性能（仅 sqlite 生效）。"""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()


class AgentRow(Base):
    """Agent 配置表。

    复合主键 (tenant_id, id)：不同租户可复用同一 agent id，DB 层强制隔离，
    防止单列主键下的跨租户 ID 占用（DoS）。
    """

    __tablename__ = "agents"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    tools: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 序列化
    # Skill ID 列表（引用 skill 资源）
    skill_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 序列化
    # 引用 mcp_servers / webhook_tools 资源 ID（独立表存储，agent 仅持引用，避免重复配置）
    mcp_server_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 序列化
    webhook_tool_ids: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 序列化
    model: Mapped[str] = mapped_column(String, nullable=False, default="mock")
    model_params: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RunRow(Base):
    """运行记录表（复合主键 (tenant_id, id)）。"""

    __tablename__ = "runs"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)
    output: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String, nullable=False, default="queued")
    steps: Mapped[str] = mapped_column(Text, nullable=False, default="[]")  # JSON 序列化
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    thread_id: Mapped[str] = mapped_column(String, nullable=False, default="")
    token_usage: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON 序列化
    kind: Mapped[str] = mapped_column(String, nullable=False, default="single")


class SkillRow(Base):
    """Skill 配置表（复合主键 (tenant_id, id)）。"""

    __tablename__ = "skills"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    namespace: Mapped[str] = mapped_column(String, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tools: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    prompt_fragment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    params: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    workflow: Mapped[str | None] = mapped_column(Text, nullable=True)
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class McpServerRow(Base):
    """MCP server 资源表（复合主键 (tenant_id, id)）。

    独立存储：多 agent 经 AgentConfig.mcp_server_ids 引用同一 server，
    集中管理 url/headers（含 token），轮换一处生效。
    """

    __tablename__ = "mcp_servers"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    transport: Mapped[str] = mapped_column(String, nullable=False, default="streamable_http")
    url: Mapped[str] = mapped_column(Text, nullable=False)
    headers: Mapped[str] = mapped_column(Text, nullable=False, default="{}")  # JSON 序列化
    timeout: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WebhookToolRow(Base):
    """Webhook 工具资源表（复合主键 (tenant_id, id)）。

    独立存储：把业务 HTTP 接口包装成可复用工具，多 agent 引用。
    """

    __tablename__ = "webhook_tools"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    url: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(String, nullable=False, default="POST")
    params: Mapped[str] = mapped_column(Text, nullable=False, default="{}")  # JSON 序列化
    headers: Mapped[str] = mapped_column(Text, nullable=False, default="{}")  # JSON 序列化
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantRow(Base):
    """租户表（顶层治理实体，单列主键 id——无 tenant_id 隔离列）。"""

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserRow(Base):
    """用户表（顶层实体，单列主键 id，email 唯一）。"""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MembershipRow(Base):
    """成员关系表（复合主键 tenant_id + user_id）。"""

    __tablename__ = "memberships"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    role: Mapped[str] = mapped_column(String, nullable=False, default="member")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SessionRow(Base):
    """登录会话表（顶层，token 主键）。"""

    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SQLiteStore:
    """SQLite 异步存储。首次使用前需调用 init() 建表。"""

    def __init__(self, path: str = "symphony.db") -> None:
        # WAL + busy_timeout 提升高并发写性能与可靠性（默认 rollback journal 写时全库锁）
        self._engine = create_async_engine(
            f"sqlite+aiosqlite:///{path}",
            connect_args={"timeout": 30},
        )
        event.listens_for(self._engine.sync_engine, "connect")(_set_sqlite_pragmas)
        self._sessionmaker = async_sessionmaker(self._engine, expire_on_commit=False)
        self._initialized = False

    async def init(self) -> None:
        """建表（幂等）+ 旧库列迁移。

        create_all 仅 CREATE 不存在的新表/列，对已存在的 agents 表不会补
        mcp_server_ids/webhook_tool_ids 列（旧库升级会 AttributeError），
        故建表后对 agents 表幂等 ALTER ADD COLUMN。
        """
        if self._initialized:
            return
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await self._migrate_agent_columns(conn)
        self._initialized = True

    async def _migrate_agent_columns(self, conn) -> None:
        """幂等补齐 agents 表引用列（旧库 custom_tools/mcp_servers 被引用列替代）。

        跨方言：用 inspector.get_columns 检测列存在性（sqlite/postgres 通用）。
        """

        def _agent_columns(sync_conn) -> set[str]:
            from sqlalchemy import inspect
            from sqlalchemy.exc import NoSuchTableError

            try:
                return {c["name"] for c in inspect(sync_conn).get_columns("agents")}
            except NoSuchTableError:
                # agents 表尚未创建（init 中 create_all 已先执行，正常不会到这）
                return set()

        existing = await conn.run_sync(_agent_columns)
        for col, default in [
            ("skill_ids", "'[]'"),
            ("mcp_server_ids", "'[]'"),
            ("webhook_tool_ids", "'[]'"),
        ]:
            if col not in existing:
                await conn.execute(
                    text(f"ALTER TABLE agents ADD COLUMN {col} TEXT NOT NULL DEFAULT {default}")
                )

    async def dispose(self) -> None:
        """释放数据库连接（优雅关闭，测试与生产均用）。"""
        await self._engine.dispose()

    async def save_agent(self, agent: AgentConfig) -> None:
        # 复合主键 (tenant_id, id)：不同租户互不冲突，无需跨租户校验
        async with self._sessionmaker() as session:
            await session.merge(_agent_to_row(agent))
            await session.commit()

    async def get_agent(self, tenant_id: str, agent_id: str) -> AgentConfig | None:
        async with self._sessionmaker() as session:
            row = await session.get(AgentRow, (tenant_id, agent_id))
            return _agent_from_row(row) if row is not None else None

    async def list_agents(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[AgentConfig]:
        async with self._sessionmaker() as session:
            stmt = select(AgentRow).where(AgentRow.tenant_id == tenant_id)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_agent_from_row(r) for r in rows]

    async def delete_agent(self, tenant_id: str, agent_id: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(AgentRow, (tenant_id, agent_id))
            if row is None:
                return
            await session.delete(row)
            await session.commit()

    async def list_runs(
        self,
        tenant_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
        agent_id: str | None = None,
        thread_id: str | None = None,
    ) -> list[Run]:
        async with self._sessionmaker() as session:
            stmt = select(RunRow).where(RunRow.tenant_id == tenant_id)
            if agent_id is not None:
                stmt = stmt.where(RunRow.agent_id == agent_id)
            if thread_id is not None:
                stmt = stmt.where(RunRow.thread_id == thread_id)
            stmt = stmt.order_by(RunRow.created_at.desc())
            if limit is not None:
                stmt = stmt.limit(limit)
            stmt = stmt.offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_run_from_row(r) for r in rows]

    async def save_run(self, run: Run) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_run_to_row(run))
            await session.commit()

    async def get_run(self, tenant_id: str, run_id: str) -> Run | None:
        async with self._sessionmaker() as session:
            row = await session.get(RunRow, (tenant_id, run_id))
            return _run_from_row(row) if row is not None else None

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
        token_usage: dict[str, int] | None = None,
    ) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(RunRow, (tenant_id, run_id))
            if row is None:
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
            if token_usage is not None:
                row.token_usage = json.dumps(token_usage)
            await session.commit()

    async def cancel_run_if_active(self, tenant_id: str, run_id: str) -> bool:
        """CAS 取消：SQL 层原子检查非终态再更新，消除 TOCTOU 竞态。"""
        from sqlalchemy import update as _update

        from symphony.utils import utc_now

        async with self._sessionmaker() as session:
            result = await session.execute(
                _update(RunRow)
                .where(
                    RunRow.tenant_id == tenant_id,
                    RunRow.id == run_id,
                    RunRow.status.not_in(
                        [
                            RunStatus.COMPLETED.value,
                            RunStatus.FAILED.value,
                            RunStatus.CANCELLED.value,
                        ]
                    ),
                )
                .values(status=RunStatus.CANCELLED.value, finished_at=utc_now())
            )
            await session.commit()
            return (getattr(result, "rowcount", 0) or 0) > 0

    async def delete_old_runs(self, before: datetime) -> int:
        """删除 finished_at 早于 before 的终态 run（跨租户，仅终态安全）。"""
        from sqlalchemy import delete as _delete

        async with self._sessionmaker() as session:
            result = await session.execute(
                _delete(RunRow).where(
                    RunRow.finished_at < before,
                    RunRow.status.in_(
                        [
                            RunStatus.COMPLETED.value,
                            RunStatus.FAILED.value,
                            RunStatus.CANCELLED.value,
                        ]
                    ),
                )
            )
            await session.commit()
            return getattr(result, "rowcount", 0) or 0

    async def count_runs_by_status(self) -> dict[str, int]:
        from sqlalchemy import func as _func

        async with self._sessionmaker() as session:
            rows = (
                await session.execute(select(RunRow.status, _func.count()).group_by(RunRow.status))
            ).all()
            return {row[0]: row[1] for row in rows}

    async def save_skill(self, skill: SkillConfig) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_skill_to_row(skill))
            await session.commit()

    async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None:
        async with self._sessionmaker() as session:
            row = await session.get(SkillRow, (tenant_id, skill_id))
            return _skill_from_row(row) if row is not None else None

    async def list_skills(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[SkillConfig]:
        async with self._sessionmaker() as session:
            stmt = select(SkillRow).where(SkillRow.tenant_id == tenant_id)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_skill_from_row(r) for r in rows]

    async def delete_skill(self, tenant_id: str, skill_id: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(SkillRow, (tenant_id, skill_id))
            if row is None:
                return
            await session.delete(row)
            await session.commit()

    # ---- MCP server CRUD ----
    async def save_mcp_server(self, server: MCPServerSpec) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_mcp_server_to_row(server))
            await session.commit()

    async def get_mcp_server(self, tenant_id: str, server_id: str) -> MCPServerSpec | None:
        async with self._sessionmaker() as session:
            row = await session.get(McpServerRow, (tenant_id, server_id))
            return _mcp_server_from_row(row) if row is not None else None

    async def list_mcp_servers(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[MCPServerSpec]:
        async with self._sessionmaker() as session:
            stmt = select(McpServerRow).where(McpServerRow.tenant_id == tenant_id)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_mcp_server_from_row(r) for r in rows]

    async def delete_mcp_server(self, tenant_id: str, server_id: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(McpServerRow, (tenant_id, server_id))
            if row is None:
                return
            await session.delete(row)
            await session.commit()

    # ---- Webhook tool CRUD ----
    async def save_webhook_tool(self, tool: WebhookToolSpec) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_webhook_tool_to_row(tool))
            await session.commit()

    async def get_webhook_tool(self, tenant_id: str, tool_id: str) -> WebhookToolSpec | None:
        async with self._sessionmaker() as session:
            row = await session.get(WebhookToolRow, (tenant_id, tool_id))
            return _webhook_tool_from_row(row) if row is not None else None

    async def list_webhook_tools(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[WebhookToolSpec]:
        async with self._sessionmaker() as session:
            stmt = select(WebhookToolRow).where(WebhookToolRow.tenant_id == tenant_id)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_webhook_tool_from_row(r) for r in rows]

    async def delete_webhook_tool(self, tenant_id: str, tool_id: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(WebhookToolRow, (tenant_id, tool_id))
            if row is None:
                return
            await session.delete(row)
            await session.commit()

    # ---- 租户（顶层实体，单列主键 id，无 tenant_id 隔离）----
    async def save_tenant(self, tenant: Tenant) -> None:
        async with self._sessionmaker() as session:
            await session.merge(
                TenantRow(
                    id=tenant.id,
                    name=tenant.name,
                    status=tenant.status.value,
                    created_at=tenant.created_at,
                )
            )
            await session.commit()

    async def get_tenant(self, tenant_id: str) -> Tenant | None:
        async with self._sessionmaker() as session:
            row = await session.get(TenantRow, tenant_id)
            return _tenant_from_row(row) if row is not None else None

    async def list_tenants(self, *, limit: int | None = None, offset: int = 0) -> list[Tenant]:
        async with self._sessionmaker() as session:
            stmt = select(TenantRow)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.scalars(stmt)).all()
            return [_tenant_from_row(r) for r in rows]

    # ---- User（顶层）----
    async def save_user(self, user: User) -> None:
        async with self._sessionmaker() as session:
            # email 唯一性预检：与 InMemoryStore.save_user 对称，提供语义化 ValueError
            # （同 id 再存视为 upsert，不视为冲突）；DB 的 unique=True 约束是并发兜底
            clash = (
                (
                    await session.execute(
                        select(UserRow).where(UserRow.email == user.email, UserRow.id != user.id)
                    )
                )
                .scalars()
                .first()
            )
            if clash is not None:
                raise ValueError(f"duplicate email: {user.email}")
            await session.merge(_user_to_row(user))
            await session.commit()

    async def get_user(self, user_id: str) -> User | None:
        async with self._sessionmaker() as session:
            row = await session.get(UserRow, user_id)
            return _user_from_row(row) if row is not None else None

    async def get_user_by_email(self, email: str) -> User | None:
        async with self._sessionmaker() as session:
            row = (
                await session.execute(select(UserRow).where(UserRow.email == email))
            ).scalar_one_or_none()
            return _user_from_row(row) if row is not None else None

    async def list_users(self, *, limit: int | None = None, offset: int = 0) -> list[User]:
        async with self._sessionmaker() as session:
            stmt = select(UserRow)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.scalars(stmt)).all()
            return [_user_from_row(r) for r in rows]

    # ---- Membership ----
    async def save_membership(self, membership: Membership) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_membership_to_row(membership))
            await session.commit()

    async def get_membership(self, tenant_id: str, user_id: str) -> Membership | None:
        async with self._sessionmaker() as session:
            row = await session.get(MembershipRow, (tenant_id, user_id))
            return _membership_from_row(row) if row is not None else None

    async def list_memberships(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[Membership]:
        async with self._sessionmaker() as session:
            stmt = select(MembershipRow).where(MembershipRow.tenant_id == tenant_id)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_membership_from_row(r) for r in rows]

    async def list_memberships_with_user(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[tuple[Membership, str | None]]:
        # 单条 join 查询带出 email，消除路由层逐成员 get_user 的 N+1
        async with self._sessionmaker() as session:
            stmt = (
                select(MembershipRow, UserRow.email)
                .join(UserRow, UserRow.id == MembershipRow.user_id)
                .where(MembershipRow.tenant_id == tenant_id)
            )
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).all()
            return [(_membership_from_row(m), email) for m, email in rows]

    async def list_user_memberships(
        self, user_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[Membership]:
        async with self._sessionmaker() as session:
            stmt = select(MembershipRow).where(MembershipRow.user_id == user_id)
            if limit is not None:
                stmt = stmt.limit(limit).offset(offset)
            rows = (await session.execute(stmt)).scalars().all()
            return [_membership_from_row(r) for r in rows]

    async def delete_membership(self, tenant_id: str, user_id: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(MembershipRow, (tenant_id, user_id))
            if row is None:
                return
            await session.delete(row)
            await session.commit()

    # ---- Session ----
    async def save_session(self, session_obj: Session) -> None:
        async with self._sessionmaker() as session:
            await session.merge(_session_to_row(session_obj))
            await session.commit()

    async def get_session(self, token: str) -> Session | None:
        async with self._sessionmaker() as session:
            row = await session.get(SessionRow, token)
            return _session_from_row(row) if row is not None else None

    async def delete_session(self, token: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(SessionRow, token)
            if row is None:
                return
            await session.delete(row)
            await session.commit()

    async def delete_user_sessions(self, user_id: str) -> None:
        from sqlalchemy import delete as _delete

        async with self._sessionmaker() as session:
            await session.execute(_delete(SessionRow).where(SessionRow.user_id == user_id))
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
        skill_ids=json.dumps(agent.skill_ids),
        mcp_server_ids=json.dumps(agent.mcp_server_ids),
        webhook_tool_ids=json.dumps(agent.webhook_tool_ids),
        model=agent.model,
        model_params=json.dumps(agent.model_params),
        created_at=agent.created_at,
    )


def _agent_from_row(row: AgentRow) -> AgentConfig:
    return AgentConfig(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        system_prompt=row.system_prompt,
        tools=json.loads(row.tools or "[]"),
        skill_ids=json.loads(row.skill_ids or "[]"),
        mcp_server_ids=json.loads(row.mcp_server_ids or "[]"),
        webhook_tool_ids=json.loads(row.webhook_tool_ids or "[]"),
        model=row.model,
        model_params=json.loads(row.model_params or "{}"),
        created_at=aware_utc(row.created_at),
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
        thread_id=run.thread_id,
        token_usage=json.dumps(run.token_usage) if run.token_usage is not None else None,
        kind=run.kind,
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
        created_at=aware_utc(row.created_at),
        started_at=aware_utc(row.started_at),
        finished_at=aware_utc(row.finished_at),
        thread_id=row.thread_id,
        token_usage=json.loads(row.token_usage) if row.token_usage else None,
        kind=row.kind,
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
        builtin=skill.builtin,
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
        builtin=bool(row.builtin),
        source=row.source,
        created_at=aware_utc(row.created_at),
    )


def _mcp_server_to_row(server: MCPServerSpec) -> McpServerRow:
    return McpServerRow(
        id=server.id,
        tenant_id=server.tenant_id,
        name=server.name,
        transport=server.transport,
        url=server.url,
        headers=json.dumps(server.headers),
        timeout=server.timeout,
        created_at=server.created_at,
    )


def _mcp_server_from_row(row: McpServerRow) -> MCPServerSpec:
    return MCPServerSpec(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        transport=cast(Literal["streamable_http", "sse"], row.transport),
        url=row.url,
        headers=json.loads(row.headers or "{}"),
        timeout=row.timeout,
        created_at=aware_utc(row.created_at),
    )


def _webhook_tool_to_row(tool: WebhookToolSpec) -> WebhookToolRow:
    return WebhookToolRow(
        id=tool.id,
        tenant_id=tool.tenant_id,
        name=tool.name,
        description=tool.description,
        url=tool.url,
        method=tool.method,
        params=json.dumps(tool.params),
        headers=json.dumps(tool.headers),
        created_at=tool.created_at,
    )


def _webhook_tool_from_row(row: WebhookToolRow) -> WebhookToolSpec:
    return WebhookToolSpec(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        description=row.description,
        url=row.url,
        method=cast(Literal["GET", "POST"], row.method),
        params=json.loads(row.params or "{}"),
        headers=json.loads(row.headers or "{}"),
        created_at=aware_utc(row.created_at),
    )


def _tenant_from_row(row: TenantRow) -> Tenant:
    return Tenant(
        id=row.id,
        name=row.name,
        status=TenantStatus(row.status),
        created_at=aware_utc(row.created_at),
    )


def _user_to_row(user: User) -> UserRow:
    return UserRow(
        id=user.id,
        email=user.email,
        password_hash=user.password_hash,
        is_platform_admin=user.is_platform_admin,
        status=user.status.value,
        created_at=user.created_at,
    )


def _user_from_row(row: UserRow) -> User:
    return User(
        id=row.id,
        email=row.email,
        password_hash=row.password_hash,
        is_platform_admin=bool(row.is_platform_admin),
        status=UserStatus(row.status),
        created_at=aware_utc(row.created_at),
    )


def _membership_to_row(m: Membership) -> MembershipRow:
    return MembershipRow(
        tenant_id=m.tenant_id,
        user_id=m.user_id,
        role=m.role.value,
        created_at=m.created_at,
    )


def _membership_from_row(row: MembershipRow) -> Membership:
    return Membership(
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        role=Role(row.role),
        created_at=aware_utc(row.created_at),
    )


def _session_to_row(s: Session) -> SessionRow:
    return SessionRow(
        token=s.token,
        user_id=s.user_id,
        expires_at=s.expires_at,
        created_at=s.created_at,
    )


def _session_from_row(row: SessionRow) -> Session:
    return Session(
        token=row.token,
        user_id=row.user_id,
        expires_at=aware_utc(row.expires_at),
        created_at=aware_utc(row.created_at),
    )
