"""存储抽象与内存实现。

Store 负责 AgentConfig 与 Run 的持久化。
- InMemoryStore：进程内字典（开发 / 测试）。
- SQLiteStore：文件级持久化（无需外部服务，单机生产可用）。
两者均实现 Store Protocol，上层零改动切换。
"""

from typing import Protocol, runtime_checkable

from symphony.models.agent import AgentConfig, Run, RunStatus, RunStep
from symphony.models.skill import SkillConfig


@runtime_checkable
class Store(Protocol):
    """存储接口（依赖倒置：API 与 core 只依赖此抽象，不依赖具体实现）。"""

    async def init(self) -> None:
        """初始化存储（建表等），幂等。内存实现为空操作。"""
        ...

    async def save_agent(self, agent: AgentConfig) -> None: ...

    async def get_agent(self, tenant_id: str, agent_id: str) -> AgentConfig | None: ...

    async def list_agents(self, tenant_id: str) -> list[AgentConfig]: ...

    async def save_run(self, run: Run) -> None: ...

    async def get_run(self, tenant_id: str, run_id: str) -> Run | None: ...

    async def list_runs(self, tenant_id: str) -> list[Run]: ...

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
    ) -> None: ...

    async def save_skill(self, skill: SkillConfig) -> None: ...

    async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None: ...

    async def list_skills(self, tenant_id: str) -> list[SkillConfig]: ...

    async def delete_skill(self, tenant_id: str, skill_id: str) -> None: ...


class InMemoryStore:
    """进程内存储实现。按 tenant_id 做行级隔离（跨租户不可见）。"""

    def __init__(self) -> None:
        self._agents: dict[str, AgentConfig] = {}
        self._runs: dict[str, Run] = {}
        self._skills: dict[str, SkillConfig] = {}

    async def init(self) -> None:
        """内存存储无需初始化。"""

    async def save_agent(self, agent: AgentConfig) -> None:
        self._agents[agent.id] = agent

    async def get_agent(self, tenant_id: str, agent_id: str) -> AgentConfig | None:
        agent = self._agents.get(agent_id)
        if agent is None or agent.tenant_id != tenant_id:
            return None
        return agent

    async def list_agents(self, tenant_id: str) -> list[AgentConfig]:
        return [a for a in self._agents.values() if a.tenant_id == tenant_id]

    async def save_run(self, run: Run) -> None:
        self._runs[run.id] = run

    async def get_run(self, tenant_id: str, run_id: str) -> Run | None:
        run = self._runs.get(run_id)
        if run is None or run.tenant_id != tenant_id:
            return None
        return run

    async def list_runs(self, tenant_id: str) -> list[Run]:
        return [r for r in self._runs.values() if r.tenant_id == tenant_id]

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
        run = await self.get_run(tenant_id, run_id)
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

    async def save_skill(self, skill: SkillConfig) -> None:
        self._skills[skill.id] = skill

    async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None:
        skill = self._skills.get(skill_id)
        if skill is None or (skill.tenant_id != tenant_id and skill.tenant_id != "_builtin"):
            return None
        return skill

    async def list_skills(self, tenant_id: str) -> list[SkillConfig]:
        return [
            s
            for s in self._skills.values()
            if s.tenant_id == tenant_id or s.tenant_id == "_builtin"
        ]

    async def delete_skill(self, tenant_id: str, skill_id: str) -> None:
        skill = self._skills.get(skill_id)
        if skill and skill.tenant_id == tenant_id:
            del self._skills[skill_id]
