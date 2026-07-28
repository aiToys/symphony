"""Webhook 工具资源 CRUD 路由。

独立资源：把业务 HTTP 接口包装成可复用工具，多 agent 经
``AgentConfig.webhook_tool_ids`` 引用。

create/update 复用 ``build_resource``（走构造而非 model_copy，确保 url/headers 的
SSRF 与长度校验在更新时也触发）。
"""

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import CreateWebhookToolRequest, WebhookToolResponse, build_resource
from symphony.models.agent import WebhookToolSpec

router = APIRouter(prefix="/webhook-tools", tags=["webhook-tools"])


@router.get("", response_model=list[WebhookToolResponse])
async def list_webhook_tools(
    tenant: TenantDep,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[WebhookToolResponse]:
    tools = await store.list_webhook_tools(tenant, limit=limit, offset=offset)
    return [WebhookToolResponse.from_tool(t) for t in tools]


@router.post("", response_model=WebhookToolResponse, status_code=status.HTTP_201_CREATED)
async def create_webhook_tool(
    req: CreateWebhookToolRequest, tenant: TenantDep, store: StoreDep
) -> WebhookToolResponse:
    tool = build_resource(req, WebhookToolSpec, tenant, None)
    await store.save_webhook_tool(tool)
    return WebhookToolResponse.from_tool(tool)


@router.get("/{tool_id}", response_model=WebhookToolResponse)
async def get_webhook_tool(tool_id: str, tenant: TenantDep, store: StoreDep) -> WebhookToolResponse:
    tool = await store.get_webhook_tool(tenant, tool_id)
    if tool is None:
        raise HTTPException(status_code=404, detail="webhook tool not found")
    return WebhookToolResponse.from_tool(tool)


@router.put("/{tool_id}", response_model=WebhookToolResponse)
async def update_webhook_tool(
    tool_id: str, req: CreateWebhookToolRequest, tenant: TenantDep, store: StoreDep
) -> WebhookToolResponse:
    existing = await store.get_webhook_tool(tenant, tool_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="webhook tool not found")
    updated = build_resource(req, WebhookToolSpec, tenant, existing)
    await store.save_webhook_tool(updated)
    return WebhookToolResponse.from_tool(updated)


@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook_tool(tool_id: str, tenant: TenantDep, store: StoreDep) -> None:
    # 跨租户/不存在均返回 204（避免探测租户内资源存在性，与 agents 一致）
    await store.delete_webhook_tool(tenant, tool_id)
    # 级联清理 agent 引用：避免悬空 id 残留（build_agent 会跳过，但 API 不再返回无效 id）
    for agent in await store.list_agents(tenant):
        if tool_id in agent.webhook_tool_ids:
            agent.webhook_tool_ids = [i for i in agent.webhook_tool_ids if i != tool_id]
            await store.save_agent(agent)
