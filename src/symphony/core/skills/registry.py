"""代码内置 skill 注册表。"""

from symphony.core.skills.base import Skill
from symphony.models.skill import SkillConfig

BUILTIN_SKILLS: dict[str, SkillConfig] = {}


def register_builtin_skills() -> None:
    """扫描 builtins 模块并注册所有代码内置 skill。"""
    from symphony.core.skills import builtins as builtins_module

    BUILTIN_SKILLS.clear()
    for attr_name in dir(builtins_module):
        attr = getattr(builtins_module, attr_name)
        if isinstance(attr, type) and issubclass(attr, Skill) and attr is not Skill:
            instance = attr()
            cfg = instance.to_config()
            BUILTIN_SKILLS[cfg.namespace] = cfg
