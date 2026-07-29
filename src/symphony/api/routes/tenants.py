"""租户管理面 CRUD（PlatformAdminDep 保护：平台超管 token 或 admin key）。

Tenant 为顶层治理实体：SaaS 化 L1 的「真租户」入口——严格准入下，
未在此注册的 X-Tenant-ID 一律被 deps.tenant_id 拒绝（404）。

无 DELETE：物理删除需级联清理该租户全部数据，风险高且不可逆；
禁用请用 PUT 将 status 置为 disabled（软删除，准入拒绝其请求）。
"""

import re

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import PlatformAdminDep, StoreDep
from symphony.api.schemas import (
    CreateTenantRequest,
    TenantResponse,
    UpdateTenantRequest,
)
from symphony.models.membership import Membership, Role
from symphony.models.tenant import Tenant
from symphony.utils import ID_RE, uuid_hex

router = APIRouter(prefix="/tenants", tags=["tenants"])


@router.get("", response_model=list[TenantResponse])
async def list_tenants(
    _: PlatformAdminDep,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[TenantResponse]:
    return [
        TenantResponse.from_tenant(t) for t in await store.list_tenants(limit=limit, offset=offset)
    ]


@router.post("", response_model=TenantResponse, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    _: PlatformAdminDep, req: CreateTenantRequest, store: StoreDep
) -> TenantResponse:
    tid = req.id or uuid_hex()
    if req.id and not re.match(ID_RE, req.id):
        raise HTTPException(status_code=400, detail="id must be 1-64 chars of [A-Za-z0-9_-]")
    if await store.get_tenant(tid) is not None:
        raise HTTPException(status_code=409, detail="tenant id already exists")
    # 先校验 owner 存在，再落库租户，避免部分失败留下孤儿租户（无 DELETE 端点，不可逆）
    owner = None
    if req.owner_email:
        owner = await store.get_user_by_email(req.owner_email)
        if owner is None:
            raise HTTPException(status_code=404, detail="owner user not found")
    tenant = Tenant(id=tid, name=req.name)
    await store.save_tenant(tenant)
    if owner is not None:
        await store.save_membership(Membership(tenant_id=tid, user_id=owner.id, role=Role.OWNER))
    return TenantResponse.from_tenant(tenant)


@router.get("/{tenant_id}", response_model=TenantResponse)
async def get_tenant(_: PlatformAdminDep, tenant_id: str, store: StoreDep) -> TenantResponse:
    tenant = await store.get_tenant(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    return TenantResponse.from_tenant(tenant)


@router.patch("/{tenant_id}", response_model=TenantResponse)
async def update_tenant(
    _: PlatformAdminDep,
    tenant_id: str,
    req: UpdateTenantRequest,
    store: StoreDep,
) -> TenantResponse:
    existing = await store.get_tenant(tenant_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    updated = Tenant(
        id=existing.id, name=req.name, status=req.status, created_at=existing.created_at
    )
    await store.save_tenant(updated)
    return TenantResponse.from_tenant(updated)
