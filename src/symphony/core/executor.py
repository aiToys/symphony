"""异步执行器：管理 run 的提交与执行。

执行逻辑由调用方以 callable 注入（单 agent 或 team 协作），
执行器只负责状态机推进与后台调度，职责单一。
P1 替换为 ArqExecutor + Redis（跨进程、可恢复、可水平扩展）。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from symphony.models.agent import Run, RunStatus, RunStep
from symphony.store.base import Store

logger = logging.getLogger(__name__)

# 执行函数：返回 (最终输出, 步骤列表)
ExecuteFn = Callable[[], Awaitable[tuple[str, list[RunStep]]]]


def _now() -> datetime:
    return datetime.now(UTC)


@runtime_checkable
class Executor(Protocol):
    """执行器接口（依赖倒置：API 只依赖此抽象）。"""

    async def submit(self, run: Run, execute_fn: ExecuteFn) -> None:
        """异步提交 run（立即返回，后台执行）。"""
        ...

    async def execute_sync(self, run: Run, execute_fn: ExecuteFn) -> Run:
        """同步执行 run（阻塞直到完成，返回更新后的 run）。"""
        ...


class InMemoryExecutor:
    """内存执行器：基于 asyncio 后台任务。

    - submit：创建后台任务，立即返回；调用方通过 GET /runs/{id} 轮询状态。
    - execute_sync：直接 await 执行，返回最终 run。

    单进程内并发安全（asyncio 单线程模型）。
    """

    def __init__(self, store: Store) -> None:
        self._store = store
        # 持有后台任务引用，避免被 GC 回收
        self._tasks: set[asyncio.Task] = set()

    async def submit(self, run: Run, execute_fn: ExecuteFn) -> None:
        task = asyncio.create_task(self._execute(run, execute_fn))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def execute_sync(self, run: Run, execute_fn: ExecuteFn) -> Run:
        await self._execute(run, execute_fn)
        updated = await self._store.get_run(run.tenant_id, run.id)
        return updated if updated is not None else run

    async def _execute(self, run: Run, execute_fn: ExecuteFn) -> None:
        """执行并更新 run 状态机：queued -> running -> completed | failed。"""
        await self._store.update_run(
            run.tenant_id, run.id, status=RunStatus.RUNNING, started_at=_now()
        )
        try:
            output, steps = await execute_fn()
            await self._store.update_run(
                run.tenant_id,
                run.id,
                status=RunStatus.COMPLETED,
                output=output,
                steps=steps,
                finished_at=_now(),
            )
        except Exception as exc:  # noqa: BLE001 - 记录后标记失败，不向上抛
            logger.exception("run failed: run_id=%s", run.id)
            await self._store.update_run(
                run.tenant_id,
                run.id,
                status=RunStatus.FAILED,
                error=str(exc),
                finished_at=_now(),
            )
