"""Run 路由：提交任务与查询状态。"""

from fastapi import APIRouter, HTTPException, status

from symphony.api.deps import ExecutorDep, StoreDep, TenantDep
from symphony.api.schemas import CreateRunRequest, RunResponse
from symphony.core.agent import build_agent, run_agent
from symphony.models.agent import Run

router = APIRouter(tags=["runs"])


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

    run = Run(tenant_id=tenant, agent_id=agent_id, input=req.input)
    await store.save_run(run)

    async def execute():
        a = await build_agent(agent, store)
        return await run_agent(a, run.input, run.id)

    if req.mode == "sync":
        # 同步执行：阻塞至完成，返回最终结果
        updated = await executor.execute_sync(run, execute)
        return RunResponse.from_run(updated)

    # 异步执行：入队后立即返回（status=queued）
    await executor.submit(run, execute)
    return RunResponse.from_run(run)


@router.get("/runs", response_model=list[RunResponse])
async def list_runs(tenant: TenantDep, store: StoreDep) -> list[RunResponse]:
    runs = await store.list_runs(tenant)
    return [RunResponse.from_run(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_run(run_id: str, tenant: TenantDep, store: StoreDep) -> RunResponse:
    run = await store.get_run(tenant, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return RunResponse.from_run(run)
