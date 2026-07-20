"""Skill CRUD 路由。"""

from fastapi import APIRouter, HTTPException, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import CreateSkillRequest, SkillResponse
from symphony.core.skills import BUILTIN_SKILLS
from symphony.models.skill import SkillConfig

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("", response_model=list[SkillResponse])
async def list_skills(tenant: TenantDep, store: StoreDep) -> list[SkillResponse]:
    # 动态 skill（同租户）+ 代码内置 skill（全局可见）
    skills = await store.list_skills(tenant)
    skills.extend(BUILTIN_SKILLS.values())
    return [SkillResponse.from_skill(s) for s in skills]


@router.post("", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
async def create_skill(
    req: CreateSkillRequest, tenant: TenantDep, store: StoreDep
) -> SkillResponse:
    skill = SkillConfig(tenant_id=tenant, **req.model_dump())
    await store.save_skill(skill)
    return SkillResponse.from_skill(skill)


@router.get("/{skill_id}", response_model=SkillResponse)
async def get_skill(skill_id: str, tenant: TenantDep, store: StoreDep) -> SkillResponse:
    skill = await store.get_skill(tenant, skill_id)
    if skill is None:
        skill = BUILTIN_SKILLS.get(skill_id)
    if skill is None:
        raise HTTPException(status_code=404, detail="skill not found")
    return SkillResponse.from_skill(skill)


@router.put("/{skill_id}", response_model=SkillResponse)
async def update_skill(
    skill_id: str, req: CreateSkillRequest, tenant: TenantDep, store: StoreDep
) -> SkillResponse:
    existing = await store.get_skill(tenant, skill_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="skill not found")
    update_data = req.model_dump()
    # namespace 留空时保留原值，避免被清空
    if not update_data.get("namespace"):
        update_data["namespace"] = existing.namespace
    updated = existing.model_copy(update=update_data)
    updated.id = skill_id
    await store.save_skill(updated)
    return SkillResponse.from_skill(updated)


@router.delete("/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(skill_id: str, tenant: TenantDep, store: StoreDep) -> None:
    # 代码内置 skill 不允许删除
    if skill_id in BUILTIN_SKILLS:
        raise HTTPException(status_code=403, detail="cannot delete builtin skill")
    await store.delete_skill(tenant, skill_id)
