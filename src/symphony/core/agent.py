"""Agent 构建器：用 LangGraph 组装 ReAct agent。

封装 ``create_react_agent`` + ``MemorySaver``，提供执行入口。
执行后从消息历史中提取步骤，供可观测。
"""

from typing import Any

from langgraph.checkpoint.memory import MemorySaver

# LangGraph V1.0 将 create_react_agent 标记为 deprecated，推荐迁移到
# `from langchain.agents import create_agent`（需额外安装 langchain 全包）。
# P0 暂保留以避免引入 langchain（YAGNI），P2 协作编排阶段统一迁移。
from langgraph.prebuilt import create_react_agent

from symphony.core.llm import LLMProvider
from symphony.core.tools import default_tool_names, get_tools
from symphony.models.agent import AgentConfig, RunStep


def build_agent(config: AgentConfig):
    """根据 AgentConfig 构建 LangGraph ReAct agent（compiled graph）。

    - LLM 来自 LLMProvider（mock / openai）。
    - 工具按 config.tools 解析，未指定则用默认集合（保证 mock 闭环可跑通）。
    - checkpointer 用内存实现（重启丢失，P1 换 PostgresSaver 以支持恢复）。
    """
    model = LLMProvider.get(config.model)
    tool_names = config.tools or default_tool_names()
    tools = get_tools(tool_names)
    checkpointer = MemorySaver()
    return create_react_agent(
        model,
        tools,
        checkpointer=checkpointer,
        prompt=config.system_prompt,
    )


async def run_agent(agent, user_input: str, thread_id: str) -> tuple[str, list[RunStep]]:
    """执行 agent，返回 (最终输出, 步骤列表)。

    thread_id 用于 LangGraph checkpointer 隔离不同 run 的状态。
    """
    result = await agent.ainvoke(
        {"messages": [{"role": "user", "content": user_input}]},
        config={"configurable": {"thread_id": thread_id}},
    )
    messages = result.get("messages", [])
    steps = _extract_steps(messages)
    output = _final_output(messages)
    return output, steps


def _tool_call_to_dict(tc: Any) -> dict[str, Any]:
    """兼容 ToolCall 对象与 dict 两种形态。"""
    if isinstance(tc, dict):
        return {"name": tc.get("name"), "args": tc.get("args"), "id": tc.get("id")}
    return {
        "name": getattr(tc, "name", None),
        "args": getattr(tc, "args", None),
        "id": getattr(tc, "id", None),
    }


def _extract_steps(messages: list) -> list[RunStep]:
    """从消息历史提取步骤：ai 决策（含 tool_calls）+ tool 结果。"""
    steps: list[RunStep] = []
    for msg in messages:
        kind = msg.__class__.__name__
        if kind == "AIMessage":
            tool_calls = [
                _tool_call_to_dict(tc)
                for tc in (getattr(msg, "tool_calls", None) or [])
            ]
            steps.append(
                RunStep(
                    role="ai",
                    content=_as_str(getattr(msg, "content", "")),
                    tool_calls=tool_calls,
                )
            )
        elif kind == "ToolMessage":
            steps.append(
                RunStep(
                    role="tool",
                    content=_as_str(getattr(msg, "content", "")),
                    tool_call_id=getattr(msg, "tool_call_id", None),
                    name=getattr(msg, "name", None),
                )
            )
    return steps


def _final_output(messages: list) -> str:
    """提取最后一条无 tool_calls 的 AI 消息文本作为最终输出。"""
    for msg in reversed(messages):
        if msg.__class__.__name__ != "AIMessage":
            continue
        if getattr(msg, "tool_calls", None):
            continue
        content = _as_str(getattr(msg, "content", ""))
        if content:
            return content
    # 回退：最后一条 AI 消息
    for msg in reversed(messages):
        if msg.__class__.__name__ == "AIMessage":
            return _as_str(getattr(msg, "content", ""))
    return ""


def _as_str(content: Any) -> str:
    """消息 content 可能是 str 或 list（多模态），统一转 str。"""
    if isinstance(content, str):
        return content
    return str(content)
