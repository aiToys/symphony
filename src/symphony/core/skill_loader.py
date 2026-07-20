"""Skill 运行时加载、合并与工具 namespace 映射。"""

from typing import Any
from uuid import uuid4

from langchain_core.tools import BaseTool, tool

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


def _run_id() -> str:
    return uuid4().hex


def workflow_tools_for_skills(
    skill: SkillConfig, store: Store | None, tenant_id: str
) -> list[BaseTool]:
    """为带 workflow 的 skill 生成触发工具。"""
    if skill.workflow is None:
        return []

    wf = skill.workflow
    namespace = skill.namespace

    @tool
    async def _trigger_workflow(input: str) -> str:
        """触发 skill 子工作流。"""
        if store is None:
            return "workflow error: store not available"

        # 延迟导入避免循环依赖
        from symphony.core.orchestration import run_fanout, run_pipeline
        from symphony.core.team import build_team, run_team

        if wf.type == "pipeline":
            configs = []
            for aid in wf.agent_ids or []:
                cfg = await store.get_agent(tenant_id, aid)
                if cfg is None:
                    return f"workflow error: agent {aid} not found"
                configs.append(cfg)
            output, _ = await run_pipeline(configs, input, _run_id(), store)
            return output

        if wf.type == "fanout":
            configs = []
            for aid in wf.agent_ids or []:
                cfg = await store.get_agent(tenant_id, aid)
                if cfg is None:
                    return f"workflow error: agent {aid} not found"
                configs.append(cfg)
            output, _ = await run_fanout(configs, input, _run_id(), store)
            return output

        if wf.type == "team":
            if not wf.supervisor_id or not wf.worker_ids:
                return "workflow error: team workflow requires supervisor_id and worker_ids"
            supervisor = await store.get_agent(tenant_id, wf.supervisor_id)
            if supervisor is None:
                return f"workflow error: supervisor {wf.supervisor_id} not found"
            workers = []
            for wid in wf.worker_ids:
                w = await store.get_agent(tenant_id, wid)
                if w is None:
                    return f"workflow error: worker {wid} not found"
                workers.append(w)
            team = await build_team(supervisor, workers, store)
            output, _ = await run_team(team, input, _run_id())
            return output

        return f"workflow error: unknown workflow type {wf.type}"

    _trigger_workflow.name = f"{namespace}__workflow"
    _trigger_workflow.description = (
        f"Run the {skill.name} workflow ({wf.type}). Input: a task description."
    )
    return [_trigger_workflow]
