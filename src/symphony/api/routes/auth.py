"""认证端点：登录签发 session、登出吊销、获取当前用户与成员关系。"""

import time
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request, status

from symphony.api.deps import StoreDep, current_principal
from symphony.api.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    MembershipResponse,
    UserResponse,
)
from symphony.config import settings
from symphony.core.auth import hash_password, verify_password
from symphony.models.session import Session
from symphony.models.user import UserStatus
from symphony.utils import utc_now

router = APIRouter(prefix="/auth", tags=["auth"])


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """用户不存在路径用的真实 bcrypt 哈希（懒加载）。

    用于恒定时间校验，避免响应时间泄漏用户存在性。懒加载：把 ~235ms 哈希计算从
    模块导入（影响启动与测试收集）推迟到首条用户不存在登录时一次性计算并缓存。
    注意：必须用真实哈希——``"$2b$12$" + "x"*53`` 不是合法 bcrypt 哈希，checkpw
    解析 salt 抛 ValueError 被吞掉后瞬时返回（~0.007ms），与真实校验差数万倍，泄漏存在性。
    """
    return hash_password("dummy-secret-not-used-anywhere")


# 登录限流：按 email 记录近期失败时间戳（进程内单机；多 worker 需 Redis）。
# _LOGIN_FAILURES[email] = [timestamp, ...]，访问时按 login_window_secs 裁剪。
_LOGIN_FAILURES: dict[str, list[float]] = defaultdict(list)
# 跟踪 email 数上限：防攻击者用海量不同 email 探测致 dict 无界增长。
_LOGIN_MAX_TRACKED = 10000


def _record_login_failure(email: str) -> None:
    """记录一次登录失败；按窗口裁剪旧条目后追加，超上限淘汰最旧 email。"""
    now = time.monotonic()
    cutoff = now - settings.login_window_secs
    bucket = [t for t in _LOGIN_FAILURES[email] if t >= cutoff]
    bucket.append(now)
    _LOGIN_FAILURES[email] = bucket
    # 超上限：淘汰最后失败时间最早的 email（LRU 语义），防 dict 无限增长
    if len(_LOGIN_FAILURES) > _LOGIN_MAX_TRACKED:
        oldest = min(_LOGIN_FAILURES, key=lambda e: _LOGIN_FAILURES[e][-1])
        _LOGIN_FAILURES.pop(oldest, None)


def _login_locked(email: str) -> bool:
    """是否已达失败上限（窗口内失败次数 ≥ login_max_attempts）。"""
    now = time.monotonic()
    cutoff = now - settings.login_window_secs
    bucket = _LOGIN_FAILURES.get(email)
    if not bucket:
        return False
    recent = [t for t in bucket if t >= cutoff]
    if recent:
        _LOGIN_FAILURES[email] = recent
    else:
        # 窗口内无失败：删条目，避免查询不存在的 email 也常驻空 list
        _LOGIN_FAILURES.pop(email, None)
    return len(recent) >= settings.login_max_attempts


@router.post("/login")
async def login(req: LoginRequest, store: StoreDep) -> dict:
    """email + password -> session token（opaque，存 store，可即时吊销）。

    恒定时间：用户不存在与密码错均返回 401，不泄漏存在性。
    限流：同一 email 在窗口内失败达上限后返回 429，防暴力破解。
    """
    if _login_locked(req.email):
        raise HTTPException(status_code=429, detail="too many login attempts, try later")
    user = await store.get_user_by_email(req.email)
    # 即便 user 为 None 也跑一次 verify，恒定时间（避免根据耗时推断用户存在）
    ok = (
        verify_password(req.password, user.password_hash)
        if user
        else verify_password(req.password, _dummy_hash())
    )
    if user is None or not ok:
        _record_login_failure(req.email)
        raise HTTPException(status_code=401, detail="invalid credentials")
    if user.status == UserStatus.DISABLED:
        # disabled 属凭证正确但账号禁用；不计入失败限流（避免锁定已知正确密码的合法用户）
        raise HTTPException(status_code=403, detail="user disabled")
    # 成功：清空该 email 的失败计数
    _LOGIN_FAILURES.pop(req.email, None)
    session = Session(
        user_id=user.id,
        expires_at=utc_now() + timedelta(days=settings.session_ttl_days),
    )
    await store.save_session(session)
    memberships = await store.list_user_memberships(user.id)
    return {
        "token": session.token,
        "user": UserResponse.from_user(user).model_dump(),
        "memberships": [MembershipResponse.from_membership(m).model_dump() for m in memberships],
    }


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(request: Request, store: StoreDep) -> dict:
    """吊销当前 session token。"""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        await store.delete_session(auth[7:].strip())
    return {"ok": True}


@router.post("/password")
async def change_password(req: ChangePasswordRequest, request: Request, store: StoreDep) -> dict:
    """自助改密：校验旧密码 → 更新 → 清场所有旧 session → 续发新 token。

    旧密码错计入登录限流（按 email，复用 /auth/login 的防爆破）；改密即不信任旧 token，
    故清场全部 session，仅给当前请求方续发新 token（其他设备被踢下线）。
    """
    principal = current_principal(request)
    if principal.user is None:
        raise HTTPException(status_code=401, detail="not authenticated")
    user = principal.user
    if _login_locked(user.email):
        raise HTTPException(status_code=429, detail="too many login attempts, try later")
    if not verify_password(req.old_password, user.password_hash):
        _record_login_failure(user.email)
        raise HTTPException(status_code=401, detail="invalid credentials")
    if user.status == UserStatus.DISABLED:
        raise HTTPException(status_code=403, detail="user disabled")
    user.password_hash = hash_password(req.new_password)
    await store.save_user(user)
    await store.delete_user_sessions(user.id)
    _LOGIN_FAILURES.pop(user.email, None)
    session = Session(
        user_id=user.id,
        expires_at=utc_now() + timedelta(days=settings.session_ttl_days),
    )
    await store.save_session(session)
    return {"token": session.token, "user": UserResponse.from_user(user).model_dump()}


@router.get("/me")
async def me(request: Request, store: StoreDep) -> dict:
    """当前用户 + memberships（前端租户切换用）。

    开发模式（无 key 配置）下中间件放行，但 ``principal.user`` 为 None ->
    端点仍 401；认证开启时由中间件 401 兜底。
    """
    principal = current_principal(request)
    if principal.user is None:
        raise HTTPException(status_code=401, detail="not authenticated")
    memberships = await store.list_user_memberships(principal.user.id)
    return {
        "user": UserResponse.from_user(principal.user).model_dump(),
        "memberships": [MembershipResponse.from_membership(m).model_dump() for m in memberships],
    }
