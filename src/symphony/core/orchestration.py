"""编排模式：pipeline（串行链式）与 fan-out（并行聚合）。

纯 async 编排，复用单 agent 抽象，不引入额外图状态机
（顺序/并行调度用 asyncio 即可，保持简单）。
"""

import asyncio

from symphony.core.agent import build_agent, run_agent
from symphony.models.agent import AgentConfig, RunStep


def _label(steps: list[RunStep], agent_name: str) -> None:
    """给步骤标注所属 agent，便于多 agent 编排的可观测。"""
    for s in steps:
        if s.content:
            s.content = f"[{agent_name}] {s.content}"
        if s.name:
            s.name = f"{agent_name}:{s.name}"


async def run_pipeline(
    configs: list[AgentConfig],
    user_input: str,
    run_id: str,
    store=None,
) -> tuple[str, list[RunStep]]:
    """串行：前一个 agent 输出作为后一个输入，返回最终输出与全部步骤。"""
    current = user_input
    all_steps: list[RunStep] = []
    for i, cfg in enumerate(configs):
        agent = await build_agent(cfg, store)
        output, steps = await run_agent(agent, current, thread_id=f"{run_id}-p{i}")
        _label(steps, cfg.name)
        all_steps.extend(steps)
        current = output
    return current, all_steps


async def run_fanout(
    configs: list[AgentConfig],
    user_input: str,
    run_id: str,
    store=None,
) -> tuple[str, list[RunStep]]:
    """并行：同一输入分发给所有 agent，聚合各输出。"""

    async def _run_one(i: int, cfg: AgentConfig):
        agent = await build_agent(cfg, store)
        output, steps = await run_agent(agent, user_input, thread_id=f"{run_id}-f{i}")
        _label(steps, cfg.name)
        return output, steps

    results = await asyncio.gather(
        *[_run_one(i, c) for i, c in enumerate(configs)]
    )
    all_steps: list[RunStep] = []
    for _, steps in results:
        all_steps.extend(steps)
    # 聚合：拼接各 agent 输出
    aggregated = "\n---\n".join(
        f"[{cfg.name}]: {output}" for cfg, (output, _) in zip(configs, results)
    )
    return aggregated, all_steps
