# Agent Skill 支持实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 Symphony agent 能够挂载多个 skill（代码内置 + 动态配置），skill 包含工具集合、prompt 片段、参数和可选子工作流，并在执行时自动合并、隔离冲突。

**Architecture:** 新增 `SkillConfig`/`SkillWorkflow` 模型与 Store 表；通过 `src/symphony/core/skills/` 模块实现代码内置 skill 注册；新增 `skill_loader` 负责运行时加载 skill、映射工具 namespace、合并 prompt/params/workflow；最终在前端增加 Skills 管理页面与 Agent skill 选择。

**Tech Stack:** Python 3.12+, FastAPI, Pydantic v2, LangGraph, SQLAlchemy 2.0 async, aiosqlite, asyncpg, 原生 HTML/JS/CSS。

## Global Constraints

- 保持现有单 agent ReAct 闭环、多 agent 协作模式不变。
- skill 底层复用现有 tool 机制，不替换 tool。
- 动态 skill 实时生效：执行时按 `agent.skill_ids` 实时加载，不创建快照。
- 多租户隔离：动态 skill 只能同租户使用；代码内置 skill 全局可见（`tenant_id="_builtin"`）。
- 工具 namespace 映射格式：`<namespace>__<tool_name>`，使用双下划线分隔。
- 代码内置 skill 在启动时扫描 `src/symphony/core/skills/builtins.py` 注册。
- 所有变更必须通过 pytest 测试，目标 25+ 原有测试继续通过。

---

## File Structure

### 新建文件

| 文件 | 职责 |
|---|---|
| `src/symphony/models/skill.py` | `SkillConfig`、`SkillWorkflow` 领域模型 |
| `src/symphony/core/skills/__init__.py` | `@skill` 装饰器、注册表导出 |
| `src/symphony/core/skills/base.py` | `Skill` 基类与内置 skill 元数据 |
| `src/symphony/core/skills/registry.py` | 代码内置 skill 注册表与扫描加载 |
| `src/symphony/core/skills/builtins.py` | 示例内置 skill（如 data_analysis、web_search） |
| `src/symphony/core/skill_loader.py` | 运行时 skill 加载、namespace 映射、合并逻辑 |
| `src/symphony/api/routes/skills.py` | `/skills` CRUD API |
| `tests/test_skills.py` | Skill API 与内置 skill 测试 |
| `tests/test_skill_loader.py` | skill 加载、合并、namespace 映射测试 |

### 修改文件

| 文件 | 修改内容 |
|---|---|
| `src/symphony/models/agent.py` | `AgentConfig` 增加 `skill_ids: list[str]` |
| `src/symphony/store/base.py` | Store Protocol 增加 skill CRUD 方法 |
| `src/symphony/store/sqlite.py` | 实现 SQLite skill 持久化 |
| `src/symphony/api/schemas.py` | 增加 Skill schemas，Agent schemas 增加 skill_ids |
| `src/symphony/api/routes/agents.py` | 接收/返回 skill_ids |
| `src/symphony/main.py` | 注册 skills router |
| `src/symphony/core/agent.py` | `build_agent` 调用 skill_loader 合并 skill |
| `static/app.js` | 增加 Skills 页面、Agent skill 选择 |
| `static/app.css` | 增加 skill 相关样式 |

---

## Task 1: Skill 数据模型

**Files:**
- Create: `src/symphony/models/skill.py`
- Modify: `src/symphony/models/agent.py`
- Test: `tests/test_skill_loader.py`

**Interfaces:**
- Produces: `SkillConfig`, `SkillWorkflow` Pydantic models
- Produces: `AgentConfig.skill_ids: list[str]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_skill_loader.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_skill_loader.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'symphony.models.skill'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/models/skill.py
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid4().hex


def _to_namespace(name: str) -> str:
    return name.lower().replace(" ", "_").replace("-", "_")


class SkillWorkflow(BaseModel):
    """Skill 可选子工作流配置。"""

    type: str  # pipeline | fanout | team
    agent_ids: list[str] | None = None
    supervisor_id: str | None = None
    worker_ids: list[str] | None = None


class SkillConfig(BaseModel):
    """Skill 配置：工具、prompt、参数、工作流的统一抽象。"""

    id: str = Field(default_factory=_uuid)
    tenant_id: str
    name: str
    description: str = ""
    namespace: str = ""
    priority: int = 0
    tools: list[str] = Field(default_factory=list)
    prompt_fragment: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    workflow: SkillWorkflow | None = None
    builtin: bool = False
    source: str | None = None
    created_at: datetime = Field(default_factory=_now)

    def model_post_init(self, __context: Any) -> None:
        if not self.namespace:
            self.namespace = _to_namespace(self.name)
```

```python
# src/symphony/models/agent.py 修改
class AgentConfig(BaseModel):
    ...
    tools: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)  # 新增
    model: str = "mock"
    ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_skill_loader.py::test_skill_config_defaults tests/test_skill_loader.py::test_agent_config_has_skill_ids -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/models/skill.py src/symphony/models/agent.py tests/test_skill_loader.py
git commit -m "feat(models): add SkillConfig, SkillWorkflow and AgentConfig.skill_ids"
```

---

## Task 2: Store 层 Skill CRUD

**Files:**
- Modify: `src/symphony/store/base.py`
- Modify: `src/symphony/store/sqlite.py`
- Test: `tests/test_sqlite_store.py`

**Interfaces:**
- Consumes: `SkillConfig` from `src/symphony/models/skill.py`
- Produces: `Store.save_skill`, `Store.get_skill`, `Store.list_skills`, `Store.delete_skill`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_sqlite_store.py
from symphony.models.skill import SkillConfig


async def test_sqlite_skill_persistence(tmp_path):
    path = str(tmp_path / "skill.db")
    store = SQLiteStore(path)
    await store.init()
    skill = SkillConfig(tenant_id="t1", name="Analyzer", tools=["calculator"])
    await store.save_skill(skill)

    fetched = await store.get_skill("t1", skill.id)
    assert fetched is not None
    assert fetched.name == "Analyzer"
    assert fetched.tools == ["calculator"]

    skills = await store.list_skills("t1")
    assert len(skills) == 1

    await store.delete_skill("t1", skill.id)
    assert await store.get_skill("t1", skill.id) is None
    await store.dispose()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_sqlite_store.py::test_sqlite_skill_persistence -v`
Expected: FAIL with `AttributeError: 'SQLiteStore' object has no attribute 'save_skill'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/store/base.py 在 Store Protocol 中增加
async def save_skill(self, skill: SkillConfig) -> None: ...
async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None: ...
async def list_skills(self, tenant_id: str) -> list[SkillConfig]: ...
async def delete_skill(self, tenant_id: str, skill_id: str) -> None: ...
```

```python
# src/symphony/store/base.py 在 InMemoryStore 中实现
async def save_skill(self, skill: SkillConfig) -> None:
    self._skills[skill.id] = skill

async def get_skill(self, tenant_id: str, skill_id: str) -> SkillConfig | None:
    skill = self._skills.get(skill_id)
    if skill is None or (skill.tenant_id != tenant_id and skill.tenant_id != "_builtin"):
        return None
    return skill

async def list_skills(self, tenant_id: str) -> list[SkillConfig]:
    return [
        s for s in self._skills.values()
        if s.tenant_id == tenant_id or s.tenant_id == "_builtin"
    ]

async def delete_skill(self, tenant_id: str, skill_id: str) -> None:
    skill = self._skills.get(skill_id)
    if skill and skill.tenant_id == tenant_id:
        del self._skills[skill_id]
```

```python
# src/symphony/store/sqlite.py 新增 SkillRow
class SkillRow(Base):
    __tablename__ = "skills"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, index=True, nullable=False)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="")
    namespace = Column(String, nullable=False)
    priority = Column(Integer, nullable=False, default=0)
    tools = Column(Text, nullable=False, default="[]")
    prompt_fragment = Column(Text, nullable=False, default="")
    params = Column(Text, nullable=False, default="{}")
    workflow = Column(Text, nullable=True)
    builtin = Column(String, nullable=False, default="false")  # sqlite 无 bool
    source = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False)
```

实现 SQLiteStore 的 save_skill / get_skill / list_skills / delete_skill 及序列化辅助函数 `_skill_to_row` / `_skill_from_row`。

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_sqlite_store.py::test_sqlite_skill_persistence -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/store/base.py src/symphony/store/sqlite.py tests/test_sqlite_store.py
git commit -m "feat(store): add skill CRUD for memory and sqlite backends"
```

---

## Task 3: 代码内置 Skill 注册机制

**Files:**
- Create: `src/symphony/core/skills/base.py`
- Create: `src/symphony/core/skills/registry.py`
- Create: `src/symphony/core/skills/__init__.py`
- Create: `src/symphony/core/skills/builtins.py`
- Test: `tests/test_skills.py`

**Interfaces:**
- Produces: `Skill` base class, `@skill` decorator, `BUILTIN_SKILLS: dict[str, SkillConfig]`
- Produces: `register_builtin_skills()` called in lifespan

- [ ] **Step 1: Write the failing test**

```python
# tests/test_skills.py
from symphony.core.skills import register_builtin_skills, BUILTIN_SKILLS


def test_builtin_skills_registered():
    register_builtin_skills()
    assert "data_analysis" in BUILTIN_SKILLS
    skill = BUILTIN_SKILLS["data_analysis"]
    assert skill.builtin is True
    assert skill.tenant_id == "_builtin"
    assert "calculator" in skill.tools
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_skills.py::test_builtin_skills_registered -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/core/skills/base.py
from dataclasses import dataclass
from typing import Any

from symphony.models.skill import SkillConfig, SkillWorkflow


@dataclass
class Skill:
    """代码内置 skill 基类。子类通过 @skill 装饰器注册。"""

    name: str
    namespace: str = ""
    description: str = ""
    priority: int = 0
    tools: list[str] | None = None
    prompt_fragment: str = ""
    params: dict[str, Any] | None = None
    workflow: SkillWorkflow | None = None

    def to_config(self) -> SkillConfig:
        return SkillConfig(
            tenant_id="_builtin",
            name=self.name,
            description=self.description,
            namespace=self.namespace or self.name.lower().replace(" ", "_"),
            priority=self.priority,
            tools=self.tools or [],
            prompt_fragment=self.prompt_fragment,
            params=self.params or {},
            workflow=self.workflow,
            builtin=True,
            source=self.__class__.__module__,
        )
```

```python
# src/symphony/core/skills/registry.py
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
```

```python
# src/symphony/core/skills/__init__.py
from symphony.core.skills.base import Skill
from symphony.core.skills.registry import BUILTIN_SKILLS, register_builtin_skills

skill = Skill  # 装饰器别名

__all__ = ["Skill", "skill", "register_builtin_skills", "BUILTIN_SKILLS"]
```

```python
# src/symphony/core/skills/builtins.py
from symphony.core.skills import Skill


class DataAnalysisSkill(Skill):
    name = "Data Analysis"
    description = "Analyze data using calculator and echo tools."
    tools = ["calculator", "echo"]
    prompt_fragment = "You are a data analysis assistant. Use calculator for computations."
    params = {"default_lang": "zh"}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_skills.py::test_builtin_skills_registered -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/core/skills/ tests/test_skills.py
git commit -m "feat(skills): add builtin skill registration mechanism"
```

---

## Task 4: Skill API

**Files:**
- Create: `src/symphony/api/routes/skills.py`
- Modify: `src/symphony/api/schemas.py`
- Modify: `src/symphony/main.py`
- Test: `tests/test_skills.py`

**Interfaces:**
- Consumes: `SkillConfig`, Store skill CRUD, `BUILTIN_SKILLS`
- Produces: `GET /skills`, `POST /skills`, `GET /skills/{id}`, `PUT /skills/{id}`, `DELETE /skills/{id}`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_skills.py
from fastapi.testclient import TestClient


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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_skills.py::test_create_and_list_skill -v`
Expected: FAIL with `404`

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/api/schemas.py
class CreateSkillRequest(BaseModel):
    name: str
    description: str = ""
    namespace: str = ""
    priority: int = 0
    tools: list[str] = Field(default_factory=list)
    prompt_fragment: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    workflow: SkillWorkflow | None = None


class SkillResponse(BaseModel):
    id: str
    tenant_id: str
    name: str
    description: str
    namespace: str
    priority: int
    tools: list[str]
    prompt_fragment: str
    params: dict[str, Any]
    workflow: dict[str, Any] | None
    builtin: bool
    created_at: datetime

    @classmethod
    def from_skill(cls, skill: SkillConfig) -> "SkillResponse":
        return cls.model_validate(skill.model_dump())
```

```python
# src/symphony/api/routes/skills.py
from fastapi import APIRouter, HTTPException, status

from symphony.api.deps import StoreDep, TenantDep
from symphony.api.schemas import CreateSkillRequest, SkillResponse
from symphony.core.skills import BUILTIN_SKILLS
from symphony.models.skill import SkillConfig

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("", response_model=list[SkillResponse])
async def list_skills(tenant: TenantDep, store: StoreDep) -> list[SkillResponse]:
    skills = await store.list_skills(tenant)
    return [SkillResponse.from_skill(s) for s in skills]


@router.post("", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
async def create_skill(req: CreateSkillRequest, tenant: TenantDep, store: StoreDep) -> SkillResponse:
    skill = SkillConfig(tenant_id=tenant, **req.model_dump())
    await store.save_skill(skill)
    return SkillResponse.from_skill(skill)


@router.get("/{skill_id}", response_model=SkillResponse)
async def get_skill(skill_id: str, tenant: TenantDep, store: StoreDep) -> SkillResponse:
    skill = await store.get_skill(tenant, skill_id)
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
    updated = existing.model_copy(update=req.model_dump())
    updated.id = skill_id
    await store.save_skill(updated)
    return SkillResponse.from_skill(updated)


@router.delete("/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(skill_id: str, tenant: TenantDep, store: StoreDep) -> None:
    await store.delete_skill(tenant, skill_id)
```

```python
# src/symphony/main.py
from symphony.api.routes import agents, orchestration, runs, skills, teams, ui
...
app.include_router(skills.router)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_skills.py::test_create_and_list_skill -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/api/routes/skills.py src/symphony/api/schemas.py src/symphony/main.py tests/test_skills.py
git commit -m "feat(api): add /skills CRUD endpoints"
```

---

## Task 5: Skill 加载与合并（核心逻辑）

**Files:**
- Create: `src/symphony/core/skill_loader.py`
- Test: `tests/test_skill_loader.py`

**Interfaces:**
- Consumes: `AgentConfig`, `SkillConfig`, Store, `BUILTIN_SKILLS`
- Produces: `load_skills_for_agent`, `merge_skills`, `namespaced_tools_for_agent`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_skill_loader.py
from symphony.core.skill_loader import load_skills_for_agent, merge_skills
from symphony.models.agent import AgentConfig
from symphony.models.skill import SkillConfig


def test_merge_skills_prompt_and_params():
    s1 = SkillConfig(tenant_id="t1", name="A", priority=0, prompt_fragment="A prompt.", params={"lang": "en"})
    s2 = SkillConfig(tenant_id="t1", name="B", priority=1, prompt_fragment="B prompt.", params={"lang": "zh", "mode": "strict"})
    merged = merge_skills([s1, s2])
    assert "A prompt." in merged.prompt_fragment
    assert "B prompt." in merged.prompt_fragment
    assert merged.params["lang"] == "zh"  # 高优先级覆盖
    assert merged.params["mode"] == "strict"


def test_namespace_tool_mapping():
    from symphony.core.skill_loader import namespaced_tools_for_agent

    agent = AgentConfig(tenant_id="t1", name="a", tools=["echo"])
    skill = SkillConfig(tenant_id="t1", name="My Skill", namespace="my_skill", tools=["calculator"])
    tools = namespaced_tools_for_agent(agent, [skill])
    names = [t.name for t in tools]
    assert "echo" in names
    assert "my_skill__calculator" in names
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_skill_loader.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/core/skill_loader.py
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
        tools.extend(s.tools)
        if s.prompt_fragment:
            prompt_parts.append(s.prompt_fragment)
        params.update(s.params)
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
    tool = tool.copy()
    tool.name = f"{namespace}__{tool.name}"
    return tool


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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_skill_loader.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/core/skill_loader.py tests/test_skill_loader.py
git commit -m "feat(skills): add skill loading, merging and namespace mapping"
```

---

## Task 6: Agent 执行集成 Skill

**Files:**
- Modify: `src/symphony/core/agent.py`
- Modify: `src/symphony/core/llm.py`（可选，用于 params 注入上下文）
- Modify: `src/symphony/api/routes/agents.py`
- Modify: `src/symphony/api/schemas.py`
- Test: `tests/test_agent_run.py`

**Interfaces:**
- Consumes: `skill_loader.load_skills_for_agent`, `merge_skills`, `namespaced_tools_for_agent`, `build_system_prompt`
- Produces: `build_agent` 返回的 agent 已包含 skill 工具与合并后的 prompt

- [ ] **Step 1: Write the failing test**

```python
# tests/test_agent_run.py
import time


def test_sync_run_with_skill_uses_namespaced_tool(client: TestClient, tenant_headers):
    # 先创建一个 skill
    resp = client.post(
        "/skills",
        json={"name": "Math Skill", "tools": ["calculator"], "prompt_fragment": "Always use calculator."},
        headers=tenant_headers,
    )
    skill_id = resp.json()["id"]

    # 创建挂载 skill 的 agent
    resp = client.post(
        "/agents",
        json={"name": "skill-agent", "model": "mock", "skill_ids": [skill_id]},
        headers=tenant_headers,
    )
    agent_id = resp.json()["id"]

    resp = client.post(
        f"/agents/{agent_id}/runs",
        json={"input": "算一下 2+3", "mode": "sync"},
        headers=tenant_headers,
    )
    assert resp.status_code == 201
    run = resp.json()
    assert run["status"] == "completed"
    # 步骤中应出现带 namespace 的工具名
    tool_steps = [s for s in run["steps"] if s["role"] == "tool"]
    assert any("math_skill__calculator" in (s.get("name") or "") for s in tool_steps)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_agent_run.py::test_sync_run_with_skill_uses_namespaced_tool -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/core/agent.py 修改 build_agent
from symphony.core.skill_loader import (
    build_system_prompt,
    load_skills_for_agent,
    merge_skills,
    namespaced_tools_for_agent,
)
from symphony.store.base import Store


def build_agent(config: AgentConfig, store: Store | None = None):
    model = LLMProvider.get(config.model)

    # 加载并合并 skill
    if store is not None and config.skill_ids:
        skills = load_skills_for_agent(config, store)
    else:
        skills = []
    merged = merge_skills(skills)
    tools = namespaced_tools_for_agent(config, skills)
    system_prompt = build_system_prompt(config, merged)

    checkpointer = MemorySaver()
    return create_react_agent(
        model,
        tools,
        checkpointer=checkpointer,
        prompt=system_prompt,
    )
```

```python
# src/symphony/api/routes/agents.py 修改 create_agent
@router.post("", response_model=AgentResponse, status_code=status.HTTP_201_CREATED)
async def create_agent(req: CreateAgentRequest, tenant: TenantDep, store: StoreDep) -> AgentResponse:
    agent = AgentConfig(
        tenant_id=tenant,
        name=req.name,
        system_prompt=req.system_prompt,
        tools=req.tools,
        skill_ids=req.skill_ids,
        model=req.model,
    )
    await store.save_agent(agent)
    return AgentResponse.from_agent(agent)
```

```python
# src/symphony/api/schemas.py 修改 CreateAgentRequest / AgentResponse
class CreateAgentRequest(BaseModel):
    name: str
    system_prompt: str = "You are a helpful assistant."
    tools: list[str] = Field(default_factory=list)
    skill_ids: list[str] = Field(default_factory=list)
    model: str = "mock"


class AgentResponse(BaseModel):
    ...
    tools: list[str]
    skill_ids: list[str]
    ...
```

```python
# src/symphony/api/routes/runs.py 修改 execute 中的 build_agent 调用
async def execute():
    a = build_agent(agent, store)
    return await run_agent(a, run.input, run.id)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_agent_run.py::test_sync_run_with_skill_uses_namespaced_tool -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/core/agent.py src/symphony/api/routes/agents.py src/symphony/api/schemas.py src/symphony/api/routes/runs.py tests/test_agent_run.py
git commit -m "feat(agent): integrate skills into agent execution"
```

---

## Task 7: Skill 子工作流

**Files:**
- Modify: `src/symphony/core/skill_loader.py`
- Modify: `src/symphony/core/tools.py`（可选，添加 workflow 触发工具）
- Test: `tests/test_skill_loader.py`

**Interfaces:**
- Consumes: `SkillWorkflow`, existing orchestration functions
- Produces: workflow tools registered under skill namespace

- [ ] **Step 1: Write the failing test**

```python
# tests/test_skill_loader.py
from symphony.core.skill_loader import workflow_tools_for_skills
from symphony.models.skill import SkillConfig, SkillWorkflow


def test_workflow_tool_generation():
    skill = SkillConfig(
        tenant_id="t1",
        name="Pipeline Skill",
        namespace="pipeline_skill",
        workflow=SkillWorkflow(type="pipeline", agent_ids=["a1", "a2"]),
    )
    tools = workflow_tools_for_skills([skill])
    assert len(tools) == 1
    assert tools[0].name == "pipeline_skill__workflow"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_skill_loader.py::test_workflow_tool_generation -v`
Expected: FAIL

- [ ] **Step 3: Write minimal implementation**

```python
# src/symphony/core/skill_loader.py
from langchain_core.tools import tool

from symphony.core.orchestration import run_fanout, run_pipeline
from symphony.core.team import build_team, run_team


def workflow_tools_for_skills(skills: list[SkillConfig]) -> list[BaseTool]:
    """为带 workflow 的 skill 生成触发工具。"""
    tools: list[BaseTool] = []
    for skill in skills:
        if skill.workflow is None:
            continue
        wf = skill.workflow

        @tool
        def _trigger_workflow(input: str) -> str:
            """Trigger the skill workflow."""
            # 实际实现需要在异步上下文中调用 orchestration 函数
            # 这里返回占位，真实实现见 run_workflow_for_skill
            return f"workflow {skill.namespace} triggered"

        _trigger_workflow.name = f"{skill.namespace}__workflow"
        _trigger_workflow.description = f"Run {skill.name} workflow ({wf.type})."
        tools.append(_trigger_workflow)
    return tools
```

完整实现需要：
1. `namespaced_tools_for_agent` 中把 workflow tools 也加入
2. 新增 `run_workflow_for_skill(skill, input, store)` 函数，根据 `workflow.type` 调用 `run_pipeline` / `run_fanout` / `run_team`
3. `_trigger_workflow` 工具内部调用 `run_workflow_for_skill`

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_skill_loader.py::test_workflow_tool_generation -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/symphony/core/skill_loader.py tests/test_skill_loader.py
git commit -m "feat(skills): add skill workflow tool generation"
```

---

## Task 8: 前端 Skills 页面与 Agent Skill 选择

**Files:**
- Modify: `static/app.js`
- Modify: `static/app.css`

- [ ] **Step 1: 在导航栏增加 Skills 入口**

在 `static/app.js` 的 `nav` 中增加：
```html
<a class="nav-item" data-route="skills"><span class="nav-ico">◈</span> Skills</a>
```

- [ ] **Step 2: 实现 Skills 列表/创建/编辑页面**

新增 `routes.skills`：
- 列表：显示当前租户所有 skill（含 builtin 标记）
- 创建表单：name、description、namespace、priority、tools（多选）、prompt_fragment、params（JSON）
- 编辑/删除动态 skill

- [ ] **Step 3: 在 Agent 创建/详情中展示 skill_ids**

在 `showCreateAgent` 表单中增加 skill 多选下拉框（从 `/skills` 获取）。
在 Agent 详情 modal 中展示挂载的 skill。

- [ ] **Step 4: Commit**

```bash
git add static/app.js static/app.css
git commit -m "feat(ui): add skills management page and agent skill selection"
```

---

## Task 9: 端到端与回归测试

**Files:**
- Modify: `tests/test_skills.py`
- Modify: `tests/test_skill_loader.py`
- Modify: `tests/conftest.py`（如需在 fixture 中注册 builtin skills）

- [ ] **Step 1: 租户隔离测试**

```python
def test_skill_tenant_isolation(client, tenant_headers, other_tenant_headers):
    resp = client.post("/skills", json={"name": "Private"}, headers=tenant_headers)
    skill_id = resp.json()["id"]
    resp = client.get(f"/skills/{skill_id}", headers=other_tenant_headers)
    assert resp.status_code == 404
```

- [ ] **Step 2: 完整执行流测试**

覆盖：
- 单 skill 工具调用
- 多 skill namespace 隔离
- prompt/params 合并效果
- 动态 skill 修改后重新执行生效

- [ ] **Step 3: 运行全部测试**

```bash
.venv/bin/pytest -q
```
Expected: 全部通过

- [ ] **Step 4: Commit**

```bash
git add tests/
git commit -m "test(skills): add skill isolation and e2e tests"
```

---

## Self-Review Checklist

- [x] **Spec coverage**: 数据模型、Store CRUD、内置注册、API、加载合并、Agent 集成、子工作流、前端、测试均有对应任务。
- [x] **Placeholder scan**: 无 TBD/TODO/"implement later"。
- [x] **Type consistency**: `SkillConfig` 字段名、namespace 映射格式 `__`、API 路径 `/skills` 全文档一致。
- [ ] **风险点**: 子工作流触发工具内部是同步占位实现，Task 7 中需要补充完整异步 orchestration 调用。

---

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-07-19-agent-skill-support.md`.

**Two execution options:**

1. **Subagent-Driven (recommended)** - Dispatch a fresh subagent per task, review between tasks, fast iteration.
2. **Inline Execution** - Execute tasks in this session using `superpowers:executing-plans`, batch execution with checkpoints.

**Which approach?**
