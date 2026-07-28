"""用户管理（platform_admin）：列用户、建用户、改密/改状态。"""

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import PlatformAdminDep, StoreDep
from symphony.api.schemas import CreateUserRequest, UpdateUserRequest, UserResponse
from symphony.core.auth import hash_password
from symphony.models.user import User, UserStatus

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserResponse])
async def list_users(
    _: PlatformAdminDep,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[UserResponse]:
    return [UserResponse.from_user(u) for u in await store.list_users(limit=limit, offset=offset)]


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(_: PlatformAdminDep, req: CreateUserRequest, store: StoreDep) -> UserResponse:
    if await store.get_user_by_email(req.email) is not None:
        raise HTTPException(status_code=409, detail="email already registered")
    user = User(
        email=req.email,
        password_hash=hash_password(req.password),
        is_platform_admin=req.is_platform_admin,
    )
    await store.save_user(user)
    return UserResponse.from_user(user)


@router.patch("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: str,
    req: UpdateUserRequest,
    _: PlatformAdminDep,
    store: StoreDep,
) -> UserResponse:
    """改密 / 改状态（仅 platform_admin）。

    spec 即时吊销：改密或置 disabled 时，调 ``delete_user_sessions`` 清掉该用户全部存量
    session——opaque token 存 store 的核心收益正在于此（不必等自然过期）。
    """
    user = await store.get_user(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="user not found")
    if req.password is None and req.status is None:
        raise HTTPException(status_code=400, detail="no updatable fields supplied")
    if req.password is not None:
        user.password_hash = hash_password(req.password)
    if req.status is not None:
        user.status = req.status
    await store.save_user(user)
    # 改密 / 禁用 → 存量 session 立即失效（重新激活不自动恢复，需重新登录）
    if req.password is not None or req.status is UserStatus.DISABLED:
        await store.delete_user_sessions(user_id)
    return UserResponse.from_user(user)
