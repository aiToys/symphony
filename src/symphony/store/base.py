"""存储抽象与内存实现。

Store 负责 AgentConfig / Run / 动态 Skill 的持久化。
- InMemoryStore：进程内字典（开发 / 测试）。
- SQLiteStore：文件级持久化（无需外部服务，单机生产可用）。
两者均实现 Store Protocol，上层零改动切换。

复合主键 (tenant_id, id)：多租户隔离由主键本身保证，
不同租户可复用同一业务 id，杜绝单列主键下的跨租户 ID 占用。

代码内置 skill（BUILTIN_SKILLS）不落库，由 core/skills 内存注册表统一管理，
路由层在 list/get 时叠加暴露——store 只负责动态 skill，单一真相来源。
"""

from datetime import datetime
from typing import Protocol, runtime_checkable

from symphony.models.agent import (
    AgentConfig,
    MCPServerSpec,
    Run,
    RunStatus,
    RunStep,
    WebhookToolSpec,
)
from symphony.models.membership import Membership
from symphony.models.session import Session
from symphony.models.skill import SkillConfig
from symphony.models.tenant import Tenant
from symphony.models.user import User
from symphony.utils import utc_now


@runtime_checkable
class Store(Protocol):
    """存储接口（依赖倒置：API 与 core 只依赖此抽象，不依赖具体实现）。"""

    async def init(self) -> None:
        """初始化存储（建表等），幂等。内存实现为空操作。"""
        ...

    async def dispose(self) -> None:
        """释放资源（连接池等），优雅关闭时调用。内存实现为空操作。"""
        ...

    async def save_agent(self, agent: AgentConfig) -> None: ...

    async def get_agent(self, tenant_id: str, agent_id: str) -> AgentConfig | None: ...

    async def list_agents(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[AgentConfig]: ...

    async def delete_agent(self, tenant_id: str, agent_id: str) -> None: ...

    async def save_run(self, run: Run) -> None: ...

    async def get_run(self, tenant_id: str, run_id: str) -> Run | None: ...

    async def list_runs(
        self,
        tenant_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
        agent_id: str | None = None,
        thread_id: str | None = None,
    ) -> list[Run]: ...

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
    ) -> None: ...

    async def cancel_run_if_active(self, tenant_id: str, run_id: str) -> bool:
        """CAS 取消：仅当 run 非终态时标记 CANCELLED，返回是否更新（消除竞态覆写）。"""
        ...

    async def delete_old_runs(self, before: datetime) -> int:
        """删除 finished_at 早于 before 的终态 run，返回删除数（防表膨胀）。"""
        ...

    async def count_runs_by_status(self) -> dict[str, int]:
        """全局 run 计数（按 status 聚合，供 /metrics 暴露运维指标）。"""
        ...

    async def save_skill(self, skill: SkillConfig) -> None: ...

    async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None: ...

    async def list_skills(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[SkillConfig]: ...

    async def delete_skill(self, tenant_id: str, skill_id: str) -> None: ...

    async def save_mcp_server(self, server: MCPServerSpec) -> None: ...

    async def get_mcp_server(self, tenant_id: str, server_id: str) -> MCPServerSpec | None: ...

    async def list_mcp_servers(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[MCPServerSpec]: ...

    async def delete_mcp_server(self, tenant_id: str, server_id: str) -> None: ...

    async def save_webhook_tool(self, tool: WebhookToolSpec) -> None: ...

    async def get_webhook_tool(self, tenant_id: str, tool_id: str) -> WebhookToolSpec | None: ...

    async def list_webhook_tools(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[WebhookToolSpec]: ...

    async def delete_webhook_tool(self, tenant_id: str, tool_id: str) -> None: ...

    # ---------- 租户（顶层治理实体，无 tenant_id 隔离参数——用自身 id 标识）----------
    async def save_tenant(self, tenant: Tenant) -> None: ...

    async def get_tenant(self, tenant_id: str) -> Tenant | None: ...

    async def list_tenants(self, *, limit: int | None = None, offset: int = 0) -> list[Tenant]: ...

    # ---- User（顶层实体，无 tenant_id）----
    async def save_user(self, user: User) -> None: ...

    async def get_user(self, user_id: str) -> User | None: ...

    async def get_user_by_email(self, email: str) -> User | None: ...

    async def list_users(self, *, limit: int | None = None, offset: int = 0) -> list[User]: ...

    # ---- Membership（user × tenant 关联）----
    async def save_membership(self, membership: Membership) -> None: ...

    async def get_membership(self, tenant_id: str, user_id: str) -> Membership | None: ...

    async def list_memberships(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[Membership]: ...

    async def list_memberships_with_user(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[tuple[Membership, str | None]]:
        """列租户成员并一次性带出 user email（消除路由层 N+1）。"""

    async def list_user_memberships(
        self, user_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[Membership]: ...

    async def delete_membership(self, tenant_id: str, user_id: str) -> None: ...

    # ---- Session（顶层 opaque token）----
    async def save_session(self, session: Session) -> None: ...

    async def get_session(self, token: str) -> Session | None: ...

    async def delete_session(self, token: str) -> None: ...

    async def delete_user_sessions(self, user_id: str) -> None: ...


class InMemoryStore:
    """进程内存储实现。

    键为 (tenant_id, id) 复合键，租户隔离由键本身保证（跨租户天然不可见）。
    """

    def __init__(self) -> None:
        self._agents: dict[tuple[str, str], AgentConfig] = {}
        self._runs: dict[tuple[str, str], Run] = {}
        self._skills: dict[tuple[str, str], SkillConfig] = {}
        self._mcp_servers: dict[tuple[str, str], MCPServerSpec] = {}
        self._webhook_tools: dict[tuple[str, str], WebhookToolSpec] = {}
        # 租户为顶层实体，键即 id（无 tenant_id 复合）
        self._tenants: dict[str, Tenant] = {}
        self._users: dict[str, User] = {}
        self._memberships: dict[tuple[str, str], Membership] = {}
        self._sessions: dict[str, Session] = {}

    async def init(self) -> None:
        """内存存储无需初始化。"""

    async def dispose(self) -> None:
        """内存存储无需释放（对称实现，供 lifespan 统一调用）。"""

    async def save_agent(self, agent: AgentConfig) -> None:
        self._agents[(agent.tenant_id, agent.id)] = agent

    async def get_agent(self, tenant_id: str, agent_id: str) -> AgentConfig | None:
        return self._agents.get((tenant_id, agent_id))

    async def list_agents(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[AgentConfig]:
        items = [a for (t, _), a in self._agents.items() if t == tenant_id]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def delete_agent(self, tenant_id: str, agent_id: str) -> None:
        self._agents.pop((tenant_id, agent_id), None)

    async def save_run(self, run: Run) -> None:
        self._runs[(run.tenant_id, run.id)] = run

    async def get_run(self, tenant_id: str, run_id: str) -> Run | None:
        return self._runs.get((tenant_id, run_id))

    async def list_runs(
        self,
        tenant_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
        agent_id: str | None = None,
        thread_id: str | None = None,
    ) -> list[Run]:
        runs = [r for (t, _), r in self._runs.items() if t == tenant_id]
        if agent_id is not None:
            runs = [r for r in runs if r.agent_id == agent_id]
        if thread_id is not None:
            runs = [r for r in runs if r.thread_id == thread_id]
        runs = sorted(runs, key=lambda r: r.created_at, reverse=True)
        return runs[offset : offset + limit] if limit is not None else runs[offset:]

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
        run = self._runs.get((tenant_id, run_id))
        if run is None:
            return
        run.status = status
        if output is not None:
            run.output = output
        if steps is not None:
            run.steps = steps
        if error is not None:
            run.error = error
        if started_at is not None:
            run.started_at = started_at
        if finished_at is not None:
            run.finished_at = finished_at
        if token_usage is not None:
            run.token_usage = token_usage

    async def cancel_run_if_active(self, tenant_id: str, run_id: str) -> bool:
        """CAS 取消：仅当 run 非终态时标记 CANCELLED（同步无 await，原子）。"""
        run = self._runs.get((tenant_id, run_id))
        if run is None or run.status in (
            RunStatus.COMPLETED,
            RunStatus.FAILED,
            RunStatus.CANCELLED,
        ):
            return False
        run.status = RunStatus.CANCELLED
        run.finished_at = utc_now()
        return True

    async def delete_old_runs(self, before: datetime) -> int:
        stale = [
            k
            for k, r in self._runs.items()
            if r.status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED)
            and r.finished_at is not None
            and r.finished_at < before
        ]
        for k in stale:
            del self._runs[k]
        return len(stale)

    async def count_runs_by_status(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in self._runs.values():
            key = r.status.value if hasattr(r.status, "value") else str(r.status)
            counts[key] = counts.get(key, 0) + 1
        return counts

    async def save_skill(self, skill: SkillConfig) -> None:
        self._skills[(skill.tenant_id, skill.id)] = skill

    async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None:
        return self._skills.get((tenant_id, skill_id))

    async def list_skills(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[SkillConfig]:
        items = [s for (t, _), s in self._skills.items() if t == tenant_id]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def delete_skill(self, tenant_id: str, skill_id: str) -> None:
        self._skills.pop((tenant_id, skill_id), None)

    async def save_mcp_server(self, server: MCPServerSpec) -> None:
        self._mcp_servers[(server.tenant_id, server.id)] = server

    async def get_mcp_server(self, tenant_id: str, server_id: str) -> MCPServerSpec | None:
        return self._mcp_servers.get((tenant_id, server_id))

    async def list_mcp_servers(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[MCPServerSpec]:
        items = [s for (t, _), s in self._mcp_servers.items() if t == tenant_id]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def delete_mcp_server(self, tenant_id: str, server_id: str) -> None:
        self._mcp_servers.pop((tenant_id, server_id), None)

    async def save_webhook_tool(self, tool: WebhookToolSpec) -> None:
        self._webhook_tools[(tool.tenant_id, tool.id)] = tool

    async def get_webhook_tool(self, tenant_id: str, tool_id: str) -> WebhookToolSpec | None:
        return self._webhook_tools.get((tenant_id, tool_id))

    async def list_webhook_tools(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[WebhookToolSpec]:
        items = [t for (tn, _), t in self._webhook_tools.items() if tn == tenant_id]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def delete_webhook_tool(self, tenant_id: str, tool_id: str) -> None:
        self._webhook_tools.pop((tenant_id, tool_id), None)

    async def save_tenant(self, tenant: Tenant) -> None:
        self._tenants[tenant.id] = tenant

    async def get_tenant(self, tenant_id: str) -> Tenant | None:
        return self._tenants.get(tenant_id)

    async def list_tenants(self, *, limit: int | None = None, offset: int = 0) -> list[Tenant]:
        items = list(self._tenants.values())
        return items[offset : offset + limit] if limit is not None else items[offset:]

    # ---- User ----
    async def save_user(self, user: User) -> None:
        # email 唯一性预检：与 SQLiteStore 的 email unique=True 约束等价
        # （同 id 再存视为 upsert，不视为冲突）。API 层亦先 get_user_by_email 守门，
        # 此处为 store 直调路径（seed/测试/竞态兜底）提供对称保护。
        clash = next(
            (u for u in self._users.values() if u.email == user.email and u.id != user.id),
            None,
        )
        if clash is not None:
            raise ValueError(f"duplicate email: {user.email}")
        self._users[user.id] = user

    async def get_user(self, user_id: str) -> User | None:
        return self._users.get(user_id)

    async def get_user_by_email(self, email: str) -> User | None:
        return next((u for u in self._users.values() if u.email == email), None)

    async def list_users(self, *, limit: int | None = None, offset: int = 0) -> list[User]:
        items = list(self._users.values())
        return items[offset : offset + limit] if limit is not None else items[offset:]

    # ---- Membership ----
    async def save_membership(self, membership: Membership) -> None:
        self._memberships[(membership.tenant_id, membership.user_id)] = membership

    async def get_membership(self, tenant_id: str, user_id: str) -> Membership | None:
        return self._memberships.get((tenant_id, user_id))

    async def list_memberships(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[Membership]:
        items = [m for m in self._memberships.values() if m.tenant_id == tenant_id]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def list_memberships_with_user(
        self, tenant_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[tuple[Membership, str | None]]:
        # 单次遍历 + dict 查询，避免路由层逐成员 get_user 的 N+1
        items = [
            (m, self._users[m.user_id].email if m.user_id in self._users else None)
            for m in self._memberships.values()
            if m.tenant_id == tenant_id
        ]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def list_user_memberships(
        self, user_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[Membership]:
        items = [m for m in self._memberships.values() if m.user_id == user_id]
        return items[offset : offset + limit] if limit is not None else items[offset:]

    async def delete_membership(self, tenant_id: str, user_id: str) -> None:
        self._memberships.pop((tenant_id, user_id), None)

    # ---- Session ----
    async def save_session(self, session: Session) -> None:
        self._sessions[session.token] = session

    async def get_session(self, token: str) -> Session | None:
        return self._sessions.get(token)

    async def delete_session(self, token: str) -> None:
        self._sessions.pop(token, None)

    async def delete_user_sessions(self, user_id: str) -> None:
        # 边遍历边删（不重建整个 dict），与 SQLiteStore 的 DELETE WHERE 语义一致，
        # 避免重建瞬间丢弃并发 save_session 写入的新 session
        stale = [t for t, s in self._sessions.items() if s.user_id == user_id]
        for token in stale:
            self._sessions.pop(token, None)
