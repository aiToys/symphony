"""Agent 可用的工具集。

用 langchain ``@tool`` 装饰器定义，便于 LangGraph 直接消费。
提供 ``calculator`` 与 ``echo`` 两个示例工具，并维护按名引用的注册表。
"""

import logging
from collections.abc import Callable
from typing import Any

import httpx
from langchain_core.tools import BaseTool, StructuredTool, tool
from pydantic import BaseModel, create_model

from symphony.models.agent import MCPServerSpec, WebhookToolSpec

logger = logging.getLogger(__name__)

# 自定义 webhook 工具的调用约束
_WEBHOOK_TIMEOUT = 30.0
_WEBHOOK_MAX_CHARS = 2000
# MCP server 单次返回工具数上限：防恶意/被劫持 server 注入海量工具撑爆 agent 上下文
_MCP_MAX_TOOLS = 100

# 禁止租户配置注入的 header：Host/Cookie 等可绕过路由或转发凭据，
# X-Forwarded-* 可伪造来源链路，Authorization 会被目标服务当作合法凭据。
# 这些 header 应由出口网关而非租户 webhook 配置控制。
_SENSITIVE_HEADERS = frozenset(
    {
        "host",
        "cookie",
        "authorization",
        "proxy-authorization",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-real-ip",
    }
)


def _sanitize_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """剔除敏感 header（小写比较，保留原大小写返回）。

    命中即记 warning，让配置错误可被发现，而非静默丢弃。
    """
    if not headers:
        return {}
    safe: dict[str, str] = {}
    for k, v in headers.items():
        if k.lower() in _SENSITIVE_HEADERS:
            logger.warning("webhook 配置的敏感 header '%s' 已拒绝", k)
            continue
        safe[k] = v
    return safe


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
    """按名获取工具；未知名称记 warning（避免配置错误静默丢失工具）。"""
    tools: list[BaseTool] = []
    for n in names:
        t = TOOL_REGISTRY.get(n)
        if t is None:
            logger.warning("unknown tool '%s' requested (not in registry)", n)
            continue
        tools.append(t)
    return tools


def dedup_by_name(tools: list[BaseTool]) -> list[BaseTool]:
    """按工具名去重（保留首个）：避免重名工具导致 LangGraph 绑定报错。"""
    seen: set[str] = set()
    deduped: list[BaseTool] = []
    for t in tools:
        if t.name in seen:
            continue
        seen.add(t.name)
        deduped.append(t)
    return deduped


def default_tool_names() -> list[str]:
    """默认绑定的工具（保证 mock 模式下闭环可跑通）。"""
    return ["calculator", "echo"]


# JSON Schema 类型 -> Python 类型映射（用于动态构造 webhook 工具参数模型）
_JSON_TYPE_MAP = {"string": str, "number": float, "integer": int, "boolean": bool}


def _json_schema_to_model(name: str, schema: dict[str, Any]) -> type[BaseModel]:
    """把简化的 JSON Schema 转为 pydantic 模型（作为 langchain tool 的 args_schema）。

    schema 格式：``{field: {"type": "string|number|integer|boolean", "description": ..., "default": ...}}``。
    """
    fields: dict[str, Any] = {}
    for fname, raw in (schema or {}).items():
        spec = raw or {}
        py_type: type = _JSON_TYPE_MAP.get(spec.get("type", "string"), str)
        fields[fname] = (py_type, spec["default"]) if "default" in spec else (py_type, ...)
    return create_model(name, **fields) if fields else create_model(name)


def build_webhook_tool(spec: WebhookToolSpec) -> BaseTool:
    """把 WebhookToolSpec 包装成 langchain 工具（httpx 异步调用外部 HTTP 接口）。

    - 参数整体作为 JSON body（POST）或 query（GET）发送；
    - HTTP 错误 / 网络异常捕获后返回 error 字符串（不中断 run，让 agent 自决）；
    - 响应体截断至 ``_WEBHOOK_MAX_CHARS``，防超长输出污染上下文 / 引发天价 token。

    安全提示：``url`` 经 ``WebhookToolSpec._validate_url`` -> ``validate_safe_url``
    校验，拒绝内网/保留地址与本地链路（字面 IP 校验，含十进制等变体）；
    DNS rebinding（域名解析后指向内网）仍需生产出口网关兜底。
    """
    args_schema = _json_schema_to_model(spec.name, spec.params)
    safe_headers = _sanitize_headers(spec.headers)

    async def _arun(**kwargs: Any) -> str:
        try:
            async with httpx.AsyncClient(timeout=_WEBHOOK_TIMEOUT) as client:
                if spec.method.upper() == "GET":
                    resp = await client.get(spec.url, params=kwargs, headers=safe_headers)
                else:
                    resp = await client.post(spec.url, json=kwargs, headers=safe_headers)
                resp.raise_for_status()
                return resp.text[:_WEBHOOK_MAX_CHARS]
        except Exception as exc:
            return f"webhook error: {type(exc).__name__}: {exc}"

    return StructuredTool.from_function(
        coroutine=_arun,
        name=spec.name,
        description=spec.description or f"HTTP webhook -> {spec.url}",
        args_schema=args_schema,
    )


async def load_mcp_tools(mcp_servers: list[MCPServerSpec]) -> list[BaseTool]:
    """从外部 MCP server 动态加载工具（stateless，每次调用独立 session）。

    - 依赖可选：未安装 ``langchain-mcp-adapters`` 时记 warning 返回空列表（不阻塞 agent 构建）；
    - 加载失败（server 不可达 / 配置错误）降级为空列表，避免单 server 故障拖垮整个 agent。
    """
    if not mcp_servers:
        return []
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
    except ImportError:
        logger.warning(
            "langchain-mcp-adapters 未安装，mcp_servers 配置被忽略"
            "（pip install langchain-mcp-adapters 启用 MCP）"
        )
        return []
    servers: dict[str, dict[str, Any]] = {}
    for s in mcp_servers:
        conn: dict[str, Any] = {"transport": s.transport, "url": s.url, "headers": s.headers or {}}
        if s.timeout is not None:
            conn["timeout"] = s.timeout
        servers[s.name] = conn
    try:
        client = MultiServerMCPClient(servers)  # type: ignore[arg-type]  # TypedDict 构造
        tools = await client.get_tools()
    except Exception as exc:  # pragma: no cover - 依赖外部 server，覆盖其故障路径
        logger.warning("MCP 工具加载失败（已降级为空）: %s", exc)
        return []
    # 数量上限：防恶意/被劫持 MCP server 注入海量工具撑爆 agent 上下文/绑定
    if len(tools) > _MCP_MAX_TOOLS:
        logger.warning("MCP 返回 %d 个工具，超过上限 %d，已截断", len(tools), _MCP_MAX_TOOLS)
        tools = tools[:_MCP_MAX_TOOLS]
    return tools
