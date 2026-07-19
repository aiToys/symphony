"""Skill API 与内置 skill 测试。"""

from symphony.core.skills import BUILTIN_SKILLS, register_builtin_skills


def test_builtin_skills_registered():
    register_builtin_skills()
    assert "data_analysis" in BUILTIN_SKILLS
    skill = BUILTIN_SKILLS["data_analysis"]
    assert skill.builtin is True
    assert skill.tenant_id == "_builtin"
    assert "calculator" in skill.tools
