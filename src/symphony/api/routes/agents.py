"""Agent CRUD 路由。"""

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import AgentResponse, CreateAgentRequest, build_resource
from symphony.models.agent import AgentConfig

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(
    req: CreateAgentRequest, tenant: TenantDep, store: StoreDep
) -> AgentResponse:
    agent = build_resource(req, AgentConfig, tenant, None)
    await store.save_agent(agent)
    return AgentResponse.from_agent(agent)


@router.get("", response_model=list[AgentResponse])
async def list_agents(
    tenant: TenantDep,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[AgentResponse]:
    agents = await store.list_agents(tenant, limit=limit, offset=offset)
    return [AgentResponse.from_agent(a) for a in agents]


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(agent_id: str, tenant: TenantDep, store: StoreDep) -> AgentResponse:
    agent = await store.get_agent(tenant, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")
    return AgentResponse.from_agent(agent)


@router.patch("/{agent_id}", response_model=AgentResponse)
async def update_agent(
    agent_id: str, req: CreateAgentRequest, tenant: TenantDep, store: StoreDep
) -> AgentResponse:
    existing = await store.get_agent(tenant, agent_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="agent not found")
    updated = build_resource(req, AgentConfig, tenant, existing)
    await store.save_agent(updated)
    return AgentResponse.from_agent(updated)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(agent_id: str, tenant: TenantDep, store: StoreDep) -> None:
    # 跨租户/不存在均返回 204（避免探测租户内资源存在性）
    await store.delete_agent(tenant, agent_id)
