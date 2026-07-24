"""领域模型：Agent 配置、运行记录、运行步骤。

所有模型带 tenant_id，实现多租户行级隔离。
"""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from symphony.utils import utc_now, uuid_hex, validate_safe_url


class RunStatus(StrEnum):
    """运行状态机：queued -> running -> completed | failed | cancelled。"""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WebhookToolSpec(BaseModel):
    """自定义 HTTP webhook 工具：把任意 HTTP 接口包装成 agent 可调用工具。

    用于在没有内置工具/MCP server 时，让 agent 调用业务自有 API（查询订单、
    触发动作等）。``params`` 为 JSON Schema，LLM 据此结构化生成调用参数。
    """

    id: str = Field(default_factory=uuid_hex)
    tenant_id: str
    name: str
    description: str = ""
    url: str
    method: Literal["GET", "POST"] = "POST"
    # JSON Schema：{field: {"type": "string|number|integer|boolean", "description": ..., "default": ...}}
    params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict, max_length=32)
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        return validate_safe_url(v)

    @field_validator("headers")
    @classmethod
    def _validate_headers(cls, v: dict[str, str]) -> dict[str, str]:
        """限制 header key/value 长度，防巨型 header 内存驻留。"""
        for k, val in v.items():
            if len(k) > 100 or len(val) > 2000:
                raise ValueError("header key/value 过长（key<=100, value<=2000）")
        return v


class MCPServerSpec(BaseModel):
    """MCP server 接入配置（远程 transport）。

    把外部 MCP server 的工具动态加载为 agent 可用工具，复用整个 MCP 生态
    （github / filesystem / slack / 向量检索 …）。仅支持远程 transport——
    stdio（子进程）生命周期管理留后续版本。
    """

    id: str = Field(default_factory=uuid_hex)
    tenant_id: str
    name: str
    transport: Literal["streamable_http", "sse"] = "streamable_http"
    url: str
    headers: dict[str, str] = Field(default_factory=dict, max_length=32)
    # 调用超时（秒）；None 用 langchain-mcp-adapters 默认
    timeout: float | None = Field(default=None, ge=0)
    created_at: datetime = Field(default_factory=utc_now)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, v: str) -> str:
        return validate_safe_url(v)

    @field_validator("headers")
    @classmethod
    def _validate_headers(cls, v: dict[str, str]) -> dict[str, str]:
        """限制 header key/value 长度，防巨型 header 内存驻留。"""
        for k, val in v.items():
            if len(k) > 100 or len(val) > 2000:
                raise ValueError("header key/value 过长（key<=100, value<=2000）")
        return v


class AgentConfig(BaseModel):
    """Agent 配置（持久化于 Store）。"""

    id: str = Field(default_factory=uuid_hex)
    tenant_id: str
    name: str
    system_prompt: str = ""
    # 工具名列表，引用 core.tools 中预置的工具
    tools: list[str] = Field(default_factory=list)
    # Skill ID 列表，用于动态挂载能力
    skill_ids: list[str] = Field(default_factory=list)
    # 引用的 MCP server 资源 ID（动态加载其工具，复用 MCP 生态；token 集中管理，多 agent 共享）
    mcp_server_ids: list[str] = Field(default_factory=list)
    # 引用的 webhook 工具资源 ID（把业务 HTTP 接口挂成 agent 可调用工具）
    webhook_tool_ids: list[str] = Field(default_factory=list)
    # 模型标识：mock | openai | anthropic | openai_compatible（或兼容网关下的具体模型名）
    model: str = "mock"
    # 推理参数（透传给 LLM：temperature / max_tokens / top_p 等）；空则用 provider 默认
    model_params: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class RunStep(BaseModel):
    """运行步骤：记录 LLM 决策与工具调用结果，用于可观测。"""

    role: str  # ai | tool
    content: str = ""
    # role=ai 时记录 LLM 发起的工具调用
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    # role=tool 时记录对应的工具调用 id 与工具名
    tool_call_id: str | None = None
    name: str | None = None
    # 多 agent 编排时标注步骤所属 agent（独立字段，不污染 content）
    agent_name: str | None = None


class Run(BaseModel):
    """运行记录：一次 agent 执行的全过程。"""

    id: str = Field(default_factory=uuid_hex)
    tenant_id: str
    agent_id: str
    input: str
    output: str = ""
    status: RunStatus = RunStatus.QUEUED
    steps: list[RunStep] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # 会话标识：同 thread_id 的 run 共享 checkpointer 历史（多轮会话）；默认回退 run.id（单轮兼容）
    thread_id: str = ""
    # token 用量（累加自 LLM usage_metadata；mock 无则 None）：成本归因/计费基础
    token_usage: dict[str, int] | None = None
    # 运行类型：single | pipeline | fanout | team（消除 agent_id 滥用魔术字符串）
    kind: str = "single"

    def model_post_init(self, __context: Any) -> None:
        if not self.thread_id:
            self.thread_id = self.id
