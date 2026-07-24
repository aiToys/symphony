"""Run 路由：提交任务与查询状态。"""

import json
import logging

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from symphony.api.deps import ExecutorDep, StoreDep, TenantDep
from symphony.api.schemas import NAME_MAX, CreateRunRequest, RunResponse
from symphony.core.agent import build_agent, run_agent, stream_agent
from symphony.core.executor import safe_error
from symphony.models.agent import Run, RunStatus
from symphony.utils import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(tags=["runs"])


def _sse(event: dict) -> str:
    """格式化为 SSE data 行。"""
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def _safe_update(store, tenant: str, run_id: str, **kwargs) -> None:
    """更新 run 状态，吞掉存储异常避免掩盖业务异常（仅记日志）。"""
    try:
        await store.update_run(tenant, run_id, **kwargs)
    except Exception:
        logger.exception("failed to update run %s/%s", tenant, run_id)


@router.post(
    "/agents/{agent_id}/runs",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_run(
    agent_id: str,
    req: CreateRunRequest,
    tenant: TenantDep,
    store: StoreDep,
    executor: ExecutorDep,
) -> RunResponse:
    agent = await store.get_agent(tenant, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")

    run = Run(
        tenant_id=tenant,
        agent_id=agent_id,
        input=req.input,
        thread_id=req.thread_id or "",
    )
    await store.save_run(run)

    async def execute():
        a = await build_agent(agent, store)
        return await run_agent(a, run.input, run.thread_id)

    # dispatch 按 mode 统一分发：sync 返回最终 run，async 入队返回初始 run
    updated = await executor.dispatch(run, execute, req.mode)
    return RunResponse.from_run(updated)


@router.get("/runs", response_model=list[RunResponse])
async def list_runs(
    tenant: TenantDep,
    store: StoreDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    agent_id: str | None = Query(default=None, max_length=NAME_MAX),
    thread_id: str | None = Query(default=None, max_length=NAME_MAX),
) -> list[RunResponse]:
    """列出当前租户的 runs，按创建时间倒序分页，可按 agent_id / thread_id 过滤。

    Store 层真分页与过滤下推 SQL，避免全表加载内存驻留 / OOM。
    """
    runs = await store.list_runs(
        tenant, limit=limit, offset=offset, agent_id=agent_id, thread_id=thread_id
    )
    return [RunResponse.from_run(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str, tenant: TenantDep, store: StoreDep) -> RunResponse:
    run = await store.get_run(tenant, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return RunResponse.from_run(run)


@router.post("/runs/{run_id}/cancel", response_model=RunResponse)
async def cancel_run(
    run_id: str, tenant: TenantDep, store: StoreDep, executor: ExecutorDep
) -> RunResponse:
    """取消运行中的任务：标记 CANCELLED 并中止后台执行。

    已处于终态（completed / failed / cancelled）的 run 返回 409。
    """
    run = await store.get_run(tenant, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    if run.status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED):
        raise HTTPException(status_code=409, detail=f"run already {run.status.value}")
    await executor.cancel(run)
    updated = await store.get_run(tenant, run_id)
    return RunResponse.from_run(updated if updated is not None else run)


@router.post(
    "/runs/{run_id}/retry", response_model=RunResponse, status_code=status.HTTP_201_CREATED
)
async def retry_run(
    run_id: str, tenant: TenantDep, store: StoreDep, executor: ExecutorDep
) -> RunResponse:
    """重试 run：基于原 run 的 agent_id/input 重建并同步执行（仅 single kind）。

    编排 run（pipeline/fanout/team）缺原 agent_ids 配置，请重新提交对应编排端点。
    """
    original = await store.get_run(tenant, run_id)
    if original is None:
        raise HTTPException(status_code=404, detail="run not found")
    if original.kind != "single":
        raise HTTPException(
            status_code=400,
            detail="retry only supports single-agent runs; "
            "orchestration runs (pipeline/fanout/team) please resubmit via the orchestration endpoint",
        )
    if original.status not in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED):
        raise HTTPException(
            status_code=409,
            detail="run still running or queued; wait for completion or cancel first",
        )
    agent = await store.get_agent(tenant, original.agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail=f"agent {original.agent_id} not found")
    run = Run(
        tenant_id=tenant,
        agent_id=original.agent_id,
        input=original.input,
        thread_id=original.thread_id,
        kind="single",
    )
    await store.save_run(run)

    async def execute():
        a = await build_agent(agent, store)
        return await run_agent(a, run.input, run.thread_id)

    updated = await executor.dispatch(run, execute, "sync")
    return RunResponse.from_run(updated)


@router.post("/agents/{agent_id}/runs/stream")
async def stream_run(
    agent_id: str,
    req: CreateRunRequest,
    tenant: TenantDep,
    store: StoreDep,
    executor: ExecutorDep,
) -> StreamingResponse:
    """流式执行（SSE）：逐 token 推送 AI 输出，结束后写入完整 Run 记录。

    与 sync/async 不同，流式直接在请求内推进（不经过 executor 后台调度），
    适合交互式前端 EventSource 订阅。真实 LLM 逐 token；mock 一次产出。
    """
    agent = await store.get_agent(tenant, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")

    run = Run(
        tenant_id=tenant,
        agent_id=agent_id,
        input=req.input,
        thread_id=req.thread_id or "",
    )
    await store.save_run(run)

    async def event_gen():
        async with executor.limit(tenant):
            try:
                await _safe_update(
                    store, tenant, run.id, status=RunStatus.RUNNING, started_at=utc_now()
                )
                built = await build_agent(agent, store)
                parts: list[str] = []
                async for token in stream_agent(built, run.input, run.thread_id):
                    parts.append(token)
                    yield _sse({"token": token})
                await _safe_update(
                    store,
                    tenant,
                    run.id,
                    status=RunStatus.COMPLETED,
                    output="".join(parts),
                    finished_at=utc_now(),
                )
                yield _sse({"done": True, "run_id": run.id})
            except Exception as exc:
                err = safe_error(exc)
                await _safe_update(
                    store,
                    tenant,
                    run.id,
                    status=RunStatus.FAILED,
                    error=err,
                    finished_at=utc_now(),
                )
                yield _sse({"error": err})
            finally:
                # 客户端断开（GeneratorExit / CancelledError 非 Exception 子类，
                # 不会进上面的 except）时确保 run 不卡在非终态，避免僵尸记录。
                cur = await store.get_run(tenant, run.id)
                if cur is not None and cur.status not in (
                    RunStatus.COMPLETED,
                    RunStatus.FAILED,
                    RunStatus.CANCELLED,
                ):
                    await _safe_update(
                        store,
                        tenant,
                        run.id,
                        status=RunStatus.FAILED,
                        error="client disconnected",
                        finished_at=utc_now(),
                    )

    return StreamingResponse(event_gen(), media_type="text/event-stream")
