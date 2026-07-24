"""创建挂载 MCP server 的 agent（需 MCP server 在跑）。

工具/MCP 独立化后：先 POST /mcp-servers 创建资源，再用 mcp_server_ids
引用挂到 agent。多 agent 可复用同一 server，token 集中管理。

agent 构建时会自动加载 MCP server 的全部工具，LLM 可直接调用。

运行：uv run python examples/mcp_agent.py
"""

import httpx

BASE = "http://localhost:8000"
TENANT = "demo"
# MCP server URL（须公网可达；localhost/私网会被 SSRF 校验拒绝）
MCP_URL = "https://mcp.example.com/mcp"


def main() -> None:
    with httpx.Client(base_url=BASE, headers={"X-Tenant-ID": TENANT}, timeout=30) as c:
        # 1. 创建 MCP server 资源（独立公共资源，多 agent 可复用）
        server = c.post(
            "/mcp-servers",
            json={"name": "tools", "transport": "streamable_http", "url": MCP_URL},
        ).json()
        print(f"已创建 MCP server: {server['id']}")

        # 2. 创建 agent，用 mcp_server_ids 引用该 server
        aid = c.post(
            "/agents",
            json={"name": "mcp-agent", "model": "mock", "mcp_server_ids": [server["id"]]},
        ).json()["id"]
        print(f"已创建挂载 MCP server 的 agent: {aid}")
        print("agent 构建时会自动加载该 server 的全部工具，LLM 可直接调用")


if __name__ == "__main__":
    main()
