# 贡献指南

感谢你对 Symphony 的兴趣！本文档说明如何参与贡献。

## 开发环境

```bash
# 克隆仓库
git clone <repo-url>
cd symphony

# 安装依赖（需要 uv: https://docs.astral.sh/uv/）
uv sync

# 启动开发服务（默认 mock LLM + SQLite 存储（重启不丢），零配置）
uv run uvicorn symphony.main:app --reload
```

- 控制台：http://localhost:8000/ui
- API 文档：http://localhost:8000/docs

## 开发流程

1. **Fork & 分支**：从 `main` 创建特性分支 `feat/<short-description>`。
2. **TDD**：先写失败测试，再实现，最后验证通过。
3. **提交**：遵循 [Conventional Commits](https://www.conventionalcommits.org/)：
   - `feat:` 新功能
   - `fix:` 修复
   - `refactor:` 重构
   - `test:` 测试
   - `docs:` 文档
   - `chore:` 杂项
4. **测试**：确保 `uv run pytest -q` 全部通过。
5. **PR**：描述清楚动机、改动、测试方式。

## 代码规范

- **Python 3.12+**，使用类型注解。
- **风格**：遵循 `ruff` 配置（见 `pyproject.toml`）。运行 `uv run ruff check .` 与 `uv run ruff format .`。
- **注释**：与现有代码库注释语言保持一致（中文）。
- **原则**：遵循 SOLID / KISS / DRY / YAGNI，新功能需说明设计动机。

## 架构约束

- **依赖倒置**：API 与 Core 只依赖 Protocol（`Store` / `Executor` / `LLMProvider`），不依赖具体实现。
- **多租户**：所有持久化数据带 `tenant_id`，实现行级隔离。
- **零配置可跑**：默认 mock LLM + SQLite 存储，`uv run` 即跑通完整闭环（重启数据不丢）。
- **新增 Provider/Store**：实现对应 Protocol 即可，上层零改动。

## 测试

```bash
# 全部测试
uv run pytest -v

# 单个测试
uv run pytest tests/test_skills.py -v

# 覆盖：health、agent CRUD、租户隔离、认证、sync/async 闭环、executor 背压与优雅关闭、
# SQLite 持久化、supervisor/pipeline/fan-out 协作、skill 加载与 namespace 隔离、
# 动态 skill 实时生效、多 LLM provider、存储后端配置、输入校验与多租户越权防御。
```

## 新增 Skill

两种方式：

### 代码内置 Skill

在 `src/symphony/core/skills/builtins.py` 添加：

```python
from symphony.core.skills import Skill

class MySkill(Skill):
    name = "My Skill"
    description = "..."
    tools = ["calculator", "echo"]
    prompt_fragment = "You are..."
    params = {"key": "value"}
```

启动时自动注册到内存注册表，所有租户可见。

### 动态 Skill

通过 API 或控制台创建，仅同租户可见：

```bash
curl -X POST http://localhost:8000/skills \
  -H "X-Tenant-ID: my-tenant" \
  -H "Content-Type: application/json" \
  -d '{"name": "My Skill", "tools": ["calculator"]}'
```

## 报告问题

- Bug：请附最小复现步骤、环境信息（OS、Python 版本、`uv pip list` 关键包）。
- 功能请求：说明动机与预期行为。

## 行为准则

保持友善、专业、尊重。聚焦技术讨论，对事不对人。
