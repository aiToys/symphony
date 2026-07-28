"""自定义 webhook 工具测试。

通过 monkeypatch httpx.AsyncClient 模拟外部 HTTP 调用，验证：
- POST/GET 正确传参（body / query）
- HTTP/网络异常时返回 error 字符串（不抛异常中断 run）
- 超长响应截断
"""

import httpx

from symphony.core.tools import build_webhook_tool
from symphony.models.agent import WebhookToolSpec


class _FakeResponse:
    def __init__(self, text: str = "ok", status: int = 200) -> None:
        self.text = text
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("server error", request=None, response=self)


class _FakeClient:
    """模拟 httpx.AsyncClient：记录请求并返回预设响应或抛异常。"""

    def __init__(self, response: _FakeResponse | None = None, exc: Exception | None = None) -> None:
        self.response = response or _FakeResponse()
        self.exc = exc
        self.calls: list[tuple] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        self.calls.append(("POST", url, json, headers))
        if self.exc:
            raise self.exc
        return self.response

    async def get(self, url, params=None, headers=None):
        self.calls.append(("GET", url, params, headers))
        if self.exc:
            raise self.exc
        return self.response


def _patch_httpx(monkeypatch, fake: _FakeClient) -> None:
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: fake)


async def test_webhook_post_sends_body_and_returns_text(monkeypatch):
    fake = _FakeClient(_FakeResponse(text='{"result": 42}'))
    _patch_httpx(monkeypatch, fake)

    spec = WebhookToolSpec(
        tenant_id="t",
        name="lookup_order",
        description="查订单",
        url="http://example.com/api",
        params={"order_id": {"type": "string"}},
    )
    tool = build_webhook_tool(spec)

    result = await tool.ainvoke({"order_id": "A123"})
    assert result == '{"result": 42}'
    method, url, body, _headers = fake.calls[0]
    assert method == "POST"
    assert url == "http://example.com/api"
    assert body == {"order_id": "A123"}


async def test_webhook_get_sends_query_params(monkeypatch):
    fake = _FakeClient(_FakeResponse(text="ok"))
    _patch_httpx(monkeypatch, fake)

    spec = WebhookToolSpec(
        tenant_id="t",
        name="search",
        url="http://example.com/s",
        method="GET",
        params={"q": {"type": "string"}},
    )
    tool = build_webhook_tool(spec)

    await tool.ainvoke({"q": "hello"})
    method, _url, params, _h = fake.calls[0]
    assert method == "GET"
    assert params == {"q": "hello"}


async def test_webhook_strips_sensitive_headers(monkeypatch):
    """敏感 header（Authorization/Cookie/Host/X-Forwarded-*）不得透传给目标，
    防止租户 webhook 配置转发凭据或伪造来源链路；自定义 header 保留。"""
    fake = _FakeClient(_FakeResponse(text="ok"))
    _patch_httpx(monkeypatch, fake)

    spec = WebhookToolSpec(
        tenant_id="t",
        name="risky",
        url="http://example.com/api",
        params={"q": {"type": "string"}},
        headers={
            "Authorization": "Bearer secret",
            "Cookie": "session=abc",
            "Host": "internal.svc",
            "X-Forwarded-For": "1.2.3.4",
            "X-Custom": "keep-me",
        },
    )
    tool = build_webhook_tool(spec)
    await tool.ainvoke({"q": "x"})

    _m, _u, _b, sent_headers = fake.calls[0]
    sent_lower = {k.lower() for k in (sent_headers or {})}
    assert "authorization" not in sent_lower
    assert "cookie" not in sent_lower
    assert "host" not in sent_lower
    assert "x-forwarded-for" not in sent_lower
    assert "x-custom" in sent_lower  # 非敏感 header 正常保留


async def test_webhook_failure_returns_error_string(monkeypatch):
    """网络异常不抛出，返回 error 字符串供 agent 自决（不中断 run）。"""
    fake = _FakeClient(exc=httpx.ConnectError("conn refused"))
    _patch_httpx(monkeypatch, fake)

    spec = WebhookToolSpec(tenant_id="t", name="flaky", url="http://example.com/down")
    tool = build_webhook_tool(spec)

    result = await tool.ainvoke({})
    assert result.startswith("webhook error")
    assert "ConnectError" in result


async def test_webhook_truncates_long_response(monkeypatch):
    fake = _FakeClient(_FakeResponse(text="x" * 5000))
    _patch_httpx(monkeypatch, fake)

    spec = WebhookToolSpec(tenant_id="t", name="big", url="http://example.com/big")
    tool = build_webhook_tool(spec)

    result = await tool.ainvoke({})
    assert len(result) == 2000  # 截断至 _WEBHOOK_MAX_CHARS


def test_webhook_args_schema_built_from_json_schema():
    """params JSON Schema 正确转为 args_schema（LLM 据此结构化传参）。"""
    spec = WebhookToolSpec(
        tenant_id="t",
        name="calc",
        url="http://x",
        params={"a": {"type": "number"}, "b": {"type": "string", "default": "x"}},
    )
    tool = build_webhook_tool(spec)
    assert tool.name == "calc"
    schema = tool.args
    assert "a" in schema
    assert schema["a"]["type"] == "number"


# ---- load_mcp_tools 测试（mock MultiServerMCPClient，不依赖真实 server）----


async def test_load_mcp_tools_returns_tools(monkeypatch):
    """mcp_servers 非空时从 MCP server 加载工具。"""
    import langchain_mcp_adapters.client as mcp_mod
    from langchain_core.tools import StructuredTool

    from symphony.core.tools import load_mcp_tools
    from symphony.models.agent import MCPServerSpec

    fake_tool = StructuredTool.from_function(lambda: "ok", name="mcp_echo", description="echo")

    class FakeClient:
        def __init__(self, servers):
            self.servers = servers

        async def get_tools(self):
            return [fake_tool]

    monkeypatch.setattr(mcp_mod, "MultiServerMCPClient", FakeClient)
    tools = await load_mcp_tools([MCPServerSpec(tenant_id="t", name="s", url="http://x")])
    assert len(tools) == 1
    assert tools[0].name == "mcp_echo"


async def test_load_mcp_tools_empty_when_no_servers():
    from symphony.core.tools import load_mcp_tools

    assert await load_mcp_tools([]) == []


async def test_load_mcp_tools_truncates_over_limit(monkeypatch):
    """MCP 返回超过上限的工具被截断（防恶意 server 注入海量工具）。"""
    import langchain_mcp_adapters.client as mcp_mod
    from langchain_core.tools import StructuredTool

    from symphony.core.tools import _MCP_MAX_TOOLS, load_mcp_tools
    from symphony.models.agent import MCPServerSpec

    class FakeClient:
        def __init__(self, servers):
            pass

        async def get_tools(self):
            return [
                StructuredTool.from_function(lambda: "ok", name=f"t{i}", description="d")
                for i in range(_MCP_MAX_TOOLS + 50)
            ]

    monkeypatch.setattr(mcp_mod, "MultiServerMCPClient", FakeClient)
    tools = await load_mcp_tools([MCPServerSpec(tenant_id="t", name="s", url="http://x")])
    assert len(tools) == _MCP_MAX_TOOLS


async def test_load_mcp_tools_degrades_on_failure(monkeypatch):
    """MCP server 故障时降级为空列表，不抛异常。"""
    import langchain_mcp_adapters.client as mcp_mod

    from symphony.core.tools import load_mcp_tools
    from symphony.models.agent import MCPServerSpec

    class FakeClient:
        async def get_tools(self):
            raise RuntimeError("server down")

    monkeypatch.setattr(mcp_mod, "MultiServerMCPClient", FakeClient)
    tools = await load_mcp_tools([MCPServerSpec(tenant_id="t", name="s", url="http://x")])
    assert tools == []


async def test_build_agent_skips_dangling_references():
    """agent 引用不存在的 mcp server / webhook 工具 id，build_agent 记 warning 跳过，不崩。"""
    from symphony.core.agent import build_agent
    from symphony.models.agent import AgentConfig
    from symphony.store.base import InMemoryStore

    store = InMemoryStore()
    await store.init()
    agent = AgentConfig(
        tenant_id="t1",
        name="dangling",
        model="mock",
        mcp_server_ids=["nonexistent"],
        webhook_tool_ids=["nonexistent2"],
    )
    # 悬空引用被跳过，仍用默认工具构建成功（降级不阻断）
    built = await build_agent(agent, store)
    assert built is not None
