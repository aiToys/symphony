"""演示数据播种。

启动时为 ``demo-tenant`` 幂等播种一套覆盖全部场景的 skills / agents，
并补种若干真实执行过的历史 Run，使内置控制台打开即处于可演示状态。

设计要点：
- 所有数据归属于固定租户 ``demo-tenant``，与测试所用租户隔离，不影响测试。
- 使用稳定 ID（如 ``demo-math-agent``）保证幂等：重启或持久化后端下不重复。
- 所有 mock 模型 agent 均包含 ``calculator`` 工具，确保 MockChatModel 预设的
  ``{a, b, op}`` 参数可命中真实工具，零配置下闭环可跑通。
"""

import logging

from symphony.config import settings
from symphony.core.agent import build_agent, run_agent
from symphony.core.auth import hash_password
from symphony.core.orchestration import run_fanout, run_pipeline
from symphony.models.agent import AgentConfig, MCPServerSpec, Run, RunStatus, WebhookToolSpec
from symphony.models.membership import Membership, Role
from symphony.models.skill import SkillConfig, SkillWorkflow
from symphony.models.tenant import Tenant
from symphony.models.user import User

logger = logging.getLogger(__name__)

DEMO_TENANT = "demo-tenant"
REAL_DEMO_TENANT = "real-demo"

# demo 租户标识集合：seed 时 upsert 为正式 Tenant，保证严格准入下演示数据可用
_DEMO_TENANTS = [DEMO_TENANT, REAL_DEMO_TENANT]

# demo 用户：仅 demo/开发用，登录即可演示；生产请用 env 自行建超管
DEMO_USER_EMAIL = "demo@symphony.local"
DEMO_USER_PASSWORD = "demo12345"


async def seed_tenants_from_env(store) -> None:
    """启动 bootstrap：从 settings.parse_tenants() 幂等 upsert 首批租户。

    严格准入下，必须在服务就绪前调用，确保 TENANTS env 声明的租户已存在。
    任意异常被吞掉并记录，确保 bootstrap 失败不阻塞启动。
    """
    try:
        for tid, name in settings.parse_tenants():
            if await store.get_tenant(tid) is None:
                await store.save_tenant(Tenant(id=tid, name=name))
    except Exception as exc:  # pragma: no cover - 启动容错
        logger.warning("租户 bootstrap 失败（不影响服务启动）: %s", exc)


async def seed_admin_from_env(store) -> None:
    """启动 bootstrap：ADMIN_EMAIL/ADMIN_PASSWORD 幂等 upsert 首个平台超管。

    已存在该 email 用户则跳过（不改密）；ADMIN_EMAIL/ADMIN_PASSWORD 任一为空则不操作。
    异常吞掉不阻塞启动（logger.warning）。
    """
    try:
        if not settings.admin_email or not settings.admin_password:
            return
        email = settings.admin_email.strip().lower()  # 与 EmailField 规范化对齐
        if await store.get_user_by_email(email) is not None:
            return
        await store.save_user(
            User(
                email=email,
                password_hash=hash_password(settings.admin_password),
                is_platform_admin=True,
            )
        )
    except Exception as exc:  # pragma: no cover - 启动容错
        logger.warning("管理员 bootstrap 失败（不影响服务启动）: %s", exc)


# ---------- 演示数据定义（稳定 ID） ----------

_DEMO_SKILLS: list[SkillConfig] = [
    SkillConfig(
        id="demo-skill-zh-writer",
        tenant_id=DEMO_TENANT,
        name="中文写作",
        namespace="zh_writer",
        description="中文写作能力包：附加中文写作风格指引，提供 echo 工具。",
        tools=["echo"],
        prompt_fragment="你是一位专业的中文写作助手，输出简洁、地道的中文。",
        params={"lang": "zh"},
        priority=10,
    ),
    SkillConfig(
        id="demo-skill-content-pipeline",
        tenant_id=DEMO_TENANT,
        name="内容流水线",
        namespace="content_pipeline",
        description="子工作流 skill：先摘要再润色，演示 skill 内嵌 pipeline 编排。",
        tools=[],
        prompt_fragment="可调用 content_pipeline__workflow 触发摘要+写作流水线。",
        workflow=SkillWorkflow(
            type="pipeline",
            agent_ids=["demo-summarizer-agent", "demo-writer-agent"],
        ),
        priority=5,
    ),
]

_DEMO_AGENTS: list[AgentConfig] = [
    AgentConfig(
        id="demo-math-agent",
        tenant_id=DEMO_TENANT,
        name="数学计算助手",
        system_prompt="你是一位数学计算助手，使用 calculator 工具完成四则运算。",
        tools=["calculator", "echo"],
        model="mock",
    ),
    AgentConfig(
        id="demo-analyst-agent",
        tenant_id=DEMO_TENANT,
        name="数据分析师",
        system_prompt="你是数据分析师，挂载内置 Data Analysis skill（namespace 隔离）。",
        tools=[],
        skill_ids=["data_analysis"],  # 代码内置 skill
        model="mock",
    ),
    AgentConfig(
        id="demo-writer-agent",
        tenant_id=DEMO_TENANT,
        name="中文写作助手",
        system_prompt="你是写作助手，挂载动态 skill「中文写作」。",
        tools=["calculator", "echo"],
        skill_ids=["demo-skill-zh-writer"],
        # 引用 demo webhook 工具：build 阶段纯本地构造、无网络副作用，mock 模型不会调用，零风险
        webhook_tool_ids=["demo-webhook-httpbin"],
        model="mock",
    ),
    AgentConfig(
        id="demo-translator-agent",
        tenant_id=DEMO_TENANT,
        name="翻译官",
        system_prompt="你是一位翻译助手，用于 fan-out 并行演示。",
        tools=["calculator", "echo"],
        model="mock",
    ),
    AgentConfig(
        id="demo-summarizer-agent",
        tenant_id=DEMO_TENANT,
        name="摘要助手",
        system_prompt="你是一位摘要助手，提取输入要点。用于 pipeline 首段。",
        tools=["calculator", "echo"],
        model="mock",
    ),
    AgentConfig(
        id="demo-supervisor-agent",
        tenant_id=DEMO_TENANT,
        name="编排主管",
        system_prompt="你是 supervisor，将子任务委派给各 worker 并汇总结果。",
        tools=[],
        model="mock",
    ),
    AgentConfig(
        id="demo-content-agent",
        tenant_id=DEMO_TENANT,
        name="内容流水线入口",
        system_prompt="你挂载了带子工作流的 skill，可触发摘要+写作流水线。",
        tools=[],
        skill_ids=["demo-skill-content-pipeline"],
        # 引用 demo MCP server：本 agent 不被 _seed_runs 运行，避免播种阶段触发 MCP 网络连接延迟；
        # 用户手动运行时若 server 不可达，load_mcp_tools 会降级为空工具，不报错。
        mcp_server_ids=["demo-mcp-server"],
        model="mock",
    ),
]

# 演示 MCP server / webhook 工具资源（独立公共资源，多 agent 经 id 引用）。
# URL 均为公网占位地址，仅为让内置控制台「工具」页开箱即见完整示例；
# validate_safe_url 仅放行公网地址，故此处用 example.com / httpbin.org。
_DEMO_MCP_SERVERS: list[MCPServerSpec] = [
    MCPServerSpec(
        id="demo-mcp-server",
        tenant_id=DEMO_TENANT,
        name="示例 MCP Server",
        transport="streamable_http",
        url="https://mcp.example.com/mcp",
    ),
]

_DEMO_WEBHOOK_TOOLS: list[WebhookToolSpec] = [
    WebhookToolSpec(
        id="demo-webhook-httpbin",
        tenant_id=DEMO_TENANT,
        name="查询订单",
        description="示例 webhook 工具：按订单号查询订单状态（演示用，回显到公网 echo 服务）。",
        url="https://httpbin.org/post",
        method="POST",
        params={
            "order_id": {"type": "string", "description": "订单号，如 ORD-2026-0001"},
        },
    ),
]


async def seed_demo_data(store) -> None:
    """幂等播种演示数据：skills、agents，以及若干历史 Run。

    任意异常都被吞掉并记录，确保播种失败不阻塞服务启动。
    """
    try:
        await _seed_tenants(store)
        await _seed_demo_user(store)
        await _seed_skills(store)
        await _seed_agents(store)
        await _seed_mcp_servers(store)
        await _seed_webhook_tools(store)
        await _seed_runs(store)
        # 真实 LLM 模式下额外播种 real-demo 业务 agent（mock 模式跳过，避免误导）
        await _seed_real_demo(store)
    except Exception as exc:  # pragma: no cover - 启动容错
        logger.warning("演示数据播种失败（不影响服务启动）: %s", exc)


def _real_demo_model() -> str:
    """根据当前 LLM 模式解析 real-demo agent 应使用的具体模型名。"""
    mode = settings.llm_mode
    if mode == "openai":
        return settings.openai_model
    if mode == "anthropic":
        return settings.anthropic_model
    if mode == "openai_compatible":
        return settings.openai_compatible_model
    # mock 模式下 _seed_real_demo 已提前 return，不会调用本函数；到此说明逻辑被破坏
    raise AssertionError(f"unreachable: llm_mode={mode} for real-demo seeding")


def _real_demo_agents() -> list[AgentConfig]:
    """真实业务 agent：行业研究 → 商业分析 → 策略撰稿（pipeline 串行协作）。

    展示多 agent 分工产出结构化决策报告——单 agent 无法达到的深度。
    """
    model = _real_demo_model()
    return [
        AgentConfig(
            id="rd-researcher",
            tenant_id=REAL_DEMO_TENANT,
            name="行业研究员",
            system_prompt=(
                "你是一位资深行业研究员。任务：针对给定主题，快速梳理行业现状、关键玩家、"
                "市场结构与近期趋势。输出要点式洞察，控制在 200 字内，聚焦事实而非推测。"
                "结尾用一行总结：『下一步值得深挖的方向』。"
            ),
            tools=[],
            model=model,
        ),
        AgentConfig(
            id="rd-analyst",
            tenant_id=REAL_DEMO_TENANT,
            name="商业分析师",
            system_prompt=(
                "你是一位商业分析师。你会收到研究员的行业洞察。任务：基于这些信息做商业判断，"
                "识别 3 个市场机会点与对应风险，给出『机会 / 风险 / 所需投入』三栏评估。"
                "保持简洁，避免空话套话。"
            ),
            tools=[],
            model=model,
        ),
        AgentConfig(
            id="rd-writer",
            tenant_id=REAL_DEMO_TENANT,
            name="策略撰稿人",
            system_prompt=(
                "你是一位策略报告撰稿人。你会收到研究员的洞察与分析师的评估。"
                "任务：综合成一份结构化执行摘要，包含『结论 / 三大机会 / 关键风险 / 建议下一步』四节。"
                "语言专业凝练，适合直接呈递决策者。总长 300 字以内。"
            ),
            tools=[],
            model=model,
        ),
    ]


async def _seed_real_demo(store) -> None:
    """真实 LLM 模式下播种 real-demo 业务 agent；mock 模式跳过。

    real-demo 专为真实 LLM 设计（多 agent 协作产出深度报告），
    mock 模式下输出无意义，不播种以免误导验收者。
    """
    if settings.llm_mode == "mock":
        return
    for agent in _real_demo_agents():
        if await store.get_agent(REAL_DEMO_TENANT, agent.id) is None:
            await store.save_agent(agent)


async def _seed_tenants(store) -> None:
    """upsert demo 租户为正式 Tenant，保证严格准入下演示数据可用。"""
    for tid in _DEMO_TENANTS:
        if await store.get_tenant(tid) is None:
            await store.save_tenant(Tenant(id=tid, name=tid))


async def _seed_demo_user(store) -> None:
    """为 demo-tenant 预置 demo 用户（owner），登录即可演示。"""
    u = await store.get_user_by_email(DEMO_USER_EMAIL)
    if u is None:
        u = User(email=DEMO_USER_EMAIL, password_hash=hash_password(DEMO_USER_PASSWORD))
        await store.save_user(u)
    if await store.get_membership(DEMO_TENANT, u.id) is None:
        await store.save_membership(
            Membership(tenant_id=DEMO_TENANT, user_id=u.id, role=Role.OWNER)
        )


async def _seed_skills(store) -> None:
    # demo skill 为系统演示数据（保留 ID），用 upsert 刷新：升级后新增字段 / 引用同步生效。
    for skill in _DEMO_SKILLS:
        await store.save_skill(skill)


async def _seed_agents(store) -> None:
    # demo agent 为系统演示数据（保留 ID），用 upsert 刷新：升级后新增的 mcp_server_ids /
    # webhook_tool_ids 等挂载关系同步生效，避免老库演示残缺（save 为 merge 语义，不产生重复）。
    for agent in _DEMO_AGENTS:
        await store.save_agent(agent)


async def _seed_mcp_servers(store) -> None:
    # upsert：确保演示 MCP server 配置（url/transport/headers）随版本同步。
    for server in _DEMO_MCP_SERVERS:
        await store.save_mcp_server(server)


async def _seed_webhook_tools(store) -> None:
    # upsert：确保演示 webhook 工具配置（params schema/url）随版本同步。
    for tool in _DEMO_WEBHOOK_TOOLS:
        await store.save_webhook_tool(tool)


async def _seed_runs(store) -> None:
    """若 demo-tenant 无任何运行记录，补种 3 条真实执行过的历史 Run。"""
    if await store.list_runs(DEMO_TENANT):
        return

    samples = [
        ("demo-math-agent", "算一下 2+3", "single", _run_single),
        ("pipeline", "帮我处理并润色这段内容", "pipeline", _run_pipeline),
        ("fanout", "同一任务并行处理", "fanout", _run_fanout),
    ]
    for agent_id, user_input, kind, runner in samples:
        try:
            run = Run(tenant_id=DEMO_TENANT, agent_id=agent_id, input=user_input, kind=kind)
            await store.save_run(run)
            output, steps, _ = await runner(store, run)
            await store.update_run(
                DEMO_TENANT,
                run.id,
                status=RunStatus.COMPLETED,
                output=output,
                steps=steps,
                started_at=run.created_at,
                finished_at=run.created_at,
            )
        except Exception as exc:  # pragma: no cover - 单条失败不影响其余
            logger.warning("补种 Run (%s) 失败: %s", agent_id, exc)
            # 标记 FAILED 避免僵尸 queued 记录（list_runs 非空会跳过后续补种）
            try:
                await store.update_run(
                    DEMO_TENANT,
                    run.id,
                    status=RunStatus.FAILED,
                    error=f"seed failed: {type(exc).__name__}",
                    finished_at=run.created_at,
                )
            except Exception:  # noqa: S110 - 标记失败本身失败不阻塞主流程
                pass


async def _run_single(store, run: Run):
    """单 agent 执行（演示 ReAct 工具调用闭环）。"""
    agent_cfg = await store.get_agent(DEMO_TENANT, run.agent_id)
    if agent_cfg is None:
        raise RuntimeError(f"seed agent {run.agent_id} missing")
    agent = await build_agent(agent_cfg, store)
    return await run_agent(agent, run.input, thread_id=run.id)


async def _configs(store, agent_ids: list[str]) -> list:
    configs = [await store.get_agent(DEMO_TENANT, aid) for aid in agent_ids]
    for aid, cfg in zip(agent_ids, configs, strict=True):
        if cfg is None:
            raise RuntimeError(f"seed agent {aid} missing")
    return configs


async def _run_pipeline(store, run: Run):
    """pipeline 串行：摘要 -> 写作。"""
    configs = await _configs(store, ["demo-summarizer-agent", "demo-writer-agent"])
    return await run_pipeline(configs, run.input, run.id, store)


async def _run_fanout(store, run: Run):
    """fan-out 并行：写作 + 翻译。"""
    configs = await _configs(store, ["demo-writer-agent", "demo-translator-agent"])
    return await run_fanout(configs, run.input, run.id, store)
