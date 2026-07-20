"""Skill 加载、合并与 namespace 映射测试。"""

from symphony.core.skill_loader import (
    build_system_prompt,
    load_skills_for_agent,
    merge_skills,
    namespaced_tools_for_agent,
)
from symphony.models.agent import AgentConfig
from symphony.models.skill import SkillConfig
from symphony.store.base import InMemoryStore


def test_skill_config_defaults():
    skill = SkillConfig(tenant_id="t1", name="Data Analysis")
    assert skill.namespace == "data_analysis"
    assert skill.priority == 0
    assert skill.tools == []
    assert skill.builtin is False


def test_agent_config_has_skill_ids():
    agent = AgentConfig(tenant_id="t1", name="a", skill_ids=["s1", "s2"])
    assert agent.skill_ids == ["s1", "s2"]


def test_merge_skills_prompt_and_params():
    s1 = SkillConfig(
        tenant_id="t1",
        name="A",
        priority=0,
        prompt_fragment="A prompt.",
        params={"lang": "en"},
    )
    s2 = SkillConfig(
        tenant_id="t1",
        name="B",
        priority=1,
        prompt_fragment="B prompt.",
        params={"lang": "zh", "mode": "strict"},
    )
    merged = merge_skills([s1, s2])
    assert "A prompt." in merged.prompt_fragment
    assert "B prompt." in merged.prompt_fragment
    assert merged.params["lang"] == "zh"  # 高优先级覆盖
    assert merged.params["mode"] == "strict"


def test_namespace_tool_mapping():
    agent = AgentConfig(tenant_id="t1", name="a", tools=["echo"])
    skill = SkillConfig(
        tenant_id="t1", name="My Skill", namespace="my_skill", tools=["calculator"]
    )
    tools = namespaced_tools_for_agent(agent, [skill])
    names = [t.name for t in tools]
    assert "echo" in names
    assert "my_skill__calculator" in names


def test_build_system_prompt():
    agent = AgentConfig(tenant_id="t1", name="a", system_prompt="You are a helper.")
    merged = SkillConfig(
        tenant_id="t1", name="M", prompt_fragment="Use tools when needed."
    )
    prompt = build_system_prompt(agent, merged)
    assert "You are a helper." in prompt
    assert "Use tools when needed." in prompt


async def test_load_skills_for_agent():
    store = InMemoryStore()
    skill = SkillConfig(tenant_id="t1", name="Loaded", tools=["echo"])
    await store.save_skill(skill)

    agent = AgentConfig(tenant_id="t1", name="a", skill_ids=[skill.id])
    loaded = await load_skills_for_agent(agent, store)
    assert len(loaded) == 1
    assert loaded[0].name == "Loaded"


def test_multiple_skills_namespace_isolation():
    """两个 skill 同名工具应映射到不同 namespace。"""
    s1 = SkillConfig(tenant_id="t1", name="Web", namespace="web", tools=["echo"])
    s2 = SkillConfig(tenant_id="t1", name="DB", namespace="db", tools=["echo"])
    agent = AgentConfig(tenant_id="t1", name="a")
    tools = namespaced_tools_for_agent(agent, [s1, s2])
    names = [t.name for t in tools]
    assert "web__echo" in names
    assert "db__echo" in names


def test_workflow_tool_generation():
    from symphony.core.skill_loader import workflow_tools_for_skills
    from symphony.models.skill import SkillWorkflow

    skill = SkillConfig(
        tenant_id="t1",
        name="Pipeline Skill",
        namespace="pipeline_skill",
        workflow=SkillWorkflow(type="pipeline", agent_ids=["a1", "a2"]),
    )
    tools = workflow_tools_for_skills(skill, None, "t1")
    assert len(tools) == 1
    assert tools[0].name == "pipeline_skill__workflow"
