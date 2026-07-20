"""Team 协作路由：supervisor 编排多 worker 完成任务。"""

from fastapi import APIRouter, HTTPException, status

from symphony.api.deps import ExecutorDep, StoreDep, TenantDep
from symphony.api.schemas import RunResponse, TeamRunRequest
from symphony.core.team import build_team, run_team
from symphony.models.agent import Run

router = APIRouter(tags=["teams"])


@router.post(
    "/teams/runs",
    response_model=RunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_team_run(
    req: TeamRunRequest,
    tenant: TenantDep,
    store: StoreDep,
    executor: ExecutorDep,
) -> RunResponse:
    supervisor = await store.get_agent(tenant, req.supervisor_id)
    if supervisor is None:
        raise HTTPException(status_code=404, detail="supervisor agent not found")

    workers = []
    for wid in req.worker_ids:
        w = await store.get_agent(tenant, wid)
        if w is None:
            raise HTTPException(
                status_code=404, detail=f"worker agent not found: {wid}"
            )
        workers.append(w)

    run = Run(tenant_id=tenant, agent_id=req.supervisor_id, input=req.input)
    await store.save_run(run)

    async def execute():
        team = await build_team(supervisor, workers, store)
        return await run_team(team, run.input, run.id)

    if req.mode == "sync":
        updated = await executor.execute_sync(run, execute)
        return RunResponse.from_run(updated)

    await executor.submit(run, execute)
    return RunResponse.from_run(run)
