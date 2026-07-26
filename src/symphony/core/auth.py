"""统一鉴权主体（Principal）：把请求来源解析为单一主体对象。

四态：
- anonymous_dev：两类 key 均未配置（开发模式），放行
- admin_key：命中 ADMIN_API_KEYS（等价平台超管，服务间凭证）
- api_key：命中租户级 API_KEYS（绑定 tenant_scope）
- user_session：Authorization: Bearer <opaque token>，查 store 的 session

中间件调用 resolve_principal_async 并写入 request.state.principal；
权限依赖（deps）从 principal 派生访问决策。

同步版 resolve_principal 仅依赖 InMemoryStore 内部字典（用于纯函数单测）；
真实后端（SQLite/postgres）走异步版。
"""

import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import bcrypt

from symphony.models.user import User, UserStatus
from symphony.utils import utc_now


def _aware_utc(dt: datetime) -> datetime:
    """把 offset-naive datetime 视作 UTC 并附加 tzinfo。

    SQLite 的 ``DateTime`` 列不带时区，读回为 naive；而 ``utc_now()`` 返回
    aware（UTC）时间，直接比较会抛 ``TypeError``。此处统一归一为 aware-UTC。
    """
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


PrincipalKind = Literal["user_session", "api_key", "admin_key", "anonymous_dev"]


@dataclass
class Principal:
    """请求主体。user_session 带 user；api_key 带 tenant_scope；其余相应字段为 None。"""

    kind: PrincipalKind
    user: User | None
    is_platform_admin: bool
    tenant_scope: str | None = None


def hash_password(plain: str) -> str:
    """bcrypt 哈希。直接用 bcrypt 库（passlib 1.7.4 与 bcrypt>=4 不兼容）。

    bcrypt 限制密码 ≤72 字节，超长在此截断（与 passlib 旧行为一致）。
    """
    return bcrypt.hashpw(plain.encode("utf-8")[:72], bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """恒定时间校验（bcrypt.checkpw 内部恒定时间）。异常返回 False。"""
    try:
        return bcrypt.checkpw(plain.encode("utf-8")[:72], hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _match_key(provided: str, candidates: set[str]) -> bool:
    """恒定时间匹配，防时序攻击。"""
    return any(hmac.compare_digest(k, provided) for k in candidates)


def _get_header(headers: dict, name: str) -> str:
    """大小写不敏感取 header（测试可能传 Title-Case，运行时统一小写）。"""
    if name in headers:
        return headers[name]
    lower = name.lower()
    for k, v in headers.items():
        if isinstance(k, str) and k.lower() == lower:
            return v
    return ""


def resolve_principal(headers: dict, store, settings) -> Principal:
    """从请求头同步解析 Principal（纯函数，便于单测）。

    headers: 小写键的请求头 dict（如 {"x-api-key": "...", "authorization": "Bearer ..."}）。
    仅在 InMemoryStore 上有效（直接读其内部字典 _sessions / _users）。

    ⚠️ 分支结构与 ``resolve_principal_async`` 逐字对齐（开发模式 / admin_key / api_key /
    Bearer / fallback 五段），仅 session/user 取数方式不同。任何分支改动必须同步更新另一版，
    否则两路径行为分叉——``tests/test_auth_core.py`` 的等价测试是回归网。
    """
    api_keys_set = settings.api_keys_set
    admin_keys_set = settings.admin_api_keys_set

    # 开发模式：两类 key 都没配 -> 默认放行（平台超管，便于本地起服务）。
    # 但仍尝试解析 Bearer token：让 /auth/me 等需 user 的端点在开发模式下可用；
    # 无有效 token 才回退 anonymous_dev（user=None，/auth/me 仍 401）。
    if not api_keys_set and not admin_keys_set:
        auth = _get_header(headers, "authorization")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            session = _sync_get_session(store, token)
            if session is not None and _aware_utc(session.expires_at) > utc_now():
                user = _sync_get_user(store, session.user_id)
                if user is not None and user.status == UserStatus.ACTIVE:
                    return Principal(
                        kind="user_session",
                        user=user,
                        is_platform_admin=user.is_platform_admin,
                    )
        return Principal(kind="anonymous_dev", user=None, is_platform_admin=True)

    api_key = _get_header(headers, "x-api-key")

    # 管理 key（不绑租户，等价超管）
    if admin_keys_set and api_key and _match_key(api_key, admin_keys_set):
        return Principal(kind="admin_key", user=None, is_platform_admin=True)

    # 租户级 key
    if api_keys_set and api_key:
        key_map = settings.parse_api_keys()
        matched = next((k for k in key_map if hmac.compare_digest(k, api_key)), None)
        if matched is not None:
            return Principal(
                kind="api_key",
                user=None,
                is_platform_admin=False,
                tenant_scope=key_map[matched],
            )

    # Bearer token（用户 session）
    auth = _get_header(headers, "authorization")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        session = _sync_get_session(store, token)
        if session is not None and _aware_utc(session.expires_at) > utc_now():
            user = _sync_get_user(store, session.user_id)
            if user is not None and user.status == UserStatus.ACTIVE:
                return Principal(
                    kind="user_session",
                    user=user,
                    is_platform_admin=user.is_platform_admin,
                )

    # 认证已开启但无有效凭证：返回未认证主体（依赖层决定 401/403）
    return Principal(kind="anonymous_dev", user=None, is_platform_admin=False)


def _sync_get_session(store, token: str):
    """同步读 InMemoryStore 的 session 字典；其它后端返回 None（用 async 版）。"""
    getter = getattr(store, "_sessions", None)
    if isinstance(getter, dict):
        return getter.get(token)
    return None


def _sync_get_user(store, user_id: str):
    """同步读 InMemoryStore 的 user 字典；其它后端返回 None（用 async 版）。"""
    getter = getattr(store, "_users", None)
    if isinstance(getter, dict):
        return getter.get(user_id)
    return None


async def resolve_principal_async(headers: dict, store, settings) -> Principal:
    """中间件实际入口：async 版本，走 store 的异步查询（覆盖 SQLite/postgres 等真实后端）。

    ⚠️ 分支结构与同步版 ``resolve_principal`` 逐字对齐（见该函数 docstring 的同步约束）；
    改动任一分支必须同步另一版，``tests/test_auth_core.py`` 的等价测试兜底。
    """
    api_keys_set = settings.api_keys_set
    admin_keys_set = settings.admin_api_keys_set

    # 开发模式：两类 key 都没配 -> 默认放行（平台超管，便于本地起服务）。
    # 但仍尝试解析 Bearer token：让 /auth/me 等需 user 的端点在开发模式下可用；
    # 无有效 token 才回退 anonymous_dev（user=None，/auth/me 仍 401）。
    if not api_keys_set and not admin_keys_set:
        auth = _get_header(headers, "authorization")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            session = await store.get_session(token)
            if session is not None and _aware_utc(session.expires_at) > utc_now():
                user = await store.get_user(session.user_id)
                if user is not None and user.status == UserStatus.ACTIVE:
                    return Principal(
                        kind="user_session",
                        user=user,
                        is_platform_admin=user.is_platform_admin,
                    )
        return Principal(kind="anonymous_dev", user=None, is_platform_admin=True)

    api_key = _get_header(headers, "x-api-key")
    if admin_keys_set and api_key and _match_key(api_key, admin_keys_set):
        return Principal(kind="admin_key", user=None, is_platform_admin=True)

    if api_keys_set and api_key:
        key_map = settings.parse_api_keys()
        matched = next((k for k in key_map if hmac.compare_digest(k, api_key)), None)
        if matched is not None:
            return Principal(
                kind="api_key",
                user=None,
                is_platform_admin=False,
                tenant_scope=key_map[matched],
            )

    auth = _get_header(headers, "authorization")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        session = await store.get_session(token)
        if session is not None and _aware_utc(session.expires_at) > utc_now():
            user = await store.get_user(session.user_id)
            if user is not None and user.status == UserStatus.ACTIVE:
                return Principal(
                    kind="user_session",
                    user=user,
                    is_platform_admin=user.is_platform_admin,
                )

    return Principal(kind="anonymous_dev", user=None, is_platform_admin=False)
