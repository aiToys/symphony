"""Skill 支持：代码内置 skill 注册与加载。"""

from symphony.core.skills.base import Skill
from symphony.core.skills.registry import BUILTIN_SKILLS, register_builtin_skills

skill = Skill  # 装饰器别名

__all__ = ["Skill", "skill", "register_builtin_skills", "BUILTIN_SKILLS"]
