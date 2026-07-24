"""消费 SSE 流式输出（HTTP 客户端示例，需服务在跑）。

步骤：
1. 启动服务：uv run uvicorn symphony.main:app --port 8000
2. 运行本例：uv run python examples/consume_sse.py
"""

import httpx

BASE = "http://localhost:8000"
TENANT = "demo"


def main() -> None:
    with httpx.Client(base_url=BASE, headers={"X-Tenant-ID": TENANT}, timeout=30) as c:
        # 确保有一个 agent（mock 模式）
        aid = c.post(
            "/agents",
            json={"name": "stream-demo", "model": "mock", "tools": ["echo"]},
        ).json()["id"]

    # 消费 SSE 流（fetch ReadableStream 风格的逐 chunk 读取）
    with httpx.stream(
        "POST",
        f"{BASE}/agents/{aid}/runs/stream",
        json={"input": "用中文打个招呼"},
        headers={"X-Tenant-ID": TENANT},
    ) as r:
        for line in r.iter_lines():
            if line.startswith("data: "):
                print("chunk:", line[6:])


if __name__ == "__main__":
    main()
