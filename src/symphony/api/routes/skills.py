"""Skill CRUD 路由。"""

from fastapi import APIRouter, HTTPException, Query, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import CreateSkillRequest, SkillResponse
from symphony.core.skills import BUILTIN_SKILLS
from symphony.models.skill import SkillConfig

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("", response_model=list[SkillResponse])
async def list_skills(
    tenant: TenantDep,
    store: StoreDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[SkillResponse]:
    # 动态 skill（同租户）+ 代码内置 skill（全局可见）
    # 注意：内置 skill 不参与分页，永远追加在尾部（数量固定，不破坏分页语义）
    skills = await store.list_skills(tenant, limit=limit, offset=offset)
    skills.extend(BUILTIN_SKILLS.values())
    return [SkillResponse.from_skill(s) for s in skills]


@router.post("", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
async def create_skill(
    req: CreateSkillRequest, tenant: TenantDep, store: StoreDep
) -> SkillResponse:
    # exclude_none：id 未提供时不传，由 SkillConfig 用 uuid_hex 自动生成；
    # 提供稳定 id 则支持幂等创建（seed/导入复用同一 id）。
    skill = SkillConfig(tenant_id=tenant, **req.model_dump(exclude_none=True))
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


@router.patch("/{skill_id}", response_model=SkillResponse)
async def update_skill(
    skill_id: str, req: CreateSkillRequest, tenant: TenantDep, store: StoreDep
) -> SkillResponse:
    # 代码内置 skill 禁止修改（与 delete 一致，403 而非 404：明示"禁止"语义）
    if skill_id in BUILTIN_SKILLS:
        raise HTTPException(status_code=403, detail="cannot modify builtin skill")
    existing = await store.get_skill(tenant, skill_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="skill not found")
    # PATCH 语义：仅更新显式提供的字段，未指定字段（workflow/tools/prompt_fragment 等）保留原值，
    # 避免用 model_dump() 含全部默认值覆写导致静默数据丢失
    update_data = req.model_dump(exclude_unset=True)
    update_data.pop("id", None)  # id 不可改（路径参数已固定）
    # namespace 显式留空时保留原值
    if "namespace" in update_data and not update_data["namespace"]:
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
