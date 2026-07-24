"""多 agent 协作：supervisor 编排模式。

supervisor agent 通过 tool calling 将子任务委派给 worker agents，
汇总结果。worker 被包装为 LangGraph tool 供 supervisor 调用。
复用单 agent 抽象（build_agent / run_agent），最小新增。
"""

from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from symphony.core.agent import (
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
    # 按工具名去重（保留首个）：slugify 对混合名（如 a中/a文）去 ASCII 后可能冲突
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
    """执行 team（supervisor），返回 (最终输出, supervisor 级步骤, token 用量)。"""
    result = await team_agent.ainvoke(
        {"messages": [{"role": "user", "content": user_input}]},
        config={"configurable": {"thread_id": thread_id}},
    )
    messages = result.get("messages", [])
    return final_output(messages), extract_steps(messages), sum_usage(messages)
