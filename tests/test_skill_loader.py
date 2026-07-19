from symphony.models.skill import SkillConfig, SkillWorkflow


def test_skill_config_defaults():
    skill = SkillConfig(tenant_id="t1", name="Data Analysis")
    assert skill.namespace == "data_analysis"
    assert skill.priority == 0
    assert skill.tools == []
    assert skill.builtin is False


def test_agent_config_has_skill_ids():
    from symphony.models.agent import AgentConfig

    agent = AgentConfig(tenant_id="t1", name="a", skill_ids=["s1", "s2"])
    assert agent.skill_ids == ["s1", "s2"]
