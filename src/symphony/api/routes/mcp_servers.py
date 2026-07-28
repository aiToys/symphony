"""MCP server 资源 CRUD 路由。

独立资源：多 agent 经 ``AgentConfig.mcp_server_ids`` 引用同一 server，
集中管理 url / headers（含 token），轮换一处生效。

create/update 复用 ``build_resource``（走构造而非 model_copy，确保 url/headers 的
SSRF 与长度校验在更新时也触发）。
"""

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import CreateMcpServerRequest, McpServerResponse, build_resource
from symphony.models.agent import MCPServerSpec

router = APIRouter(prefix="/mcp-servers", tags=["mcp-servers"])


@router.get("", response_model=list[McpServerResponse])
async def list_mcp_servers(
    tenant: TenantDep,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[McpServerResponse]:
    servers = await store.list_mcp_servers(tenant, limit=limit, offset=offset)
    return [McpServerResponse.from_server(s) for s in servers]


@router.post("", response_model=McpServerResponse, status_code=status.HTTP_201_CREATED)
async def create_mcp_server(
    req: CreateMcpServerRequest, tenant: TenantDep, store: StoreDep
) -> McpServerResponse:
    server = build_resource(req, MCPServerSpec, tenant, None)
    await store.save_mcp_server(server)
    return McpServerResponse.from_server(server)


@router.get("/{server_id}", response_model=McpServerResponse)
async def get_mcp_server(server_id: str, tenant: TenantDep, store: StoreDep) -> McpServerResponse:
    server = await store.get_mcp_server(tenant, server_id)
    if server is None:
        raise HTTPException(status_code=404, detail="mcp server not found")
    return McpServerResponse.from_server(server)


@router.put("/{server_id}", response_model=McpServerResponse)
async def update_mcp_server(
    server_id: str, req: CreateMcpServerRequest, tenant: TenantDep, store: StoreDep
) -> McpServerResponse:
    existing = await store.get_mcp_server(tenant, server_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="mcp server not found")
    updated = build_resource(req, MCPServerSpec, tenant, existing)
    await store.save_mcp_server(updated)
    return McpServerResponse.from_server(updated)


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mcp_server(server_id: str, tenant: TenantDep, store: StoreDep) -> None:
    # 跨租户/不存在均返回 204（避免探测租户内资源存在性，与 agents 一致）
    await store.delete_mcp_server(tenant, server_id)
    # 级联清理 agent 引用：避免悬空 id 残留（build_agent 会跳过，但 API 不再返回无效 id）
    for agent in await store.list_agents(tenant):
        if server_id in agent.mcp_server_ids:
            agent.mcp_server_ids = [i for i in agent.mcp_server_ids if i != server_id]
            await store.save_agent(agent)
