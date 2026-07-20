"""Agent 可用的工具集。

用 langchain ``@tool`` 装饰器定义，便于 LangGraph 直接消费。
P0 提供 ``calculator`` 与 ``echo`` 两个示例工具，并维护按名引用的注册表。
"""

from collections.abc import Callable

from langchain_core.tools import BaseTool, tool


@tool
def calculator(a: float, b: float, op: str = "add") -> str:
    """四则运算。op 取值：add | sub | mul | div。"""
    ops: dict[str, Callable[[float, float], float]] = {
        "add": lambda x, y: x + y,
        "sub": lambda x, y: x - y,
        "mul": lambda x, y: x * y,
        "div": lambda x, y: x / y if y != 0 else float("nan"),
    }
    fn = ops.get(op)
    if fn is None:
        return f"error: unknown op '{op}'"
    return str(fn(a, b))


@tool
def echo(text: str) -> str:
    """原样回显文本（用于演示与调试）。"""
    return text


# 工具注册表：Agent 配置按名引用，避免序列化整个工具对象
TOOL_REGISTRY: dict[str, BaseTool] = {
    "calculator": calculator,
    "echo": echo,
}


def get_tools(names: list[str]) -> list[BaseTool]:
    """按名获取工具，忽略未知名称。"""
    return [TOOL_REGISTRY[n] for n in names if n in TOOL_REGISTRY]


def default_tool_names() -> list[str]:
    """默认绑定的工具（保证 mock 模式下闭环可跑通）。"""
    return ["calculator", "echo"]
