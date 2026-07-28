"""API 请求 / 响应模型。

与领域模型解耦：请求模型校验输入，响应模型控制对外暴露的字段，
便于后续演进时不影响领域层。
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, field_validator

from symphony.models.agent import AgentConfig, MCPServerSpec, Run, RunStatus, WebhookToolSpec
from symphony.models.membership import Membership, Role
from symphony.models.skill import SkillConfig, SkillWorkflow
from symphony.models.tenant import Tenant, TenantStatus
from symphony.models.user import User, UserStatus
from symphony.utils import ID_RE, RunMode, uuid_hex

# 公共约束：避免超长输入引发 DoS / 巨额 LLM 费用
NAME_MAX = 120
TEXT_MAX = 10_000
INPUT_MAX = 32_000


def _validate_email(v: str) -> str:
    """宽松邮箱格式校验（defense-in-depth，与 User.email=str 决策一致）。

    故意比 pydantic ``EmailStr``（email-validator 2.x）更宽松：email-validator 会拒绝
    ``.local`` 等保留 TLD，而本项目的 demo / env-bootstrap 用户使用 ``demo@symphony.local``
    这类保留 TLD（``User.email`` 为 ``str`` 正因此）。此处只保证基本形状（有 @、域名有点），
    拒掉明显非法输入（如 ``not-an-email``、``foo``、空串），不阻断保留 TLD。
    """
    s = v.strip()
    if s != v or " " in s:
        raise ValueError("email must not contain surrounding whitespace")
    if "@" not in s or s.count("@") != 1:
        raise ValueError("email must contain exactly one '@'")
    local, _, domain = s.partition("@")
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("email domain must contain a dot and non-empty local part")
    # 大小写归一化：``Demo@x.com`` 与 ``demo@x.com`` 视为同一用户，保证唯一性约束
    # 与登录查询一致（存储与 get_user_by_email 均拿到小写形式，杜绝大小写绕过）
    return s.lower()


# 复用类型：所有「人」邮箱入口都用它（与 User.email 的 str 语义对齐，但加形状守门）
EmailField = Annotated[str, AfterValidator(_validate_email)]
# Skill params 上限：键数与序列化字节数，防巨型 JSON payload 内存驻留
PARAMS_MAX_KEYS = 64
PARAMS_MAX_BYTES = 16_000


class CreateAgentRequest(BaseModel):
    # 可选稳定 ID：便于种子导入、幂等重建、确定性引用（缺省则服务端生成）
    id: str | None = Field(default=None, pattern=ID_RE)
    name: str = Field(min_length=1, max_length=NAME_MAX)
    system_prompt: str = Field(default="You are a helpful assistant.", max_length=TEXT_MAX)
    tools: list[str] = Field(default_factory=list, max_length=64)
    skill_ids: list[str] = Field(default_factory=list, max_length=64)
    # 引用的 MCP server 资源 ID（动态加载其工具，复用 MCP 生态）
    mcp_server_ids: list[str] = Field(default_factory=list, max_length=16)
    # 引用的 webhook 工具资源 ID（把业务 HTTP 接口挂成 agent 可调用工具）
    webhook_tool_ids: list[str] = Field(default_factory=list, max_length=64)
    # 已知模式名；其他字符串视为 openai_compatible 下的具体模型名（由 LLMProvider 解析）
    model: str = Field(default="mock", min_length=1, max_length=NAME_MAX)
    # 推理参数透传（temperature / max_tokens / top_p 等），空则用 provider 默认
    model_params: dict[str, Any] = Field(default_factory=dict, max_length=PARAMS_MAX_KEYS)

    @field_validator("model_params")
    @classmethod
    def _bound_model_params_size(cls, v: dict[str, Any]) -> dict[str, Any]:
        """限制 model_params 序列化字节数，防巨型 JSON 内存驻留 / DoS（与 skill params 一致）。"""
        import json

        if len(json.dumps(v, ensure_ascii=False)) > PARAMS_MAX_BYTES:
            raise ValueError(f"model_params exceeds {PARAMS_MAX_BYTES} bytes")
        return v


class CreateRunRequest(BaseModel):
    input: str = Field(min_length=1, max_length=INPUT_MAX)
    mode: RunMode = "async"
    # 会话标识：同 thread_id 的多次 run 共享历史（多轮会话）；缺省回退到 run.id（单轮兼容）
    thread_id: str | None = Field(default=None, pattern=ID_RE)


class TeamRunRequest(BaseModel):
    supervisor_id: str = Field(min_length=1, max_length=NAME_MAX)
    worker_ids: list[str] = Field(min_length=1, max_length=32)
    input: str = Field(min_length=1, max_length=INPUT_MAX)
    mode: RunMode = "async"


class PipelineRequest(BaseModel):
    agent_ids: list[str] = Field(min_length=2, max_length=32)
    input: str = Field(min_length=1, max_length=INPUT_MAX)
    mode: RunMode = "async"


class FanoutRequest(BaseModel):
    agent_ids: list[str] = Field(min_length=2, max_length=32)
    input: str = Field(min_length=1, max_length=INPUT_MAX)
    mode: RunMode = "async"


class AgentResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    system_prompt: str
    tools: list[str]
    skill_ids: list[str]
    mcp_server_ids: list[str]
    webhook_tool_ids: list[str]
    model: str
    model_params: dict[str, Any]
    created_at: datetime

    @classmethod
    def from_agent(cls, agent: AgentConfig) -> "AgentResponse":
        return cls.model_validate(agent.model_dump())


class CreateMcpServerRequest(BaseModel):
    """创建/更新 MCP server 资源。

    url/headers 校验复用 MCPServerSpec（防 SSRF + header 长度限制）。
    """

    id: str | None = Field(default=None, pattern=ID_RE)
    name: str = Field(min_length=1, max_length=NAME_MAX)
    transport: Literal["streamable_http", "sse"] = "streamable_http"
    url: str = Field(min_length=1, max_length=TEXT_MAX)
    headers: dict[str, str] = Field(default_factory=dict, max_length=32)
    timeout: float | None = Field(default=None, ge=0)


class McpServerResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    transport: Literal["streamable_http", "sse"]
    url: str
    headers: dict[str, str]
    timeout: float | None
    created_at: datetime

    @classmethod
    def from_server(cls, server: MCPServerSpec) -> "McpServerResponse":
        return cls.model_validate(server.model_dump())


class CreateWebhookToolRequest(BaseModel):
    """创建/更新 webhook 工具资源。

    params 为简化 JSON Schema，LLM 据此结构化生成调用参数；
    method 限定 GET | POST。
    """

    id: str | None = Field(default=None, pattern=ID_RE)
    name: str = Field(min_length=1, max_length=NAME_MAX)
    description: str = Field(default="", max_length=TEXT_MAX)
    url: str = Field(min_length=1, max_length=TEXT_MAX)
    method: str = Field(default="POST")
    params: dict[str, Any] = Field(default_factory=dict, max_length=PARAMS_MAX_KEYS)
    headers: dict[str, str] = Field(default_factory=dict, max_length=32)

    @field_validator("method")
    @classmethod
    def _check_method(cls, v: str) -> str:
        if v.upper() not in ("GET", "POST"):
            raise ValueError("method must be GET or POST")
        return v.upper()


class WebhookToolResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    description: str
    url: str
    method: str
    params: dict[str, Any]
    headers: dict[str, str]
    created_at: datetime

    @classmethod
    def from_tool(cls, tool: WebhookToolSpec) -> "WebhookToolResponse":
        return cls.model_validate(tool.model_dump())


class BuiltinTool(BaseModel):
    """内置工具描述（GET /tools 只读列表项）。"""

    name: str
    description: str


def build_resource(req: Any, spec_cls: type, tenant: str, existing: Any) -> Any:
    """通用资源构造：用请求字段构造 Spec；existing 非空时保留其 id/created_at（更新路径）。

    走构造而非 model_copy，确保 url/headers 的 SSRF 与长度校验在更新时也触发。
    供 mcp_servers / webhook_tools 路由的 create 与 update 复用，消除重复 _build。
    """
    data = req.model_dump(exclude={"id"})
    base: dict = {"id": existing.id if existing else req.id or uuid_hex(), "tenant_id": tenant}
    if existing:
        base["created_at"] = existing.created_at
    return spec_cls(**base, **data)


class CreateSkillRequest(BaseModel):
    id: str | None = Field(default=None, pattern=ID_RE)
    name: str = Field(min_length=1, max_length=NAME_MAX)
    description: str = Field(default="", max_length=TEXT_MAX)
    namespace: str = Field(default="", max_length=NAME_MAX)
    priority: int = Field(default=0, ge=0, le=1000)
    tools: list[str] = Field(default_factory=list, max_length=64)
    prompt_fragment: str = Field(default="", max_length=TEXT_MAX)
    params: dict[str, Any] = Field(default_factory=dict, max_length=PARAMS_MAX_KEYS)
    workflow: SkillWorkflow | None = None

    @field_validator("params")
    @classmethod
    def _bound_params_size(cls, v: dict[str, Any]) -> dict[str, Any]:
        """限制 params 序列化字节数，防巨型 JSON 内存驻留 / DoS。"""
        import json

        if len(json.dumps(v, ensure_ascii=False)) > PARAMS_MAX_BYTES:
            raise ValueError(f"params exceeds {PARAMS_MAX_BYTES} bytes")
        return v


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
    thread_id: str
    token_usage: dict[str, int] | None = None
    kind: str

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
            thread_id=run.thread_id,
            token_usage=run.token_usage,
            kind=run.kind,
        )


# ---------- 租户管理面 ----------
class CreateTenantRequest(BaseModel):
    """创建租户：id 可选；owner_email 可选（建租户时一并指派首个 owner）。"""

    id: str | None = None
    name: str = Field(max_length=NAME_MAX)
    owner_email: EmailField | None = Field(default=None, max_length=NAME_MAX)


class UpdateTenantRequest(BaseModel):
    """更新租户：全量更新 name 与 status（沿用现有 PUT 风格）。"""

    name: str = Field(max_length=NAME_MAX)
    status: TenantStatus


class TenantResponse(BaseModel):
    """租户响应：暴露最小治理字段。"""

    id: str
    name: str
    status: TenantStatus
    created_at: datetime

    @classmethod
    def from_tenant(cls, t: Tenant) -> "TenantResponse":
        return cls(id=t.id, name=t.name, status=t.status, created_at=t.created_at)


# ---------- 用户体系（L2）----------
class LoginRequest(BaseModel):
    email: EmailField = Field(max_length=NAME_MAX)
    password: str = Field(min_length=1, max_length=NAME_MAX)


class ChangePasswordRequest(BaseModel):
    """POST /auth/password：自助改密（旧密码 + 新密码）。

    成功后服务端清场该用户全部旧 session 并续发新 token（见路由）。
    """

    old_password: str = Field(min_length=1, max_length=NAME_MAX)
    new_password: str = Field(min_length=8, max_length=NAME_MAX)


class CreateUserRequest(BaseModel):
    email: EmailField = Field(max_length=NAME_MAX)
    password: str = Field(min_length=8, max_length=NAME_MAX)
    is_platform_admin: bool = False


class UpdateUserRequest(BaseModel):
    """PATCH /users/{id}：改密 / 改状态。两字段皆可选，至少给一个。

    改密或置 disabled 会触发该用户存量 session 全部清场（见路由 delete_user_sessions）。
    """

    password: str | None = Field(default=None, min_length=8, max_length=NAME_MAX)
    status: UserStatus | None = None


class UserResponse(BaseModel):
    """用户响应：永不暴露 password_hash。"""

    id: str
    email: str
    is_platform_admin: bool
    status: str
    created_at: datetime

    @classmethod
    def from_user(cls, u: User) -> "UserResponse":
        return cls(
            id=u.id,
            email=u.email,
            is_platform_admin=u.is_platform_admin,
            status=u.status.value,
            created_at=u.created_at,
        )


class MembershipResponse(BaseModel):
    tenant_id: str
    user_id: str
    role: Role
    user_email: str | None = None
    created_at: datetime

    @classmethod
    def from_membership(cls, m: Membership, email: str | None = None) -> "MembershipResponse":
        return cls(
            tenant_id=m.tenant_id,
            user_id=m.user_id,
            role=m.role,
            user_email=email,
            created_at=m.created_at,
        )


class CreateMembershipRequest(BaseModel):
    user_email: EmailField = Field(max_length=NAME_MAX)
    role: Role = Role.MEMBER


class UpdateMembershipRequest(BaseModel):
    role: Role
