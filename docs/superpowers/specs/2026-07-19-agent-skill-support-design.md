# Agent Skill 支持设计

日期：2026-07-19
状态：已批准，待实现

## 背景

Symphony 当前 agent 只能直接绑定工具列表（`tools: list[str]`）。随着平台能力扩展，需要支持"skill"——比单个工具更高层的能力包，包含工具集合、system prompt 片段、预置参数，以及可选的子工作流。

## 目标

- 让 agent 可以挂载一个或多个 skill
- 支持两类 skill：代码内置（复杂/固定能力）和动态配置（用户通过 UI/API 创建）
- 多 skill 挂载时具备冲突处理能力
- skill 修改后对已挂载 agent 实时生效
- 保持现有 API 和单 agent 执行模型兼容

## 非目标

- 不替换现有 tool 机制，skill 底层仍复用 tool
- 不做 skill 市场/发布审核流程
- 不做跨租户 skill 共享（代码内置 skill 除外）

## 核心概念

### Skill 实体

```python
class SkillConfig(BaseModel):
    id: str
    tenant_id: str
    name: str
    description: str = ""
    namespace: str          # 默认 name 的小写下划线形式，用于工具前缀隔离
    priority: int = 0       # prompt/params 合并时的优先级，数字越大越优先
    tools: list[str] = []   # 引用的工具名（来自 TOOL_REGISTRY）
    prompt_fragment: str = ""  # 追加到 agent system_prompt 的片段
    params: dict[str, Any] = Field(default_factory=dict)  # 预置参数
    workflow: SkillWorkflow | None = None  # 可选子工作流
    builtin: bool = False   # True=代码内置，False=用户动态创建
    source: str | None = None  # 代码内置 skill 的模块路径
    created_at: datetime

class SkillWorkflow(BaseModel):
    type: str  # pipeline | fanout | team
    agent_ids: list[str] | None = None
    supervisor_id: str | None = None
    worker_ids: list[str] | None = None
```

### Agent 与 Skill 关系

`AgentConfig` 增加：

```python
skill_ids: list[str] = []
```

一个 agent 可挂载多个 skill。执行时根据 `skill_ids` 实时加载 skill，合并 tools、prompt、params、workflow。

### 代码内置 Skill

通过 Python 代码定义，启动时扫描 `src/symphony/skills/` 目录自动注册。示例：

```python
from symphony.core.skills import Skill, skill

@skill(
    name="Data Analysis",
    namespace="data_analysis",
    tools=["calculator", "echo"],
    prompt_fragment="You are a data analysis assistant...",
    params={"default_lang": "zh"},
)
class DataAnalysisSkill(Skill):
    pass
```

代码内置 skill 全局可见（`tenant_id="_builtin"`），所有租户都能挂载。

### 动态 Skill

通过 API 创建，持久化到 Store，同租户内使用。修改后立即对所有挂载它的 agent 生效。

## 冲突处理

### 命名空间隔离

每个 skill 的 `namespace` 唯一标识其作用域。工具在 agent 执行时被映射为 `<namespace>__<tool_name>`，避免同名工具冲突。

例如：
- skill A namespace=`web`, tools=["search"] → agent 看到 `web__search`
- skill B namespace=`db`, tools=["search"] → agent 看到 `db__search`

### Prompt 拼接

按 `priority` 升序排列 skill，依次将 `prompt_fragment` 追加到 agent system_prompt 后。相同 priority 按创建时间稳定排序。

### 参数合并

按 `priority` 合并 `params`，高优先级覆盖低优先级。最终参数通过 ContextVar 或工具闭包注入到工具执行上下文。

### 子工作流

skill.workflow 定义一个子工作流。执行时作为一个特殊工具暴露给 agent：

- 工具名：`<namespace>__workflow`
- 工具描述：由 skill description + workflow 类型生成
- LLM 调用该工具时，触发对应 pipeline/fan-out/team 执行

## API 变更

新增路由 `/skills`：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/skills` | 列出当前租户 skills（含代码内置） |
| POST | `/skills` | 创建动态 skill |
| GET | `/skills/{id}` | 查询 skill |
| PUT | `/skills/{id}` | 更新动态 skill |
| DELETE | `/skills/{id}` | 删除动态 skill |

`POST /agents` 和 `GET /agents/{id}` 等接口增加 `skill_ids` 字段。

## 执行流程

1. API 收到 run 请求
2. 加载 agent 配置及其 `skill_ids`
3. 从 Store 和 builtin registry 加载 skills
4. 合并：tools（带 namespace 映射）、prompt、params
5. 如果 skill 有 workflow，注册对应的 workflow 工具
6. 构建 LangGraph agent 并执行
7. 步骤中工具名按映射后名称记录，UI 展示时反解为原始名

## 前端变更

- 新增 Skills 管理页面（列表、创建、编辑、删除）
- Agent 创建/详情页增加 skill 多选
- Runs 详情页步骤中显示带 namespace 的工具名

## 测试策略

- Skill CRUD API 测试（含租户隔离）
- 工具 namespace 映射测试
- 多 skill prompt/params 合并测试
- 代码内置 skill 注册测试
- 子工作流触发测试
- 动态 skill 修改后实时生效测试

## 实现顺序建议

1. Skill 数据模型与 Store 表
2. 代码内置 skill 注册机制
3. Skill API（CRUD）
4. Agent 执行时 skill 加载与 tool/prompt/params 合并
5. 子工作流支持
6. 前端 Skills 页面与 Agent skill 选择
