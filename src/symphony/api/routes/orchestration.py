"""编排路由：pipeline（串行链式）与 fan-out（并行聚合）。"""

from fastapi import APIRouter, HTTPException, status

from symphony.api.deps import ExecutorDep, StoreDep, TenantDep
from symphony.api.schemas import FanoutRequest, PipelineRequest, RunResponse
from symphony.core.orchestration import run_fanout, run_pipeline
from symphony.models.agent import Run

router = APIRouter(tags=["orchestration"])


async def _resolve_agents(tenant: str, agent_ids: list[str], store) -> list:
    configs = []
    for aid in agent_ids:
        a = await store.get_agent(tenant, aid)
        if a is None:
            raise HTTPException(status_code=404, detail=f"agent not found: {aid}")
        configs.append(a)
    return configs


@router.post(
    "/orchestration/pipeline",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_pipeline_run(
    req: PipelineRequest,
    tenant: TenantDep,
    store: StoreDep,
    executor: ExecutorDep,
) -> RunResponse:
    if len(req.agent_ids) < 2:
        raise HTTPException(status_code=400, detail="pipeline requires at least 2 agents")
    configs = await _resolve_agents(tenant, req.agent_ids, store)
    run = Run(tenant_id=tenant, agent_id="pipeline", input=req.input)
    await store.save_run(run)

    async def execute():
        return await run_pipeline(configs, run.input, run.id, store)

    if req.mode == "sync":
        updated = await executor.execute_sync(run, execute)
        return RunResponse.from_run(updated)
    await executor.submit(run, execute)
    return RunResponse.from_run(run)


@router.post(
    "/orchestration/fanout",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_fanout_run(
    req: FanoutRequest,
    tenant: TenantDep,
    store: StoreDep,
    executor: ExecutorDep,
) -> RunResponse:
    if len(req.agent_ids) < 2:
        raise HTTPException(status_code=400, detail="fanout requires at least 2 agents")
    configs = await _resolve_agents(tenant, req.agent_ids, store)
    run = Run(tenant_id=tenant, agent_id="fanout", input=req.input)
    await store.save_run(run)

    async def execute():
        return await run_fanout(configs, run.input, run.id, store)

    if req.mode == "sync":
        updated = await executor.execute_sync(run, execute)
        return RunResponse.from_run(updated)
    await executor.submit(run, execute)
    return RunResponse.from_run(run)
