"""领域模型：Agent 配置、运行记录、运行步骤。

所有模型带 tenant_id，实现多租户行级隔离。
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid4().hex


class RunStatus(str, Enum):
    """运行状态机：queued -> running -> completed | failed。"""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AgentConfig(BaseModel):
    """Agent 配置（持久化于 Store）。"""

    id: str = Field(default_factory=_uuid)
    tenant_id: str
    name: str
    system_prompt: str = ""
    # 工具名列表，引用 core.tools 中预置的工具
    tools: list[str] = Field(default_factory=list)
    # Skill ID 列表，用于动态挂载能力
    skill_ids: list[str] = Field(default_factory=list)
    # 模型标识：mock | openai
    model: str = "mock"
    created_at: datetime = Field(default_factory=_now)


class RunStep(BaseModel):
    """运行步骤：记录 LLM 决策与工具调用结果，用于可观测。"""

    role: str  # ai | tool
    content: str = ""
    # role=ai 时记录 LLM 发起的工具调用
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    # role=tool 时记录对应的工具调用 id 与工具名
    tool_call_id: str | None = None
    name: str | None = None


class Run(BaseModel):
    """运行记录：一次 agent 执行的全过程。"""

    id: str = Field(default_factory=_uuid)
    tenant_id: str
    agent_id: str
    input: str
    output: str = ""
    status: RunStatus = RunStatus.QUEUED
    steps: list[RunStep] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime = Field(default_factory=_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
