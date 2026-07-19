# Symphony

现代化 agent 协作平台（SaaS 版）：单 agent ReAct 闭环、多模式 multi-agent 协作（supervisor / pipeline / fan-out）、多 LLM provider、可持久化（SQLite/Postgres）、可认证、带内置控制台。

## 特性

- **单 agent ReAct 闭环**：LangGraph 驱动，感知 -> 决策 -> 工具调用 -> 观察 -> 循环
- **multi-agent 协作（三种模式）**：
  - `supervisor`：编排多 worker，子任务委派与汇总（agent-as-tool）
  - `pipeline`：串行链式，前一个输出作为后一个输入
  - `fan-out`：并行分发同一输入，聚合各输出
- **多 LLM provider**：mock（零配置）/ OpenAI / Anthropic，惰性加载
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

默认 mock LLM + 内存存储，零配置即可跑通完整闭环（含工具调用与多模式协作）。

## 配置（`.env`）

```dotenv
LLM_MODE=mock               # mock | openai | anthropic
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o-mini
ANTHROPIC_API_KEY=
ANTHROPIC_MODEL=claude-3-5-sonnet-latest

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
| POST | `/agents` | 创建 agent（name + system_prompt + tools + model） |
| GET | `/agents` | 列出当前租户的 agents |
| GET | `/agents/{id}` | 查询 agent 配置 |
| POST | `/agents/{id}/runs` | 提交单 agent 任务（`mode=sync\|async`） |
| POST | `/teams/runs` | supervisor 协作（supervisor + workers） |
| POST | `/orchestration/pipeline` | 串行链式编排（agent_ids） |
| POST | `/orchestration/fanout` | 并行聚合编排（agent_ids） |
| GET | `/runs/{id}` | 查询运行状态与步骤 |
| GET | `/ui` | 内置 Web 控制台 |

## 架构

```
Web 控制台 / API (FastAPI + 认证中间件)
    │  依赖注入
Core 抽象：LLMProvider / Store / Executor / Checkpointer
    │  可切换实现
LangGraph ReAct Agent（单 agent / supervisor / pipeline / fan-out）
```

**关键抽象（SOLID / DIP）**：API 与 Core 只依赖 Protocol，实现可替换：

| 抽象 | 当前实现 | 生产升级方向 |
|---|---|---|
| `LLMProvider` | MockLLM / OpenAILLM / AnthropicLLM | 本地模型、更多 provider |
| `Store` | InMemoryStore / SQLiteStore / PostgresStore | — |
| `Executor` | InMemoryExecutor（asyncio） | ArqExecutor + Redis（跨进程可恢复） |
| `Checkpointer` | MemorySaver | PostgresSaver（任务可恢复） |

## 测试

```bash
uv run pytest -v
```

覆盖：健康检查、Agent CRUD、租户隔离、认证、同步/异步闭环、SQLite 持久化（重启不丢）、supervisor / pipeline / fan-out 协作、多 LLM provider、存储后端配置（25 项）。

## 项目结构

```
src/symphony/
├── main.py            # FastAPI 装配 + 认证中间件 + lifespan
├── config.py          # pydantic-settings
├── api/               # schemas / deps / routes(agents, runs, teams, orchestration, ui)
├── core/              # agent / tools / llm / executor / team / orchestration
├── models/            # AgentConfig / Run / RunStep
├── store/             # Store Protocol + InMemory / SQLite / Postgres
└── tenants/           # 多租户上下文（ContextVar）
```

## 设计取舍

- **零外部服务默认**：默认内存 + mock，`uv run` 即跑通；持久化用 SQLite（文件级）；Postgres 为可选生产后端（需服务）。
- **零配置可跑**：含工具调用、supervisor / pipeline / fan-out 协作的完整演示，无需任何 key 或外部服务。
- **Postgres 复用 SQLite 逻辑**：`PostgresStore` 继承 `SQLiteStore`，仅重写连接构造（SQLAlchemy 方言无关）；JSON 以 Text+序列化存储，两端通用。
- **YAGNI**：未引入 langchain 全包（`create_react_agent` 用 langgraph.prebuilt，V2.0 前迁移）；ArqExecutor / PostgresSaver 需对应外部服务，未实现（InMemoryExecutor 单机生产可用）。
