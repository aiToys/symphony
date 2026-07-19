"""Skill API 与内置 skill 测试。"""

from fastapi.testclient import TestClient

from symphony.core.skills import BUILTIN_SKILLS, register_builtin_skills


def test_builtin_skills_registered():
    register_builtin_skills()
    assert "data_analysis" in BUILTIN_SKILLS
    skill = BUILTIN_SKILLS["data_analysis"]
    assert skill.builtin is True
    assert skill.tenant_id == "_builtin"
    assert "calculator" in skill.tools


def test_create_and_list_skill(client: TestClient, tenant_headers):
    resp = client.post(
        "/skills",
        json={"name": "My Skill", "tools": ["echo"], "prompt_fragment": "Be helpful."},
        headers=tenant_headers,
    )
    assert resp.status_code == 201, resp.text
    skill_id = resp.json()["id"]

    resp = client.get("/skills", headers=tenant_headers)
    assert resp.status_code == 200
    names = [s["name"] for s in resp.json()]
    assert "My Skill" in names

    resp = client.get(f"/skills/{skill_id}", headers=tenant_headers)
    assert resp.status_code == 200
    assert resp.json()["name"] == "My Skill"


def test_skill_tenant_isolation(client: TestClient, tenant_headers, other_tenant_headers):
    resp = client.post("/skills", json={"name": "Private"}, headers=tenant_headers)
    skill_id = resp.json()["id"]

    resp = client.get(f"/skills/{skill_id}", headers=other_tenant_headers)
    assert resp.status_code == 404
