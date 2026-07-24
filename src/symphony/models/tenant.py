"""领域模型：租户（顶层治理实体）。

与其它带 tenant_id 的模型不同：Tenant 本身就是被行级隔离的主体，用自身 id
标识，故 Store 的 ``get_tenant(id)`` 不带额外 tenant_id 隔离参数（见 store.base）。
"""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from symphony.utils import utc_now, uuid_hex


class TenantStatus(StrEnum):
    """租户状态：active 正常 / disabled 软删除（准入拒绝其请求）。"""

    ACTIVE = "active"
    DISABLED = "disabled"


class Tenant(BaseModel):
    """租户实体（SaaS 化 L1：最小治理——存在性 + 启停）。"""

    id: str = Field(default_factory=uuid_hex)
    name: str
    status: TenantStatus = TenantStatus.ACTIVE
    created_at: datetime = Field(default_factory=utc_now)
