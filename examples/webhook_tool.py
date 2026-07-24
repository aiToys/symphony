"""创建 Webhook 工具并挂载到 agent（需服务在跑）。

工具/MCP 独立化后：先 POST /webhook-tools 把业务 HTTP 接口注册成可复用工具，
再用 webhook_tool_ids 引用挂到 agent。多 agent 可复用同一工具。

``params`` 是 JSON Schema：LLM 据此结构化生成调用参数；agent 运行时按参数
发起 HTTP 调用（POST 整体作 body / GET 作 query），响应回灌给 LLM。

注意：``url`` 须公网可达；localhost/私网会被 SSRF 校验拒绝（见 validate_safe_url）。

运行：uv run python examples/webhook_tool.py
"""

import httpx

BASE = "http://localhost:8000"
TENANT = "demo"
# 业务 HTTP 接口（须公网可达；localhost/私网会被 SSRF 校验拒绝）
WEBHOOK_URL = "https://httpbin.org/post"


def main() -> None:
    with httpx.Client(base_url=BASE, headers={"X-Tenant-ID": TENANT}, timeout=30) as c:
        # 1. 注册 webhook 工具资源（独立公共资源，多 agent 可复用）
        tool = c.post(
            "/webhook-tools",
            json={
                "name": "查询订单",
                "description": "按订单号查询订单状态",
                "url": WEBHOOK_URL,
                "method": "POST",
                "params": {
                    "order_id": {"type": "string", "description": "订单号，如 ORD-2026-0001"},
                },
            },
        ).json()
        print(f"已创建 webhook 工具: {tool['id']}")

        # 2. 创建 agent，用 webhook_tool_ids 引用该工具
        aid = c.post(
            "/agents",
            json={"name": "order-agent", "model": "mock", "webhook_tool_ids": [tool["id"]]},
        ).json()["id"]
        print(f"已创建挂载 webhook 工具的 agent: {aid}")
        print("agent 运行时，LLM 会按 params schema 生成参数并调用该 HTTP 接口")


if __name__ == "__main__":
    main()
