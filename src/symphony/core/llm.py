"""LLM Provider 抽象与实现。

提供 4 种模式，均返回 LangGraph 可直接消费的 ChatModel
（langchain ``BaseChatModel`` 子类）：

- ``mock``：``MockChatModel``，零配置，用预设脚本演示完整 tool calling 循环（不真正智能）。
- ``openai``：``_openai_model()`` 工厂，包装 ``langchain-openai`` 的 ``ChatOpenAI``（需 OPENAI_API_KEY）。
- ``anthropic``：``_anthropic_model()`` 工厂，包装 ``langchain-anthropic``（需 ANTHROPIC_API_KEY）。
- ``openai_compatible``：``_openai_compatible_model()`` 工厂，支持自定义 base_url 网关（如 OneAPI、内部路由）。

每个 Agent 可在配置里指定 model，未指定则回退到全局 ``settings.llm_mode``。
"""

from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import PrivateAttr, SecretStr

from symphony.config import settings

# 已知 LLM 模式（非具体模型名）
KNOWN_MODES = {"mock", "openai", "anthropic", "openai_compatible"}


def _with_timeout(params: dict[str, Any], key: str) -> dict[str, Any]:
    """注入默认 LLM 请求超时；agent.model_params 已显式设置同名字段则保留其值。

    OpenAI 系用 ``timeout``，Anthropic 用 ``default_request_timeout``——按 provider
    传入对应 key。默认值来自 ``settings.llm_request_timeout``，防真实 LLM 无响应时
    无限挂起、耗尽执行器并发槽位。
    """
    if key in params:
        return params
    return {**params, key: settings.llm_request_timeout}


class MockChatModel(BaseChatModel):
    """Mock ChatModel：用预设脚本演示 ReAct 循环。

    第 1 次调用：发起一次工具调用（演示 act）。
    第 2 次调用：返回最终答案（演示 observe -> 收尾）。

    工具名与参数按如下优先级解析：
    1. 外部显式设置的 ``mock_tool_name`` / ``mock_tool_args``；
    2. 否则从 ``bind_tools`` 绑定的工具中选第一个（优先非 workflow），
       并按其入参 schema 自动生成匹配参数（类型默认值或 schema default）。

    这样无论 agent 绑定 calculator / echo / worker tool / workflow tool，
    mock 都能命中合法参数，不依赖硬编码。真实理解输入需切换到真实 LLM provider。
    """

    # None 表示从绑定工具自动推导
    mock_tool_name: str | None = None
    mock_tool_args: dict[str, Any] | None = None

    _bound_tools: list = PrivateAttr(default_factory=list)
    _call_index: int = PrivateAttr(default=0)

    @property
    def _llm_type(self) -> str:
        return "mock"

    def bind_tools(self, tools, **kwargs):
        """绑定工具并返回副本，避免多个 agent 共享调用计数与工具状态。"""
        clone = MockChatModel(
            mock_tool_name=self.mock_tool_name, mock_tool_args=self.mock_tool_args
        )
        clone._bound_tools = list(tools)
        return clone

    def _resolve_tool_call(self) -> tuple[str, dict[str, Any]]:
        """解析本次要发起的工具调用（名称 + 匹配 schema 的参数）。"""
        name = self.mock_tool_name
        if name is None and self._bound_tools:
            non_workflow = [t for t in self._bound_tools if not t.name.endswith("__workflow")]
            pool = non_workflow or self._bound_tools
            name = pool[0].name
        name = name or "calculator"

        if self.mock_tool_args is not None:
            return name, dict(self.mock_tool_args)
        return name, self._default_args(name)

    def _default_args(self, name: str) -> dict[str, Any]:
        """根据工具入参 schema 生成默认参数：优先 schema default，否则按类型取默认值。"""
        tool = next((t for t in self._bound_tools if t.name == name), None)
        if tool is None:
            return {}
        schema = getattr(tool, "args", None) or {}
        args: dict[str, Any] = {}
        for key, spec in schema.items():
            spec = spec or {}
            if "default" in spec:
                args[key] = spec["default"]
                continue
            dtype = spec.get("type")
            if dtype in ("number", "integer"):
                args[key] = 1
            elif dtype == "boolean":
                args[key] = True
            elif dtype == "array":
                args[key] = []
            elif dtype == "object":
                args[key] = {}
            else:
                args[key] = "demo"
        return args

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
            name, args = self._resolve_tool_call()
            message = AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": name,
                        "args": args,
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
    def get(model: str | None = None, params: dict[str, Any] | None = None) -> BaseChatModel:
        # agent.model 既可以是模式名，也可以是 openai_compatible 下的具体模型名
        if model in KNOWN_MODES:
            mode = model
        elif model and settings.llm_mode == "openai_compatible":
            mode = "openai_compatible"
        else:
            mode = settings.llm_mode
        params = params or {}
        if mode == "mock":
            return MockChatModel()  # mock 忽略推理参数
        if mode == "openai":
            return _openai_model(params)
        if mode == "anthropic":
            return _anthropic_model(params)
        if mode == "openai_compatible":
            return _openai_compatible_model(model, params)
        raise ValueError(f"unknown llm mode: {mode}")


def _openai_model(params: dict[str, Any]) -> BaseChatModel:
    """构造 OpenAI ChatModel（惰性 import，避免 mock 模式下加载 openai 依赖）。"""
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY 未配置；请在 .env 设置后使用 LLM_MODE=openai")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=settings.openai_model,
        api_key=SecretStr(settings.openai_api_key),
        **_with_timeout(params, "timeout"),
    )


def _anthropic_model(params: dict[str, Any]) -> BaseChatModel:
    """构造 Anthropic ChatModel（惰性 import，避免未使用时加载 anthropic 依赖）。"""
    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY 未配置；请在 .env 设置后使用 LLM_MODE=anthropic")
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=settings.anthropic_model,  # type: ignore[call-arg]  # stub 缺 model alias
        api_key=SecretStr(settings.anthropic_api_key),
        **_with_timeout(params, "default_request_timeout"),
    )


def _openai_compatible_model(model: str | None, params: dict[str, Any]) -> BaseChatModel:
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
    selected_model = (
        model if model and model not in KNOWN_MODES else settings.openai_compatible_model
    )
    if not selected_model:
        raise RuntimeError(
            "model 未指定；请在 agent 配置中设置 model，或在 .env 设置 OPENAI_COMPATIBLE_MODEL"
        )
    return ChatOpenAI(
        model=selected_model,
        api_key=SecretStr(settings.openai_compatible_api_key),
        base_url=settings.openai_compatible_base_url,
        **_with_timeout(params, "timeout"),
    )
