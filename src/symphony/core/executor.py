"""异步执行器：管理 run 的提交与执行。

执行逻辑由调用方以 callable 注入（单 agent 或 team 协作），
执行器只负责状态机推进与后台调度，职责单一。
未来可替换为 ArqExecutor + Redis（跨进程、可恢复、可水平扩展）。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol, runtime_checkable

from symphony.models.agent import Run, RunStatus, RunStep
from symphony.store.base import Store
from symphony.utils import RunMode, utc_now

logger = logging.getLogger(__name__)

# 执行函数：返回 (最终输出, 步骤列表)
ExecuteFn = Callable[[], Awaitable[tuple[str, list[RunStep], dict[str, int]]]]

# 错误信息最大长度，避免把整个 traceback / 敏感上下文写回 run.error
_ERROR_MAX = 500


def safe_error(exc: BaseException) -> str:
    """脱敏的异常摘要：类型名 + 消息，截断长度，避免泄露内部细节。"""
    return f"{type(exc).__name__}: {exc}"[:_ERROR_MAX]


@runtime_checkable
class Executor(Protocol):
    """执行器接口（依赖倒置：API 只依赖此抽象）。"""

    async def submit(self, run: Run, execute_fn: ExecuteFn) -> None:
        """异步提交 run（立即返回，后台执行）。"""
        ...

    async def execute_sync(self, run: Run, execute_fn: ExecuteFn) -> Run:
        """同步执行 run（阻塞直到完成，返回更新后的 run）。"""
        ...

    async def dispatch(self, run: Run, execute_fn: ExecuteFn, mode: RunMode) -> Run:
        """按 mode 统一分发：sync 返回最终 run，async 入队返回初始 run。"""
        ...

    def limit(self, tenant_id: str) -> AbstractAsyncContextManager[None]:
        """并发限流上下文（供 stream 等绕过 dispatch 的路径复用限流）。"""
        ...

    async def cancel(self, run: Run) -> bool:
        """取消运行中任务（best-effort）；返回是否找到并取消了后台任务。"""
        ...

    async def shutdown(self, timeout: float = 5.0) -> None:
        """优雅关闭：等待未完成任务，超时则取消。"""
        ...


class InMemoryExecutor:
    """内存执行器：基于 asyncio 后台任务。

    - submit：创建后台任务，立即返回；调用方通过 GET /runs/{id} 轮询状态。
    - execute_sync：直接 await 执行，返回最终 run。
    - dispatch：按 mode 统一分发，消除调用方 sync/async 重复模板。

    通过 Semaphore 限制并发，防止突发流量打满事件循环 / LLM 限流。
    """

    def __init__(self, store: Store, max_concurrency: int = 16, max_per_tenant: int = 0) -> None:
        self._store = store
        self._max_concurrency = max_concurrency
        # 每租户并发上限（0=不限，防 noisy neighbor 独占全局槽位）
        self._max_per_tenant = max_per_tenant
        # 信号量延迟绑定到首次使用的 event loop（与 deps 模块级实例化兼容）
        self._semaphore: asyncio.Semaphore | None = None
        # 持有后台任务引用，避免被 GC 回收
        self._tasks: set[asyncio.Task] = set()
        # run_id -> task 映射，供 cancel 按 run 定位任务
        self._run_tasks: dict[str, asyncio.Task] = {}
        # 每租户信号量（延迟绑定，同 _semaphore）
        self._tenant_sems: dict[str, asyncio.Semaphore] = {}

    def _sem(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self._max_concurrency)
        return self._semaphore

    def _tenant_sem(self, tenant_id: str) -> asyncio.Semaphore | None:
        """每租户信号量（max_per_tenant<=0 时返回 None 表示不限）。"""
        if self._max_per_tenant <= 0:
            return None
        sem = self._tenant_sems.get(tenant_id)
        if sem is None:
            sem = asyncio.Semaphore(self._max_per_tenant)
            self._tenant_sems[tenant_id] = sem
        return sem

    @asynccontextmanager
    async def limit(self, tenant_id: str):
        """并发限流上下文：获取全局 + 每租户信号量。

        stream 端点绕过 executor.dispatch，需显式用 limit 才计入限流，
        防止流式请求绕过 max_concurrency / 每租户上限（防 noisy neighbor）。
        _execute 也复用此上下文，统一限流逻辑（DRY）。
        """
        tenant_sem = self._tenant_sem(tenant_id)
        if tenant_sem is not None:
            await tenant_sem.acquire()
        try:
            async with self._sem():
                yield
        finally:
            if tenant_sem is not None:
                tenant_sem.release()

    async def submit(self, run: Run, execute_fn: ExecuteFn) -> None:
        task = asyncio.create_task(self._execute(run, execute_fn))
        self._tasks.add(task)
        self._run_tasks[run.id] = task
        task.add_done_callback(self._on_done)

    def _on_done(self, task: asyncio.Task) -> None:
        """任务结束：从集合移除；若带异常（如 update_run 自身失败）记录日志避免静默丢失。"""
        self._tasks.discard(task)
        rid = next((k for k, v in self._run_tasks.items() if v is task), None)
        if rid is not None:
            del self._run_tasks[rid]
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("background run task crashed: %s", safe_error(exc))

    async def cancel(self, run: Run) -> bool:
        """取消运行：CAS 标记 CANCELLED（仅非终态），再中止后台 task。

        返回是否中止了后台 task（无 task 或已完成则 False；状态仍可能已标记 CANCELLED）。
        竞态保护：store.cancel_run_if_active 在 SQL/对象层原子检查非终态再更新，
        消除 get_run 与 update 间的 TOCTOU 窗口（避免 COMPLETED 被覆写为 CANCELLED）。
        """
        await self._store.cancel_run_if_active(run.tenant_id, run.id)
        task = self._run_tasks.get(run.id)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    async def execute_sync(self, run: Run, execute_fn: ExecuteFn) -> Run:
        return await self._execute(run, execute_fn)

    async def dispatch(self, run: Run, execute_fn: ExecuteFn, mode: RunMode) -> Run:
        if mode == "sync":
            return await self.execute_sync(run, execute_fn)
        await self.submit(run, execute_fn)
        return run

    async def shutdown(self, timeout: float = 5.0) -> None:
        """优雅关闭：等待在途任务，超时则取消并标记。"""
        if not self._tasks:
            return
        try:
            await asyncio.wait_for(
                asyncio.gather(*self._tasks, return_exceptions=True), timeout=timeout
            )
        except TimeoutError:
            logger.warning("executor 关闭超时，取消 %d 个未完成任务", len(self._tasks))
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _try_update(self, run: Run, **kwargs) -> None:
        """更新 run 状态，吞掉存储异常避免掩盖业务异常或导致 run 卡死（仅记日志）。

        磁盘满 / SQLite busy_timeout 超时等场景下，update_run 自身可能抛错；
        若不兜底，异常会冒泡到后台任务被 _on_done 静默吞掉，run 永远停在 queued/running。
        """
        try:
            await self._store.update_run(run.tenant_id, run.id, **kwargs)
        except Exception:
            logger.exception("failed to update run %s", run.id)

    async def _execute(self, run: Run, execute_fn: ExecuteFn) -> Run:
        """执行并更新 run 状态机：queued -> running -> completed | failed。

        经 limit() 限流（全局 + 每租户信号量），返回最终 run 对象（供 sync 路径直接使用）。
        所有状态更新经 _try_update 兜底，确保存储异常不致 run 卡死。
        """
        async with self.limit(run.tenant_id):
            await self._try_update(run, status=RunStatus.RUNNING, started_at=utc_now())
            try:
                output, steps, token_usage = await execute_fn()
                await self._try_update(
                    run,
                    status=RunStatus.COMPLETED,
                    output=output,
                    steps=steps,
                    token_usage=token_usage,
                    finished_at=utc_now(),
                )
            except Exception as exc:
                logger.exception("run failed: run_id=%s", run.id)
                await self._try_update(
                    run,
                    status=RunStatus.FAILED,
                    error=safe_error(exc),
                    finished_at=utc_now(),
                )
            updated = await self._store.get_run(run.tenant_id, run.id)
            return updated if updated is not None else run
