# Symphony

现代化 agent 协作平台（SaaS 版）：单 agent ReAct 闭环、多模式 multi-agent 协作（supervisor / pipeline / fan-out）、**Skill 能力包**、多 LLM provider、可持久化（SQLite/Postgres）、可认证、带内置控制台。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![Tests](https://img.shields.io/badge/tests-44%20passed-brightgreen.svg)](#测试)

## 特性

- **单 agent ReAct 闭环**：LangGraph 驱动，感知 -> 决策 -> 工具调用 -> 观察 -> 循环
- **multi-agent 协作（三种模式）**：
  - `supervisor`：编排多 worker，子任务委派与汇总（agent-as-tool）
  - `pipeline`：串行链式，前一个输出作为后一个输入
  - `fan-out`：并行分发同一输入，聚合各输出
- **Skill 能力包**：比工具更高层的抽象，可包含工具集合、prompt 片段、参数、子工作流
  - 代码内置 skill（启动时自动注册，全局可见）
  - 动态 skill（API/控制台创建，同租户隔离）
  - 多 skill 挂载，namespace 冲突隔离，priority 合并
- **多 LLM provider**：mock（零配置）/ OpenAI / Anthropic / OpenAI 兼容网关，惰性加载
- **持久化**：内存（默认）/ SQLite（文件级，重启不丢）/ Postgres（生产），可配置切换
- **多租户隔离**：`X-Tenant-ID` 行级隔离
- **API Key 认证**：可选启用（为空则关闭，开发友好）
- **同步 / 异步执行**：sync 阻塞返回 / async 入队轮询
- **内置 Web 控制台**：`/ui` 可视化管理，纯 HTML/JS 无构建步骤

## 快速开始

```bash
uv sync
uv run uvicorn symphony.main:app --reload
```

- 控制台：http://localhost:8000/ui
- API 文档：http://localhost:8000/docs

默认 mock LLM + 内存存储，零配置即可跑通完整闭环（含工具调用、多模式协作与 skill 挂载）。

## 配置（`.env`）

参考 `.env.example`：

```dotenv
LLM_MODE=mock               # mock | openai | anthropic | openai_compatible
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
ANTHROPIC_API_KEY=
ANTHROPIC_MODEL=claude-3-5-sonnet-latest

# OpenAI 兼容服务（内部路由网关 / 中转服务）
OPENAI_COMPATIBLE_BASE_URL=
OPENAI_COMPATIBLE_API_KEY=
OPENAI_COMPATIBLE_MODEL=

STORAGE_BACKEND=memory      # memory | sqlite | postgres
SQLITE_PATH=symphony.db
DATABASE_URL=postgresql+asyncpg://user:pass@localhost:5432/symphony

API_KEYS=                   # 逗号分隔；为空则关闭认证
```

## API

所有业务请求需带 `X-Tenant-ID`；启用认证时还需 `X-API-Key`。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查（免认证） |
| POST | `/agents` | 创建 agent（name + system_prompt + tools + skill_ids + model） |
| GET | `/agents` | 列出当前租户的 agents |
| GET | `/agents/{id}` | 查询 agent 配置 |
| POST | `/agents/{id}/runs` | 提交单 agent 任务（`mode=sync\|async`） |
| POST | `/teams/runs` | supervisor 协作（supervisor + workers） |
| POST | `/orchestration/pipeline` | 串行链式编排（agent_ids） |
| POST | `/orchestration/fanout` | 并行聚合编排（agent_ids） |
| GET | `/skills` | 列出当前租户 skills（含代码内置） |
| POST | `/skills` | 创建动态 skill |
| GET | `/skills/{id}` | 查询 skill |
| PUT | `/skills/{id}` | 更新动态 skill |
| DELETE | `/skills/{id}` | 删除动态 skill |
| GET | `/runs/{id}` | 查询运行状态与步骤 |
| GET | `/ui` | 内置 Web 控制台 |

## Skill

Skill 是比单个工具更高层的能力抽象，一个 Skill 可包含：

- `tools`：工具名列表（引用 `core.tools` 中预置工具）
- `prompt_fragment`：追加到 agent system_prompt 的片段
- `params`：预置参数（JSON）
- `workflow`：可选子工作流（pipeline / fanout / team）
- `namespace`：命名空间，用于多 skill 工具名隔离（`<namespace>__<tool>`）
- `priority`：合并优先级（高优先级覆盖低优先级的 params）

### 代码内置 Skill

在 `src/symphony/core/skills/builtins.py` 添加，启动时自动注册，所有租户可用：

```python
from symphony.core.skills import Skill

class DataAnalysisSkill(Skill):
    name = "Data Analysis"
    description = "Analyze data using calculator and echo tools."
    tools = ["calculator", "echo"]
    prompt_fragment = "You are a data analysis assistant."
    params = {"default_lang": "zh"}
```

### 动态 Skill

通过 API 或控制台创建，仅同租户可见，修改后立即对所有挂载它的 agent 生效。

## 架构

```
Web 控制台 / API (FastAPI + 认证中间件)
    │  依赖注入
Core 抽象：LLMProvider / Store / Executor / Checkpointer / Skill
    │  可切换实现
LangGraph ReAct Agent（单 agent / supervisor / pipeline / fan-out）
```

**关键抽象（SOLID / DIP）**：API 与 Core 只依赖 Protocol，实现可替换：

| 抽象 | 当前实现 | 生产升级方向 |
|---|---|---|
| `LLMProvider` | MockLLM / OpenAILLM / AnthropicLLM / OpenAICompatible | 本地模型、更多 provider |
| `Store` | InMemoryStore / SQLiteStore / PostgresStore | - |
| `Executor` | InMemoryExecutor（asyncio） | ArqExecutor + Redis（跨进程可恢复） |
| `Checkpointer` | MemorySaver | PostgresSaver（任务可恢复） |
| `Skill` | 代码内置 + 动态配置 | skill 市场、跨租户共享 |

## 测试

```bash
uv run pytest -v
```

覆盖 **44 项**：健康检查、Agent CRUD、租户隔离、认证、同步/异步闭环、SQLite 持久化（重启不丢）、supervisor / pipeline / fan-out 协作、多 LLM provider、存储后端配置、skill 加载与 namespace 隔离、动态 skill 实时生效、子工作流工具生成。

## 项目结构

```
src/symphony/
├── main.py            # FastAPI 装配 + 认证中间件 + lifespan
├── config.py          # pydantic-settings
├── api/               # schemas / deps / routes(agents, runs, teams, orchestration, skills, ui)
├── core/              # agent / tools / llm / executor / team / orchestration / skill_loader / skills
├── models/            # AgentConfig / Run / RunStep / SkillConfig / SkillWorkflow
├── store/             # Store Protocol + InMemory / SQLite / Postgres
└── tenants/           # 多租户上下文（ContextVar）
```

## 设计取舍

- **零外部服务默认**：默认内存 + mock，`uv run` 即跑通；持久化用 SQLite（文件级）；Postgres 为可选生产后端（需服务）。
- **零配置可跑**：含工具调用、supervisor / pipeline / fan-out 协作、skill 挂载的完整演示，无需任何 key 或外部服务。
- **Postgres 复用 SQLite 逻辑**：`PostgresStore` 继承 `SQLiteStore`，仅重写连接构造（SQLAlchemy 方言无关）；JSON 以 Text+序列化存储，两端通用。
- **YAGNI**：未引入 langchain 全包（`create_react_agent` 用 langgraph.prebuilt，V2.0 前迁移）；ArqExecutor / PostgresSaver 需对应外部服务，未实现（InMemoryExecutor 单机生产可用）。

## 贡献

欢迎贡献！请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE)
