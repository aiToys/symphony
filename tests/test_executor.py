"""Executor 行为测试：dispatch 分发、背压限流、优雅关闭。"""

import asyncio

from symphony.core.executor import InMemoryExecutor
from symphony.models.agent import Run, RunStatus
from symphony.store.base import InMemoryStore


async def _make_executor() -> tuple[InMemoryExecutor, InMemoryStore]:
    store = InMemoryStore()
    await store.init()
    return InMemoryExecutor(store), store


async def _seed_run(store, tenant="t1", agent_id="a"):
    run = Run(tenant_id=tenant, agent_id=agent_id, input="x")
    await store.save_run(run)
    return run


async def test_dispatch_sync_returns_completed_run():
    executor, store = await _make_executor()
    run = await _seed_run(store)

    async def fn():
        return "done", [], {}

    result = await executor.dispatch(run, fn, "sync")
    assert result.status == RunStatus.COMPLETED
    assert result.output == "done"


async def test_dispatch_async_returns_queued_run():
    executor, store = await _make_executor()
    run = await _seed_run(store)

    async def fn():
        await asyncio.sleep(0.05)
        return "done", [], {}

    result = await executor.dispatch(run, fn, "async")
    # 异步立即返回，状态应仍为 queued（尚未被调度）
    assert result.status == RunStatus.QUEUED
    # 等待后台完成
    await asyncio.sleep(0.2)
    final = await store.get_run(run.tenant_id, run.id)
    assert final.status == RunStatus.COMPLETED


async def test_execute_failure_marks_failed_with_safe_error():
    executor, store = await _make_executor()
    run = await _seed_run(store)

    async def fn():
        raise ValueError("boom: secret-context-xyz")

    result = await executor.dispatch(run, fn, "sync")
    assert result.status == RunStatus.FAILED
    # 错误信息含类型名 + 消息，但经过脱敏/截断
    assert "ValueError" in result.error
    assert "secret-context-xyz" in result.error  # 消息体保留便于排查


async def test_shutdown_waits_inflight_tasks():
    executor, store = await _make_executor()
    run = await _seed_run(store)
    started = asyncio.Event()

    async def fn():
        started.set()
        await asyncio.sleep(0.1)
        return "done", [], {}

    await executor.submit(run, fn)
    await started.wait()
    await executor.shutdown(timeout=2.0)
    final = await store.get_run(run.tenant_id, run.id)
    assert final.status == RunStatus.COMPLETED


async def test_shutdown_timeout_cancels_inflight():
    """超时未完成的任务被取消（不无限阻塞关闭）。"""
    executor, store = await _make_executor()
    run = await _seed_run(store)
    started = asyncio.Event()

    async def fn():
        started.set()
        await asyncio.sleep(10)  # 远超 shutdown timeout
        return "done", [], {}

    await executor.submit(run, fn)
    await started.wait()
    # timeout 极小，应触发取消分支而非等待 10s
    t0 = asyncio.get_running_loop().time()
    await executor.shutdown(timeout=0.1)
    elapsed = asyncio.get_running_loop().time() - t0
    assert elapsed < 2.0, "shutdown 未在超时后取消任务"
    assert not executor._tasks, "取消后任务集合应清空"


async def test_concurrency_is_capped():
    """同时提交超过 max_concurrency 的任务，瞬时并发不超过上限。"""
    executor, store = await _make_executor()
    # 重新构造小并发执行器
    executor = InMemoryExecutor(store, max_concurrency=2)

    current = 0
    peak = 0

    async def fn():
        nonlocal current, peak
        current += 1
        peak = max(peak, current)
        await asyncio.sleep(0.05)
        current -= 1
        return "done", [], {}

    runs = [await _seed_run(store, agent_id=f"a{i}") for i in range(6)]
    await asyncio.gather(*[executor.submit(r, fn) for r in runs])
    await executor.shutdown(timeout=5.0)
    assert peak <= 2, f"并发峰值 {peak} 超过上限 2"


async def test_cancel_aborts_running_task_and_marks_cancelled():
    """cancel 运行中任务：标记 CANCELLED 并中止后台执行（不被 _execute 误标 FAILED）。"""
    executor, store = await _make_executor()
    run = await _seed_run(store)
    started = asyncio.Event()

    async def fn():
        started.set()
        await asyncio.sleep(10)  # 远超测试时长，只能被 cancel 中止
        return "done", [], {}

    await executor.submit(run, fn)
    await started.wait()  # 确保已进入 running（已过 RUNNING 标记）
    cancelled = await executor.cancel(run)
    assert cancelled is True
    await asyncio.sleep(0.1)  # 等 task 结束清理
    final = await store.get_run(run.tenant_id, run.id)
    assert final.status == RunStatus.CANCELLED
    assert not executor._run_tasks, "取消后 run_tasks 映射应清空"


async def test_cancel_after_task_done_does_not_overwrite():
    """cancel 不覆写已完成 task 的终态：task 完成后 cancel 返回 False 且状态保持 COMPLETED。

    修复前 cancel 无条件 _try_update(CANCELLED) 会把已完成 COMPLETED 覆写为 CANCELLED。
    """
    executor, store = await _make_executor()
    run = await _seed_run(store)

    async def fn():
        return "done", [], {}

    await executor.submit(run, fn)
    await asyncio.sleep(0.15)  # 等 task 完成并标记 COMPLETED
    assert (await store.get_run(run.tenant_id, run.id)).status == RunStatus.COMPLETED

    cancelled = await executor.cancel(run)
    assert cancelled is False  # task 已完成，不覆写
    final = await store.get_run(run.tenant_id, run.id)
    assert final.status == RunStatus.COMPLETED  # 未被误标 CANCELLED


async def test_cancel_unknown_run_returns_false():
    """cancel 不存在的 run：标记状态后返回 False（无后台任务可中止）。"""
    executor, store = await _make_executor()
    run = await _seed_run(store)
    # 不提交任务，直接 cancel
    cancelled = await executor.cancel(run)
    assert cancelled is False
    final = await store.get_run(run.tenant_id, run.id)
    assert final.status == RunStatus.CANCELLED


async def test_per_tenant_concurrency_is_capped():
    """每租户并发上限：同租户任务并发不超过 max_per_tenant（防 noisy neighbor 独占）。"""
    executor, store = await _make_executor()
    executor = InMemoryExecutor(store, max_concurrency=10, max_per_tenant=2)
    current = 0
    peak = 0

    async def fn():
        nonlocal current, peak
        current += 1
        peak = max(peak, current)
        await asyncio.sleep(0.05)
        current -= 1
        return "done", [], {}

    runs = [await _seed_run(store, agent_id=f"a{i}") for i in range(6)]
    await asyncio.gather(*[executor.submit(r, fn) for r in runs])
    await executor.shutdown(timeout=5.0)
    assert peak <= 2, f"同租户并发峰值 {peak} 超过每租户上限 2"
