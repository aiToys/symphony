"""代码内置 skill 基类。"""

from typing import Any

from symphony.models.skill import SkillConfig, SkillWorkflow
from symphony.utils import BUILTIN_TENANT, slugify


class Skill:
    """代码内置 skill 基类。

    子类通过类属性定义 skill 元数据：
        class MySkill(Skill):
            name = "My Skill"
            tools = ["calculator"]
            prompt_fragment = "..."
    """

    name: str = ""
    namespace: str = ""
    description: str = ""
    priority: int = 0
    tools: list[str] | None = None
    prompt_fragment: str = ""
    params: dict[str, Any] | None = None
    workflow: SkillWorkflow | None = None

    def __init__(self) -> None:
        """子类通常无需重写；类属性即配置。"""

    def to_config(self) -> SkillConfig:
        namespace = self.namespace or slugify(self.name)
        return SkillConfig(
            id=namespace,
            tenant_id=BUILTIN_TENANT,
            name=self.name,
            description=self.description,
            namespace=namespace,
            priority=self.priority,
            tools=self.tools or [],
            prompt_fragment=self.prompt_fragment,
            params=self.params or {},
            workflow=self.workflow,
            builtin=True,
            source=self.__class__.__module__,
        )
