from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid4().hex


def _to_namespace(name: str) -> str:
    return name.lower().replace(" ", "_").replace("-", "_")


class SkillWorkflow(BaseModel):
    """Skill 可选子工作流配置。"""

    type: str  # pipeline | fanout | team
    agent_ids: list[str] | None = None
    supervisor_id: str | None = None
    worker_ids: list[str] | None = None


class SkillConfig(BaseModel):
    """Skill 配置：工具、prompt、参数、工作流的统一抽象。"""

    id: str = Field(default_factory=_uuid)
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
    created_at: datetime = Field(default_factory=_now)

    def model_post_init(self, __context: Any) -> None:
        if not self.namespace:
            self.namespace = _to_namespace(self.name)
