"""多 agent pipeline：摘要 -> 写作（串行协作，前者输出喂给后者）。

运行：uv run python examples/pipeline.py
"""

import asyncio

from symphony.core.orchestration import run_pipeline
from symphony.models.agent import AgentConfig
from symphony.store.base import InMemoryStore


async def main() -> None:
    store = InMemoryStore()
    configs = [
        AgentConfig(
            tenant_id="demo",
            name="summarizer",
            system_prompt="你提取输入要点，输出要点式摘要。",
            tools=["echo"],
            model="mock",
        ),
        AgentConfig(
            tenant_id="demo",
            name="writer",
            system_prompt="你是写手，基于上游摘要扩写成段落。",
            tools=["echo"],
            model="mock",
        ),
    ]
    output, steps = await run_pipeline(
        configs, "写一段关于 AI agent 的内容", run_id="demo-run", store=store
    )
    print("pipeline 最终输出:", output)
    print(f"总步骤数: {len(steps)}")


if __name__ == "__main__":
    asyncio.run(main())
