"""多 agent 协作：supervisor 编排模式。

supervisor agent 通过 tool calling 将子任务委派给 worker agents，
汇总结果。worker 被包装为 LangGraph tool 供 supervisor 调用。
复用单 agent 抽象（build_agent / run_agent），最小新增。
"""

from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.prebuilt import create_react_agent

from symphony.core.agent import _extract_steps, _final_output, build_agent, run_agent
from symphony.core.llm import LLMProvider, MockChatModel
from symphony.models.agent import AgentConfig, RunStep


async def build_team(
    supervisor: AgentConfig, workers: list[AgentConfig], store=None
):
    """构建 supervisor agent，其工具为各 worker（agent-as-tool）。"""
    if not workers:
        raise ValueError("team requires at least one worker")

    first = workers[0]
    model = LLMProvider.get(supervisor.model)
    # mock 模式下让 supervisor 调用第一个 worker，保证闭环可演示
    if isinstance(model, MockChatModel):
        model.mock_tool_name = _tool_name(first)
        model.mock_tool_args = {"task": "处理这个子任务"}
    worker_tools = [await _make_worker_tool(w, store) for w in workers]
    checkpointer = MemorySaver()
    return create_react_agent(
        model,
        worker_tools,
        checkpointer=checkpointer,
        prompt=supervisor.system_prompt,
    )


def _tool_name(worker: AgentConfig) -> str:
    """生成合法的 worker tool 名。"""
    return worker.name.replace(" ", "_").replace("-", "_").lower()


async def _make_worker_tool(worker: AgentConfig, store=None):
    """将 worker agent 包装为可被 supervisor 调用的 async tool。"""
    name = _tool_name(worker)
    # 预构建 worker agent（mock 构建轻量；真实模型也只构建一次）
    worker_agent = await build_agent(worker, store)

    async def _delegate(task: str) -> str:
        """委派子任务给 worker。"""
        output, _ = await run_agent(worker_agent, task, thread_id=worker.id)
        return output

    _delegate.__name__ = name
    _delegate.__doc__ = (
        f"Delegate a subtask to worker '{worker.name}'. "
        f"Specialty: {worker.system_prompt[:120]}"
    )
    return tool(_delegate)


async def run_team(team_agent, user_input: str, thread_id: str) -> tuple[str, list[RunStep]]:
    """执行 team（supervisor），返回 (最终输出, supervisor 级步骤)。"""
    result = await team_agent.ainvoke(
        {"messages": [{"role": "user", "content": user_input}]},
        config={"configurable": {"thread_id": thread_id}},
    )
    messages = result.get("messages", [])
    return _final_output(messages), _extract_steps(messages)
