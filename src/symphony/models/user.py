"""领域模型：用户（顶层全局实体，登录主体）。

与 Tenant 一样是顶层实体——全局唯一（email），用自身 id 标识，
故 Store 的 get_user(id) 不带 tenant_id 隔离参数。
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from symphony.utils import utc_now, uuid_hex


class UserStatus(StrEnum):
    """用户状态：active 可登录 / disabled 登录拒绝、存量 session 清场。"""

    ACTIVE = "active"
    DISABLED = "disabled"


class User(BaseModel):
    """用户实体（SaaS 化 L2：登录主体 + 平台超管标记）。

    email 用 ``str`` 而非 ``EmailStr``：email-validator 2.x 拒绝 ``.local`` 等保留 TLD，
    会阻断 demo/开发用邮箱（如 ``demo@symphony.local``）与 env 首超管 bootstrap；
    API 层请求 schema（CreateUserRequest/LoginRequest）本就用 ``str``，此处保持一致。
    登录靠 email+password，不依赖邮箱投递，格式校验由 API 层按需加。
    """

    id: str = Field(default_factory=uuid_hex)
    email: str
    password_hash: str
    is_platform_admin: bool = False
    status: UserStatus = UserStatus.ACTIVE
    created_at: datetime = Field(default_factory=utc_now)
