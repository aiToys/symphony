"""多 agent 协作：supervisor 编排模式。

supervisor agent 通过 tool calling 将子任务委派给 worker agents，
汇总结果。worker 被包装为 LangGraph tool 供 supervisor 调用。
复用单 agent 抽象（build_agent / run_agent），最小新增。
"""

import logging

from langchain_core.tools import tool
from langgraph.errors import GraphRecursionError
from langgraph.prebuilt import create_react_agent

from symphony.config import settings
from symphony.core.agent import (
    _RECURSION_ERROR_OUTPUT,
    build_agent,
    checkpointer,
    extract_steps,
    final_output,
    run_agent,
    sum_usage,
)
from symphony.core.llm import LLMProvider, MockChatModel
from symphony.core.tools import dedup_by_name
from symphony.models.agent import AgentConfig, RunStep
from symphony.utils import slugify

logger = logging.getLogger(__name__)


async def build_team(supervisor: AgentConfig, workers: list[AgentConfig], store=None):
    """构建 supervisor agent，其工具为各 worker（agent-as-tool）。"""
    if not workers:
        raise ValueError("team requires at least one worker")

    first = workers[0]
    model = LLMProvider.get(supervisor.model, supervisor.model_params)
    # mock 模式下让 supervisor 调用第一个 worker，保证闭环可演示
    if isinstance(model, MockChatModel):
        model.mock_tool_name = slugify(first.name)
        model.mock_tool_args = {"task": "处理这个子任务"}
    worker_tools = [await _make_worker_tool(w, store) for w in workers]
    # slugify 对纯非 ASCII 名映射到 ns_<hash>，混合名（如 a中/a文）去 ASCII 后可能冲突；
    # 冲突会被 dedup 静默丢弃，导致 supervisor 实际可用 worker 数 < 配置 —— 命中即告警
    names = [_tool_name(w) for w in workers]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        logger.warning("worker 工具名冲突，重名 worker 将被去重丢弃: %s", sorted(dup))
    worker_tools = dedup_by_name(worker_tools)
    return create_react_agent(
        model,
        worker_tools,
        checkpointer=checkpointer,
        prompt=supervisor.system_prompt,
    )


def _tool_name(worker: AgentConfig) -> str:
    """生成合法的 worker tool 名（复用 slugify 统一命名规范）。"""
    return slugify(worker.name)


async def _make_worker_tool(worker: AgentConfig, store=None):
    """将 worker agent 包装为可被 supervisor 调用的 async tool。"""
    name = _tool_name(worker)
    # 预构建 worker agent（mock 构建轻量；真实模型也只构建一次）
    worker_agent = await build_agent(worker, store)

    async def _delegate(task: str) -> str:
        """委派子任务给 worker。"""
        output, _, _ = await run_agent(worker_agent, task, thread_id=worker.id)
        return output

    _delegate.__name__ = name
    _delegate.__doc__ = (
        f"Delegate a subtask to worker '{worker.name}'. Specialty: {worker.system_prompt[:120]}"
    )
    return tool(_delegate)


async def run_team(
    team_agent, user_input: str, thread_id: str
) -> tuple[str, list[RunStep], dict[str, int]]:
    """执行 team（supervisor），返回 (最终输出, supervisor 级步骤, token 用量)。

    递归触顶（supervisor 反复委派不收敛）时优雅降级，与 run_agent 一致。
    """
    try:
        result = await team_agent.ainvoke(
            {"messages": [{"role": "user", "content": user_input}]},
            config={
                "configurable": {"thread_id": thread_id},
                "recursion_limit": settings.agent_recursion_limit,
            },
        )
    except GraphRecursionError:
        logger.warning(
            "team supervisor 达到递归上限 %d（疑似委派循环），thread=%s",
            settings.agent_recursion_limit,
            thread_id,
        )
        return (
            _RECURSION_ERROR_OUTPUT,
            [],
            {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        )
    messages = result.get("messages", [])
    return final_output(messages), extract_steps(messages), sum_usage(messages)
