"""API 请求 / 响应模型。

与领域模型解耦：请求模型校验输入，响应模型控制对外暴露的字段，
便于后续演进时不影响领域层。
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from symphony.models.agent import AgentConfig, Run, RunStatus
from symphony.models.skill import SkillConfig, SkillWorkflow


class CreateAgentRequest(BaseModel):
    name: str
    system_prompt: str = "You are a helpful assistant."
    tools: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    model: str = "mock"  # mock | openai | anthropic | openai_compatible | 具体模型名


class CreateRunRequest(BaseModel):
    input: str
    mode: str = "async"  # sync | async


class TeamRunRequest(BaseModel):
    supervisor_id: str
    worker_ids: list[str]
    input: str
    mode: str = "async"  # sync | async


class PipelineRequest(BaseModel):
    agent_ids: list[str]
    input: str
    mode: str = "async"  # sync | async


class FanoutRequest(BaseModel):
    agent_ids: list[str]
    input: str
    mode: str = "async"  # sync | async


class AgentResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    system_prompt: str
    tools: list[str]
    skill_ids: list[str]
    model: str
    created_at: datetime

    @classmethod
    def from_agent(cls, agent: AgentConfig) -> "AgentResponse":
        return cls.model_validate(agent.model_dump())


class CreateSkillRequest(BaseModel):
    name: str
    description: str = ""
    namespace: str = ""
    priority: int = 0
    tools: list[str] = Field(default_factory=list)
    prompt_fragment: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    workflow: SkillWorkflow | None = None


class SkillResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    description: str
    namespace: str
    priority: int
    tools: list[str]
    prompt_fragment: str
    params: dict[str, Any]
    workflow: dict[str, Any] | None
    builtin: bool
    created_at: datetime

    @classmethod
    def from_skill(cls, skill: SkillConfig) -> "SkillResponse":
        return cls.model_validate(skill.model_dump())


class RunResponse(BaseModel):
    id: str
    tenant_id: str
    agent_id: str
    input: str
    output: str
    status: RunStatus
    steps: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @classmethod
    def from_run(cls, run: Run) -> "RunResponse":
        return cls(
            id=run.id,
            tenant_id=run.tenant_id,
            agent_id=run.agent_id,
            input=run.input,
            output=run.output,
            status=run.status,
            steps=[s.model_dump() for s in run.steps],
            error=run.error,
            created_at=run.created_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )
