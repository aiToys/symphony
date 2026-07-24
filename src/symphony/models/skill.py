from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from symphony.utils import slugify, utc_now, uuid_hex


class SkillWorkflow(BaseModel):
    """Skill 可选子工作流配置。"""

    type: Literal["pipeline", "fanout", "team"]
    agent_ids: list[str] | None = None
    supervisor_id: str | None = None
    worker_ids: list[str] | None = None


class SkillConfig(BaseModel):
    """Skill 配置：工具、prompt、参数、工作流的统一抽象。"""

    id: str = Field(default_factory=uuid_hex)
    tenant_id: str
    name: str
    description: str = ""
    namespace: str = ""
    priority: int = 0
    tools: list[str] = Field(default_factory=list)
    prompt_fragment: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    workflow: SkillWorkflow | None = None
    builtin: bool = False
    source: str | None = None
    created_at: datetime = Field(default_factory=utc_now)

    def model_post_init(self, __context: Any) -> None:
        if not self.namespace:
            self.namespace = slugify(self.name)
