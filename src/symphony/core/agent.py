"""Agent 构建器：用 LangGraph 组装 ReAct agent。

封装 ``create_react_agent`` + ``MemorySaver``，提供执行入口。
执行后从消息历史中提取步骤，供可观测。
"""

import logging
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.errors import GraphRecursionError

# LangGraph V1.0 将 create_react_agent 标记为 deprecated，推荐迁移到
# `from langchain.agents import create_agent`（需额外安装 langchain 全包）。
# 按 YAGNI 暂保留以避免引入 langchain 全包，待 LangGraph V2.0 临近时迁移。
from langgraph.prebuilt import create_react_agent

from symphony.config import settings
from symphony.core.llm import LLMProvider, MockChatModel
from symphony.core.skill_loader import (
    build_system_prompt,
    load_skills_for_agent,
    merge_skills,
    namespaced_tools_for_agent,
    workflow_tools_for_skills,
)
from symphony.core.tools import (
    build_webhook_tool,
    dedup_by_name,
    default_tool_names,
    get_tools,
    load_mcp_tools,
)
from symphony.models.agent import AgentConfig, MCPServerSpec, RunStep, WebhookToolSpec
from symphony.store.base import Store

logger = logging.getLogger(__name__)


class BoundedMemorySaver(MemorySaver):
    """带 thread 数上限的 MemorySaver：超出上限按 LRU 淘汰最旧 thread，防 OOM。

    进程级内存 checkpointer 无限增长是 DoS 面（攻击者持续提交不同 thread_id）。
    生产应换 PostgresSaver 以跨进程恢复；此处提供演示级的内存上限保护。
    """

    def __init__(self, max_threads: int = 1000) -> None:
        super().__init__()
        self._max_threads = max_threads
        self._lru: list[str] = []

    def put(self, config: Any, checkpoint: Any, metadata: Any, new_versions: Any) -> Any:
        thread_id = (config.get("configurable") or {}).get("thread_id")
        if thread_id is not None:
            if thread_id in self._lru:
                self._lru.remove(thread_id)
            self._lru.append(thread_id)
            while len(self._lru) > self._max_threads:
                stale = self._lru.pop(0)
                self.storage.pop(stale, None)
                # 同步清理 blobs / writes（序列化消息历史与中间写，主要内存占用），
                # 否则淘汰 thread 的数据仍驻留，防 OOM 目标落空
                blobs = getattr(self, "blobs", None)
                if blobs is not None:
                    for k in [k for k in blobs if k[0] == stale]:
                        blobs.pop(k, None)
                writes = getattr(self, "writes", None)
                if writes is not None:
                    for k in [k for k in writes if k[0] == stale]:
                        writes.pop(k, None)
        return super().put(config, checkpoint, metadata, new_versions)


# 进程级 checkpointer 单例（带上限）：同 thread_id 的 run 跨 build_agent 共享历史，支持多轮会话。
# 重启丢失；生产可换 PostgresSaver（langgraph-checkpoint-postgres）以支持恢复。
_checkpointer = BoundedMemorySaver(max_threads=settings.max_checkpoint_threads)
# 公共访问点（供 team 等模块复用，避免触及私有成员；未来可重构为注入式 AgentRuntime）
checkpointer = _checkpointer


async def build_agent(config: AgentConfig, store: Store | None = None):
    """根据 AgentConfig 构建 LangGraph ReAct agent（compiled graph）。

    - LLM 来自 LLMProvider（mock / openai / anthropic / openai_compatible）。
    - 工具按 config.tools 解析，未指定则用默认集合（保证 mock 闭环可跑通）。
    - 如果 agent 挂载了 skill，从 store 加载并合并 tools/prompt。
    - checkpointer 用内存实现（重启丢失，未来可换 PostgresSaver 以支持恢复）。
    """
    model = LLMProvider.get(config.model, config.model_params)

    # 加载并合并 skill
    skills = []
    if store is not None and config.skill_ids:
        skills = await load_skills_for_agent(config, store)
    merged = merge_skills(skills)

    # agent 自身工具 + skill 命名空间工具
    tools = namespaced_tools_for_agent(config, skills)
    # 引用的 webhook 工具资源（按 id 从 store 解析；悬空引用记 warning 跳过，不阻断构建）
    webhook_specs = await _resolve_webhook_tools(config, store)
    tools.extend(build_webhook_tool(spec) for spec in webhook_specs)
    # 引用的 MCP server 工具（动态加载，复用 MCP 生态；加载失败降级为空不阻塞）
    mcp_specs = await _resolve_mcp_servers(config, store)
    tools.extend(await load_mcp_tools(mcp_specs))

    # skill 子工作流工具
    for skill in skills:
        tools.extend(workflow_tools_for_skills(skill, store, config.tenant_id))

    # 按工具名去重（保留首个）：避免 agent.tools 与 skill/namespace 工具重名导致 LangGraph 绑定报错
    tools = dedup_by_name(tools)

    if not tools:
        tools = get_tools(default_tool_names())

    # mock 模式下让其调用实际可用的第一个非 workflow 工具；参数由 mock 按 schema 自动生成
    if isinstance(model, MockChatModel) and tools:
        non_workflow_tools = [t for t in tools if not t.name.endswith("__workflow")]
        if non_workflow_tools:
            model.mock_tool_name = non_workflow_tools[0].name

    system_prompt = build_system_prompt(config, merged)
    # 复用进程级 checkpointer：同 thread_id 的 run 共享历史，支持多轮会话
    return create_react_agent(
        model,
        tools,
        checkpointer=_checkpointer,
        prompt=system_prompt,
    )


async def _resolve_mcp_servers(config: AgentConfig, store: Store | None) -> list[MCPServerSpec]:
    """按 ``config.mcp_server_ids`` 从 store 解析 MCP server 资源。

    store 未注入或 id 找不到时记 warning 跳过（对标 get_tools 未知名称行为，不阻断构建）。
    """
    if not config.mcp_server_ids:
        return []
    if store is None:
        logger.warning("agent %s 引用 mcp_server_ids 但 store 未注入，已跳过", config.id)
        return []
    servers: list[MCPServerSpec] = []
    for sid in config.mcp_server_ids:
        s = await store.get_mcp_server(config.tenant_id, sid)
        if s is None:
            logger.warning("agent %s 引用的 mcp_server %s 不存在，已跳过", config.id, sid)
            continue
        servers.append(s)
    return servers


async def _resolve_webhook_tools(config: AgentConfig, store: Store | None) -> list[WebhookToolSpec]:
    """按 ``config.webhook_tool_ids`` 从 store 解析 webhook 工具资源（悬空引用跳过）。"""
    if not config.webhook_tool_ids:
        return []
    if store is None:
        logger.warning("agent %s 引用 webhook_tool_ids 但 store 未注入，已跳过", config.id)
        return []
    tools: list[WebhookToolSpec] = []
    for tid in config.webhook_tool_ids:
        t = await store.get_webhook_tool(config.tenant_id, tid)
        if t is None:
            logger.warning("agent %s 引用的 webhook_tool %s 不存在，已跳过", config.id, tid)
            continue
        tools.append(t)
    return tools


def _empty_usage() -> dict[str, int]:
    return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


# 递归触顶时的兜底输出（agent 卡在工具循环，无法收敛到最终答案）
_RECURSION_ERROR_OUTPUT = "[error] agent 超出递归上限（可能工具调用循环未收敛，请检查工具/prompt）"


async def run_agent(
    agent, user_input: str, thread_id: str
) -> tuple[str, list[RunStep], dict[str, int]]:
    """执行 agent，返回 (最终输出, 步骤列表, token 用量)。

    thread_id 用于 LangGraph checkpointer 隔离不同 run 的状态。
    token_usage 累加自消息的 usage_metadata（langchain 标准字段；mock 无则全 0）。
    递归触顶（工具循环）时捕获 GraphRecursionError 优雅降级，返回错误信息而非抛 500。
    """
    try:
        result = await agent.ainvoke(
            {"messages": [{"role": "user", "content": user_input}]},
            config={
                "configurable": {"thread_id": thread_id},
                "recursion_limit": settings.agent_recursion_limit,
            },
        )
    except GraphRecursionError:
        logger.warning(
            "agent 达到递归上限 %d（疑似工具循环），thread=%s",
            settings.agent_recursion_limit,
            thread_id,
        )
        return _RECURSION_ERROR_OUTPUT, [], _empty_usage()
    messages = result.get("messages", [])
    steps = extract_steps(messages)
    output = final_output(messages)
    usage = _sum_usage(messages)
    return output, steps, usage


def _sum_usage(messages: list) -> dict[str, int]:
    """累加消息 usage_metadata（input/output/total tokens）。

    langchain BaseMessage 在真实 LLM 下携带 usage_metadata；mock 模型无此字段，
    返回全 0（不影响持久化，仅表示无可用数据）。
    """
    total = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    for msg in messages:
        um = getattr(msg, "usage_metadata", None)
        if um:
            total["input_tokens"] += int(um.get("input_tokens", 0))
            total["output_tokens"] += int(um.get("output_tokens", 0))
            total["total_tokens"] += int(um.get("total_tokens", 0))
    return total


# 公共访问点（供 team 等模块复用，避免触及私有成员）
sum_usage = _sum_usage


async def stream_agent(agent, user_input: str, thread_id: str):
    """流式执行 agent，逐 token yield AI 文本内容（供 SSE 推送）。

    基于 LangGraph ``astream(stream_mode="messages")``：真实 LLM 逐 token 流出；
    mock 模型可能一次 yield（非真流，但接口一致）。产出 AI 文本消息
    （AIMessageChunk 或非 streaming 模型的完整 AIMessage），过滤工具调用中间态。
    递归触顶时优雅降级，yield 错误信息后结束（与 run_agent 一致）。
    """
    try:
        astream = agent.astream(
            {"messages": [{"role": "user", "content": user_input}]},
            config={
                "configurable": {"thread_id": thread_id},
                "recursion_limit": settings.agent_recursion_limit,
            },
            stream_mode="messages",
        )
        async for chunk, _meta in astream:
            # 兼容非 streaming 模型（如 MockChatModel 未实现 _stream）：astream 会把
            # _generate 的完整 AIMessage 作为单 chunk 产出（非 AIMessageChunk）；
            # 真实 LLM 实现 _stream 产出 AIMessageChunk。两者均放行，按 content 过滤。
            if not isinstance(chunk, (AIMessageChunk, AIMessage)):
                continue
            content = _as_str(getattr(chunk, "content", ""))
            if content:
                yield content
    except GraphRecursionError:
        logger.warning(
            "stream agent 达到递归上限 %d（疑似工具循环），thread=%s",
            settings.agent_recursion_limit,
            thread_id,
        )
        yield _RECURSION_ERROR_OUTPUT


def _tool_call_to_dict(tc: Any) -> dict[str, Any]:
    """兼容 ToolCall 对象与 dict 两种形态。"""
    if isinstance(tc, dict):
        return {"name": tc.get("name"), "args": tc.get("args"), "id": tc.get("id")}
    return {
        "name": getattr(tc, "name", None),
        "args": getattr(tc, "args", None),
        "id": getattr(tc, "id", None),
    }


def extract_steps(messages: list) -> list[RunStep]:
    """从消息历史提取步骤：ai 决策（含 tool_calls）+ tool 结果。"""
    steps: list[RunStep] = []
    for msg in messages:
        if isinstance(msg, AIMessage):
            tool_calls = [_tool_call_to_dict(tc) for tc in (getattr(msg, "tool_calls", None) or [])]
            steps.append(
                RunStep(
                    role="ai",
                    content=_as_str(getattr(msg, "content", "")),
                    tool_calls=tool_calls,
                )
            )
        elif isinstance(msg, ToolMessage):
            steps.append(
                RunStep(
                    role="tool",
                    content=_as_str(getattr(msg, "content", "")),
                    tool_call_id=getattr(msg, "tool_call_id", None),
                    name=getattr(msg, "name", None),
                )
            )
    return steps


def final_output(messages: list) -> str:
    """提取最后一条无 tool_calls 的 AI 消息文本作为最终输出。"""
    for msg in reversed(messages):
        if not isinstance(msg, AIMessage):
            continue
        if getattr(msg, "tool_calls", None):
            continue
        content = _as_str(getattr(msg, "content", ""))
        if content:
            return content
    # 回退：最后一条 AI 消息
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            return _as_str(getattr(msg, "content", ""))
    return ""


def _as_str(content: Any) -> str:
    """消息 content 可能是 str 或 list（多模态），统一转 str。"""
    if isinstance(content, str):
        return content
    return str(content)
