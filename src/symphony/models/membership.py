"""领域模型：成员关系（user × tenant 关联，带角色）。"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from symphony.utils import utc_now


class Role(StrEnum):
    """租户内角色：owner 管成员 / member 仅用业务数据。"""

    OWNER = "owner"
    MEMBER = "member"


class Membership(BaseModel):
    """user 与 tenant 的归属关系，复合主键 (tenant_id, user_id)。"""

    tenant_id: str
    user_id: str
    role: Role
    created_at: datetime = Field(default_factory=utc_now)
