"""Skill 运行时加载、合并与工具 namespace 映射。"""

from typing import Any

from langchain_core.tools import BaseTool

from symphony.core.skills import BUILTIN_SKILLS
from symphony.core.tools import get_tools
from symphony.models.agent import AgentConfig
from symphony.models.skill import SkillConfig
from symphony.store.base import Store


async def load_skills_for_agent(agent: AgentConfig, store: Store) -> list[SkillConfig]:
    """根据 agent.skill_ids 加载所有 skill（动态 + 代码内置）。"""
    skills: list[SkillConfig] = []
    for sid in agent.skill_ids:
        skill = await store.get_skill(agent.tenant_id, sid)
        if skill is None:
            skill = BUILTIN_SKILLS.get(sid)
        if skill is not None:
            skills.append(skill)
    return skills


def merge_skills(skills: list[SkillConfig]) -> SkillConfig:
    """合并多个 skill：按 priority 排序，合并 prompt/params/tools。"""
    sorted_skills = sorted(skills, key=lambda s: (s.priority, s.created_at))
    tools: list[str] = []
    prompt_parts: list[str] = []
    params: dict[str, Any] = {}
    for s in sorted_skills:
        tools.extend(s.tools or [])
        if s.prompt_fragment:
            prompt_parts.append(s.prompt_fragment)
        params.update(s.params or {})
    return SkillConfig(
        tenant_id="",
        name="__merged__",
        namespace="__merged__",
        tools=list(dict.fromkeys(tools)),  # 去重并保持顺序
        prompt_fragment="\n\n".join(prompt_parts),
        params=params,
    )


def _rename_tool(tool: BaseTool, namespace: str) -> BaseTool:
    """给工具名加上 namespace 前缀，避免冲突。"""
    renamed = tool.model_copy()
    renamed.name = f"{namespace}__{tool.name}"
    return renamed


def namespaced_tools_for_agent(agent: AgentConfig, skills: list[SkillConfig]) -> list[BaseTool]:
    """返回 agent 可用的所有工具（agent 自带 + skill 工具，skill 工具带 namespace）。"""
    tools: list[BaseTool] = []
    # agent 自身工具无 namespace
    tools.extend(get_tools(agent.tools or []))
    # skill 工具有 namespace
    for skill in skills:
        for tool in get_tools(skill.tools or []):
            tools.append(_rename_tool(tool, skill.namespace))
    return tools


def build_system_prompt(agent: AgentConfig, merged_skill: SkillConfig) -> str:
    """合并 agent system_prompt 与 skill prompt_fragment。"""
    parts = [agent.system_prompt]
    if merged_skill.prompt_fragment:
        parts.append(merged_skill.prompt_fragment)
    return "\n\n".join(parts)
