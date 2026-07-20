# 变更日志

本项目变更记录遵循 [Keep a Changelog](https://keepachangelog.com/) 格式。

## [Unreleased]

### Added
- **Skill 能力包**：比工具更高层的抽象，含工具集合、prompt 片段、参数、子工作流
  - 代码内置 skill（`src/symphony/core/skills/builtins.py`，启动自动注册，全局可见）
  - 动态 skill（API/控制台创建，同租户隔离，修改实时生效）
  - 多 skill 挂载，namespace 冲突隔离（`<namespace>__<tool>`），priority 合并
  - 子工作流工具（pipeline / fanout / team 作为 skill 工具暴露）
- **OpenAI 兼容 LLM provider**：支持自定义 base_url 网关（如内部路由、OneAPI）
- **Skill CRUD API**：`/skills` 列表、创建、查询、更新、删除
- **前端 Skills 管理页面**：列表、创建、详情、删除；Agent 创建支持多选 skill
- **开源化**：LICENSE (MIT)、CONTRIBUTING、GitHub Actions CI、ruff 配置

### Changed
- `AgentConfig` 增加 `skill_ids` 字段
- `build_agent` 改为 async，执行时实时加载 skill
- `RunStatus` 迁移到 `StrEnum`
- 代码风格统一为 ruff（line-length 100，double quote）

### Fixed
- SQLite Store 的 `get_skill`/`list_skills` 现在返回 `_builtin` 租户的 skill
- 动态 skill 修改后对所有挂载它的 agent 立即生效
- 代码内置 skill 通过 `/skills` API 可见且不可删除

## [0.1.0] - 2026-07-19

### Added
- 单 agent ReAct 闭环（LangGraph）
- multi-agent 协作：supervisor / pipeline / fan-out
- 多 LLM provider：mock / OpenAI / Anthropic
- 持久化：内存 / SQLite / Postgres
- 多租户隔离（`X-Tenant-ID`）
- API Key 认证（可选）
- 同步/异步执行
- 内置 Web 控制台（`/ui`）
