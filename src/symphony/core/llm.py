"""LLM Provider 抽象与实现。

P0 提供两种 Provider，均返回 LangGraph 可直接消费的 ChatModel
（langchain ``BaseChatModel`` 子类）：

- ``MockLLM``：零配置，用预设脚本演示完整 tool calling 循环（不真正智能）。
- ``OpenAILLM``：包装 ``langchain-openai`` 的 ``ChatOpenAI``（需 OPENAI_API_KEY）。

每个 Agent 可在配置里指定 model，未指定则回退到全局 ``settings.llm_mode``。
"""

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr

from symphony.config import settings

# 已知 LLM 模式（非具体模型名）
KNOWN_MODES = {"mock", "openai", "anthropic", "openai_compatible"}


class MockChatModel(BaseChatModel):
    """Mock ChatModel：用预设脚本演示 ReAct 循环。

    第 1 次调用：发起一次工具调用（演示 act）。
    第 2 次调用：返回最终答案（演示 observe -> 收尾）。
    后续调用：回退为普通文本回复。

    注意：不真正理解输入，仅用于零配置下跑通完整闭环。
    默认调用 ``calculator`` 工具，因此默认 Agent 需绑定该工具。
    """

    # 预设工具调用（第一次响应触发）
    mock_tool_name: str = "calculator"
    mock_tool_args: dict[str, Any] = {"a": 2, "b": 3, "op": "add"}

    _call_index: int = PrivateAttr(default=0)

    @property
    def _llm_type(self) -> str:
        return "mock"

    def bind_tools(self, tools, **kwargs):  # noqa: D401 - 签名需匹配基类
        # mock 不解析工具 schema，直接返回自身（已预设调用脚本）
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager=None,
        **kwargs,
    ) -> ChatResult:
        idx = self._call_index
        self._call_index += 1

        if idx == 0:
            # 第一次：发起工具调用
            message = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": self.mock_tool_name,
                        "args": dict(self.mock_tool_args),
                        "id": "mock_call_1",
                        "type": "tool_call",
                    }
                ],
            )
        else:
            # 第二次及之后：返回最终答案
            message = AIMessage(content="（mock）已根据工具调用结果完成任务。")

        return ChatResult(generations=[ChatGeneration(message=message)])


class LLMProvider:
    """LLM Provider：根据配置返回对应的 ChatModel。"""

    @staticmethod
    def get(model: str | None = None) -> BaseChatModel:
        # agent.model 既可以是模式名，也可以是 openai_compatible 下的具体模型名
        if model in KNOWN_MODES:
            mode = model
        elif model and settings.llm_mode == "openai_compatible":
            mode = "openai_compatible"
        else:
            mode = settings.llm_mode
        if mode == "mock":
            return MockChatModel()
        if mode == "openai":
            return _openai_model()
        if mode == "anthropic":
            return _anthropic_model()
        if mode == "openai_compatible":
            return _openai_compatible_model(model)
        raise ValueError(f"unknown llm mode: {mode}")


def _openai_model() -> BaseChatModel:
    """构造 OpenAI ChatModel（惰性 import，避免 mock 模式下加载 openai 依赖）。"""
    if not settings.openai_api_key:
        raise RuntimeError(
            "OPENAI_API_KEY 未配置；请在 .env 设置后使用 LLM_MODE=openai"
        )
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.openai_api_key,
    )


def _anthropic_model() -> BaseChatModel:
    """构造 Anthropic ChatModel（惰性 import，避免未使用时加载 anthropic 依赖）。"""
    if not settings.anthropic_api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY 未配置；请在 .env 设置后使用 LLM_MODE=anthropic"
        )
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=settings.anthropic_model,
        api_key=settings.anthropic_api_key,
    )


def _openai_compatible_model(model: str | None) -> BaseChatModel:
    """构造 OpenAI 兼容 ChatModel（内部路由网关 / 中转服务）。

    复用 langchain-openai 的 ChatOpenAI，通过 base_url 指向兼容服务。
    model 优先级：agent 配置 > 全局 OPENAI_COMPATIBLE_MODEL > 回退。
    """
    if not settings.openai_compatible_base_url:
        raise RuntimeError(
            "OPENAI_COMPATIBLE_BASE_URL 未配置；请在 .env 设置后使用 LLM_MODE=openai_compatible"
        )
    if not settings.openai_compatible_api_key:
        raise RuntimeError(
            "OPENAI_COMPATIBLE_API_KEY 未配置；请在 .env 设置后使用 LLM_MODE=openai_compatible"
        )
    from langchain_openai import ChatOpenAI

    # 如果 agent.model 是模式名而非具体模型名，回退到全局默认模型
    selected_model = model if model and model not in KNOWN_MODES else settings.openai_compatible_model
    if not selected_model:
        raise RuntimeError(
            "model 未指定；请在 agent 配置中设置 model，或在 .env 设置 OPENAI_COMPATIBLE_MODEL"
        )
    return ChatOpenAI(
        model=selected_model,
        api_key=settings.openai_compatible_api_key,
        base_url=settings.openai_compatible_base_url,
    )
