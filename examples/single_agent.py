"""最小单 agent 闭环：mock 模型 + calculator 工具，零配置可跑。

运行：uv run python examples/single_agent.py
"""

import asyncio

from symphony.core.agent import build_agent, run_agent
from symphony.models.agent import AgentConfig
from symphony.store.base import InMemoryStore


async def main() -> None:
    store = InMemoryStore()
    cfg = AgentConfig(
        tenant_id="demo",
        name="math-agent",
        system_prompt="你是数学计算助手，用 calculator 完成四则运算。",
        tools=["calculator"],
        model="mock",
    )
    agent = await build_agent(cfg, store)
    output, steps = await run_agent(agent, "算一下 7 乘以 8", thread_id="t1")
    print("最终输出:", output)
    print(f"步骤数: {len(steps)}")


if __name__ == "__main__":
    asyncio.run(main())
