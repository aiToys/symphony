"""领域模型：登录会话（opaque token，顶层实体，可即时吊销）。"""

import secrets
from datetime import datetime

from pydantic import BaseModel, Field

from symphony.utils import utc_now


class Session(BaseModel):
    """登录 session：token 为主键，存 store，过期/登出/禁用即失效。"""

    token: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    user_id: str
    expires_at: datetime
    created_at: datetime = Field(default_factory=utc_now)
