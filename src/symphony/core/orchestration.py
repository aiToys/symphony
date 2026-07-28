"""编排模式：pipeline（串行链式）与 fan-out（并行聚合）。

纯 async 编排，复用单 agent 抽象，不引入额外图状态机
（顺序/并行调度用 asyncio 即可，保持简单）。
"""

import asyncio
import logging

from symphony.core.agent import build_agent, run_agent
from symphony.models.agent import AgentConfig, RunStep

logger = logging.getLogger(__name__)


def _label(steps: list[RunStep], agent_name: str) -> None:
    """给步骤标注所属 agent（独立字段），不污染 content 原始数据。"""
    for s in steps:
        s.agent_name = agent_name


def _empty_usage() -> dict[str, int]:
    return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def _add_usage(total: dict[str, int], usage: dict[str, int]) -> None:
    for k in total:
        total[k] += int(usage.get(k, 0))


async def run_pipeline(
    configs: list[AgentConfig],
    user_input: str,
    run_id: str,
    store=None,
) -> tuple[str, list[RunStep], dict[str, int]]:
    """串行：前一个 agent 输出作为后一个输入，返回 (最终输出, 全部步骤, 累计 token)。

    错误隔离：任一 agent 抛异常（如真实 LLM 接口错误）时记录错误并短路——
    串行链路后继依赖前驱输出，前驱失败则无有效输入继续；返回错误信息作为
    最终输出（run 仍 completed，可见失败原因），与 fanout 的容错语义对称。
    """
    current = user_input
    all_steps: list[RunStep] = []
    total = _empty_usage()
    for i, cfg in enumerate(configs):
        agent = await build_agent(cfg, store)
        try:
            output, steps, usage = await run_agent(agent, current, thread_id=f"{run_id}-p{i}")
        except Exception as exc:  # 编排层兜底：任何 agent 错误都不拖垮 run
            logger.warning(
                "pipeline agent '%s' 失败，链路短路: %s: %s", cfg.name, type(exc).__name__, exc
            )
            current = f"[{cfg.name}]: [error] {type(exc).__name__}: {exc}"
            break
        _label(steps, cfg.name)
        all_steps.extend(steps)
        _add_usage(total, usage)
        current = output
    return current, all_steps, total


async def run_fanout(
    configs: list[AgentConfig],
    user_input: str,
    run_id: str,
    store=None,
) -> tuple[str, list[RunStep], dict[str, int]]:
    """并行：同一输入分发给所有 agent，聚合 (各输出, 全部步骤, 累计 token)。"""

    async def _run_one(i: int, cfg: AgentConfig):
        agent = await build_agent(cfg, store)
        output, steps, usage = await run_agent(agent, user_input, thread_id=f"{run_id}-f{i}")
        _label(steps, cfg.name)
        return output, steps, usage

    # return_exceptions=True：单个 agent 失败不拖垮整体，失败信息嵌入聚合输出
    results = await asyncio.gather(
        *[_run_one(i, c) for i, c in enumerate(configs)], return_exceptions=True
    )
    all_steps: list[RunStep] = []
    total = _empty_usage()
    parts: list[str] = []
    for cfg, result in zip(configs, results, strict=True):
        if isinstance(result, BaseException):
            parts.append(f"[{cfg.name}]: [error] {type(result).__name__}: {result}")
            continue
        output, steps, usage = result
        all_steps.extend(steps)
        _add_usage(total, usage)
        parts.append(f"[{cfg.name}]: {output}")
    return "\n---\n".join(parts), all_steps, total
