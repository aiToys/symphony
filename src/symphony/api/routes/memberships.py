"""租户成员管理（owner / 平台超管）：邀请、列、改角色、移除。

只接受 user token（owner/超管）；api_key 拒绝--成员管理是「人」的治理操作。
"""

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import OwnerDep, StoreDep
from symphony.api.schemas import (
    CreateMembershipRequest,
    MembershipResponse,
    UpdateMembershipRequest,
)
from symphony.models.membership import Membership

router = APIRouter(prefix="/tenants", tags=["memberships"])


@router.get("/{tenant_id}/memberships", response_model=list[MembershipResponse])
async def list_memberships(
    _: OwnerDep,
    tenant_id: str,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[MembershipResponse]:
    return [
        MembershipResponse.from_membership(m, email)
        for m, email in await store.list_memberships_with_user(
            tenant_id, limit=limit, offset=offset
        )
    ]


@router.post(
    "/{tenant_id}/memberships",
    response_model=MembershipResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_membership(
    _: OwnerDep, tenant_id: str, req: CreateMembershipRequest, store: StoreDep
) -> MembershipResponse:
    u = await store.get_user_by_email(req.user_email)
    if u is None:
        raise HTTPException(status_code=404, detail="user not found")
    if await store.get_membership(tenant_id, u.id) is not None:
        raise HTTPException(status_code=409, detail="user already a member")
    m = Membership(tenant_id=tenant_id, user_id=u.id, role=req.role)
    await store.save_membership(m)
    return MembershipResponse.from_membership(m, u.email)


@router.patch("/{tenant_id}/memberships/{user_id}", response_model=MembershipResponse)
async def update_membership(
    _: OwnerDep, tenant_id: str, user_id: str, req: UpdateMembershipRequest, store: StoreDep
) -> MembershipResponse:
    m = await store.get_membership(tenant_id, user_id)
    if m is None:
        raise HTTPException(status_code=404, detail="membership not found")
    updated = Membership(
        tenant_id=tenant_id, user_id=user_id, role=req.role, created_at=m.created_at
    )
    await store.save_membership(updated)
    u = await store.get_user(user_id)
    return MembershipResponse.from_membership(updated, u.email if u else None)


@router.delete("/{tenant_id}/memberships/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_membership(_: OwnerDep, tenant_id: str, user_id: str, store: StoreDep) -> None:
    if await store.get_membership(tenant_id, user_id) is None:
        raise HTTPException(status_code=404, detail="membership not found")
    await store.delete_membership(tenant_id, user_id)
