"""Agent CRUD 路由。"""

from fastapi import APIRouter, HTTPException, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import AgentResponse, CreateAgentRequest
from symphony.models.agent import AgentConfig

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(
    req: CreateAgentRequest, tenant: TenantDep, store: StoreDep
) -> AgentResponse:
    agent = AgentConfig(
        tenant_id=tenant,
        name=req.name,
        system_prompt=req.system_prompt,
        tools=req.tools,
        skill_ids=req.skill_ids,
        model=req.model,
    )
    await store.save_agent(agent)
    return AgentResponse.from_agent(agent)


@router.get("", response_model=list[AgentResponse])
async def list_agents(tenant: TenantDep, store: StoreDep) -> list[AgentResponse]:
    agents = await store.list_agents(tenant)
    return [AgentResponse.from_agent(a) for a in agents]


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(agent_id: str, tenant: TenantDep, store: StoreDep) -> AgentResponse:
    agent = await store.get_agent(tenant, agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")
    return AgentResponse.from_agent(agent)
