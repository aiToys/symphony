# 变更日志

本项目变更记录遵循 [Keep a Changelog](https://keepachangelog.com/) 格式。

## [Unreleased]

## [0.2.0] - 2026-07-29

### Removed
- **清理悬空依赖**：移除 `email-validator`（API 层邮箱校验改用自定义宽松校验器 `EmailField`，放行 `.local` 等保留 TLD，不再依赖 email-validator）、`passlib[bcrypt]`（密码哈希直连 `bcrypt` 库，因 passlib 1.7.4 与 bcrypt 5.x 不兼容）及其传递依赖 `dnspython`。`bcrypt>=4.0` 改为直接依赖。

### Changed
- **⚠️ 破坏性：update 端点统一 PATCH**：`/agents/{id}`、`/mcp-servers/{id}`、`/webhook-tools/{id}`、`/tenants/{id}`、`/tenants/{tid}/memberships/{uid}` 的更新方法从 `PUT` 改为 `PATCH`（与 `/skills`、`/users` 一致——均为部分更新且 id 不可改）。客户端需改用 `PATCH`。
- **DRY 收敛（续）**：mcp/webhook 删除级联清理抽 `purge_agent_reference` helper；datetime 归一统一到 `utils.aware_utc`（auth 不再自带副本）；token 用量零值统一 `utils.empty_usage`，`sum_usage` 由私有别名提升为正式公开名。
- **首屏体验**：未登录访问控制台不再闪现「认证失败」提示——无 token 时的 401 静默处理，仅显示登录页（有 token 却 401 才提示重登，判定 session 失效）。
- **启动加速**：登录恒定时间校验用的 `_DUMMY_HASH` 改为懒加载（`lru_cache`），把 ~235ms bcrypt 计算从模块导入推迟到首条用户不存在登录时，启动与测试收集不再阻塞。
- **⚠️ 破坏性：AdminDep 替换**：`/tenants` 管理面保护从管理 API Key（`AdminDep`）升级为「平台超管用户」（`PlatformAdminDep`，接受超管 user token 与 admin key）；`POST /tenants` 增加可选 `owner_email` 指派首个 owner。admin key 仍可作为服务间凭证。
- **⚠️ 破坏性：租户严格准入**：未注册的 `X-Tenant-ID` 现返回 `404 tenant not found`（原行为是隐式创建租户）。升级方需用 `TENANTS` env 或管理 API 显式声明租户。这是 SaaS 化的有意变更——把「伪租户」（请求头捏造）变成「真租户」（须注册）。被禁用（`status=disabled`）的租户请求返回 `403`。

### Added
- **LLM 请求超时**：`LLM_REQUEST_TIMEOUT`（默认 60s）为所有真实 provider（OpenAI / Anthropic / 兼容网关）注入默认请求超时，防无响应调用无限挂起耗尽执行器槽位；agent `model_params` 显式 `timeout` / `default_request_timeout` 可覆盖。
- **/health 暴露版本**：健康检查新增 `version` 字段（取自包元数据），便于排查与监控。
- **登录限流（暴力破解防护）**：`/auth/login` 按 email 滑窗限流——`LOGIN_WINDOW_SECS`（默认 600s）内 `LOGIN_MAX_ATTEMPTS`（默认 10）次失败后返回 `429`，成功登录清零计数；disabled（凭证正确但禁用）不计入失败，避免锁定已知正确密码的合法用户。补足 bcrypt 慢哈希之外的应用层兜底（进程内单机；多 worker 需 Redis）。限流后无论凭证对错一律 429，不泄漏账号存在性。
- **成员列表带出邮箱**：`GET /tenants/{id}/memberships` 经 store 联表（`list_memberships_with_user`）一次性返回 `user_email`，消除逐成员 `get_user` 的 N+1 查询。
- **用户体系（SaaS 化 L2）**：引入 `User` / `Membership`（owner/member）/ `Session`（opaque token，存 store，可即时吊销）三实体；人类用户可经 `POST /auth/login` 登录签发短期 token，`/auth/me` 返回当前用户与可切换租户。统一 Principal 模型：中间件把请求解析为四态主体（user_session / api_key / admin_key / anonymous_dev），权限依赖从中派生。
- **角色权限**：`platform_admin`（全局超管，管理 /tenants /users）、`owner`（本租户成员管理）、`member`（本租户业务数据）。成员管理端点只接受 user token（owner/超管），API key 不参与人治理。
- **bootstrap**：`ADMIN_EMAIL` / `ADMIN_PASSWORD` env 启动 upsert 首个平台超管；demo-tenant 预置 demo 用户（`demo@symphony.local` / `demo12345`，owner）便于登录演示。
- **前端登录闭环**：控制台新增登录页 + 顶栏当前用户/登出 + 租户切换下拉（来自 `/auth/me` 的 memberships）。
- **用户改密 / 禁用（即时吊销）**：新增 `PATCH /users/{id}`（platform_admin）支持改密 / 改状态；改密或置 `disabled` 时显式调用 `delete_user_sessions` 清掉该用户全部存量 session，无需等自然过期——opaque token 存 store 的核心收益正式落地。
- **租户实体化（SaaS 化 L1）**：引入 `Tenant` 顶层治理实体（`id`/`name`/`status`/`created_at`），租户从「请求头标签」升级为「被管理的资源」。新增 `/tenants` CRUD（`POST`/`GET`/`GET {id}`/`PUT`），由管理 API Key（`ADMIN_API_KEYS`，与租户级 `API_KEYS` 物理隔离）保护；开发模式（两类 key 均未配置）放行便于 demo。无物理删除（级联风险高），禁用用 `PUT status=disabled`（软删除）。
- **租户 bootstrap**：`TENANTS` env（格式 `acme,globex:Globex Ltd.`）启动幂等 upsert 首批租户，确保严格准入生效前租户就位；seed 同步将 `demo-tenant`/`real-demo` 注册为正式 Tenant。
- **前端租户下拉适配**：控制台租户输入候选改为拉取已注册租户（`GET /tenants`），与历史合并；严格准入下不再因任意输入导致 404。

### Security
- **SSRF 防护**：`custom_tools`（WebhookToolSpec）与 `mcp_servers`（MCPServerSpec）的 URL 增加校验，拒绝非 http(s) scheme 与 localhost/私网/保留地址段（169.254.169.254 云元数据、127/8、10/8、172.16/12、192.168/16、::1 等），堵死租户借 agent 工具发起内网请求的 SSRF 攻击面
- **cancel 竞态修复**：cancel 先查 run 最新状态，已终态（completed/failed）不覆写，避免已完成 run 被误标 CANCELLED（后台 task 完成与 cancel 调用间的竞态）
- **update_skill 字段保留**：`PUT /skills` 改用 `exclude_unset`（PATCH 语义），未指定字段（workflow/tools/prompt_fragment/params/priority）不再被静默清空
- **webhook headers 限制**：header 数量上限 32 + key/value 长度限制，防巨型 header 内存驻留
- **多租户复合主键 (tenant_id, id)**：DB 层强制隔离，不同租户命名空间独立，杜绝单列主键下的跨租户 ID 占用 DoS（取代应用层软过滤）
- **API Key 绑定租户**：`API_KEYS` 推荐 `key:tenant` 格式，认证中间件校验 `X-API-Key` 与 `X-Tenant-ID` 一致性（恒定时间 `hmac.compare_digest`），不一致返回 403，防“同一 key 改 header 跨租户访问”
- **未绑定 key 默认拒绝**：无 `:tenant` 的裸 key 默认被拒（防“裸 key 泄露即全局超级权限”），需显式 `ALLOW_UNBOUND_KEY=true` 才放行（兼容旧模式）
- **生产收敛攻击面**：`EXPOSE_DOCS=false` 可关闭 `/docs` `/redoc` `/openapi.json`（生产建议）
- **SSE 断连兜底**：流式端点 `finally` 检测 `GeneratorExit` / `CancelledError`（非 `Exception` 子类，原 `except` 漏捕），客户端断开时将 run 标记 FAILED，杜绝僵尸记录
- **update_run 存储异常兜底**：executor 与 SSE 路由的状态更新吞掉存储异常并记日志，避免磁盘满 / SQLite busy 超时下 run 永久卡在 queued/running
- **builtin skill 覆盖保护**：内置 skill（如 `data_analysis`）禁止经 `PUT` 修改（403）；覆盖保护下沉到路由层（store 不再依赖 `_builtin` 虚拟租户）
- **输入体积上限**：`CreateSkillRequest.params` 限制键数（64）与序列化字节数（16KB），防巨型 JSON payload DoS
- **前端 XSS 防御**：用户可控字段统一 `esc()` 转义，class 名经 `safeClass()` 归一化，杜绝 innerHTML 注入
- **认证加固**：白名单改精确匹配 + 尾斜杠规范化（`/ui` 不再误放行 `/ui-admin`）；API Key 校验 `hmac.compare_digest` 防时序攻击；关闭认证时启动告警；前端 API Key 改 sessionStorage
- **输入校验**：`mode`/`workflow.type`/`llm_mode`/`storage_backend` 改 Literal；`input`/`system_prompt`/`name` 加长度限制；`X-Tenant-ID` 加格式校验

### Added
- **工具与 MCP 独立化（一等资源）**：MCP server 与 webhook 工具从 `AgentConfig` 内嵌字段提升为独立公共资源（`/mcp-servers`、`/webhook-tools` CRUD + `GET /tools` 列内置工具），多 agent 经 `mcp_server_ids`/`webhook_tool_ids` 引用，集中管理 url/headers（含 token），轮换一处生效；前端新增「工具」管理页三分区（内置工具只读 / MCP Servers / Webhook 工具）+ Agent 表单改为多选已注册资源
- **Run 重试**：`POST /runs/{run_id}/retry` 基于原 run 的 agent_id/input 重建并同步执行（仅 single kind；编排 run 重新提交编排端点；仅终态可 retry）
- **Runs TTL 自动清理**：`RUN_TTL_DAYS`（默认 30，0=禁用）周期删除超期终态 run，防表膨胀
- **运维指标 /metrics**：`GET /metrics`（免认证）暴露全局 run 计数按 status 聚合，供 Prometheus 抓取
- **Store 真分页**：`list_runs` 加 limit/offset/agent_id/thread_id，过滤与分页下推 SQL，消除全表加载 OOM
- **BoundedMemorySaver**：checkpointer thread 数上限（`MAX_CHECKPOINT_THREADS`），LRU 淘汰并清理 storage/blobs/writes，防多轮会话 OOM
- **运行取消**：`POST /runs/{run_id}/cancel` 取消运行中任务（best-effort 标记 CANCELLED 并中止后台 task）；executor 维护 `run_id → task` 映射；已终态 run 返回 409
- **自定义 webhook 工具（P0 能力层）**：`AgentConfig.custom_tools` 把任意 HTTP 接口包装成 agent 可调用工具——参数用 JSON Schema 描述供 LLM 结构化调用；httpx 异步调用 + 30s 超时 + 响应截断 2KB + 错误降级为字符串（不中断 run，让 agent 自决）；持久化于 SQLite。解锁无 MCP/内置工具时接入业务自有 API
- **MCP server 接入（P1 能力层）**：`AgentConfig.mcp_servers` 通过 langchain-mcp-adapters 动态加载外部 MCP server 工具（`streamable_http`/`sse` transport），复用整个 MCP 生态（github / filesystem / slack / 向量检索…）；stateless 调用无需 session 管理；加载失败降级为空不阻塞 agent 构建；持久化于 SQLite。stdio（子进程）transport 留后续
- **多轮会话**：checkpointer 进程级单例（同 thread_id 跨 run 共享历史，支持连续对话）；`CreateRunRequest.thread_id` 可选（缺省回退 `run.id` 单轮兼容）；`Run.thread_id` 持久化；`GET /runs?thread_id=` 按会话过滤。真实 LLM 下连续对话开箱可用；重启丢失（生产可换 PostgresSaver 恢复）
- **token 用量统计**：`Run.token_usage`（input/output/total tokens，累加自 LLM `usage_metadata`）；多 agent 编排（pipeline/fanout/team）累加各 stage/worker；持久化于 SQLite + API 暴露。成本归因 / 计费基础；mock 无 usage_metadata 时为全 0（字段仍存在）
- **结构化日志**：日志改 JSON 行（`level`/`logger`/`msg`/`request_id`），`request_id` 经 `contextvar` 贯穿请求链路（中间件 set）；便于生产环境采集与检索
- **运行类型字段**：`Run.kind`（single/pipeline/fanout/team）消除 `agent_id` 滥用魔术字符串，前端可明确区分运行类型
- **每租户并发限流**：`MAX_CONCURRENCY`（全局）+ `MAX_CONCURRENCY_PER_TENANT`（每租户，0=不限）可配；executor 按 tenant_id 独立信号量，防 noisy neighbor 独占全局槽位
- **就绪探活**：`GET /health/ready` 实际探测 store 连接与 LLM 配置就绪状态，整体不就绪返回 503（供 K8s / 负载均衡区分 liveness 与 readiness）
- **runs 分页与过滤**：`GET /runs?limit=&offset=&agent_id=`，按创建时间倒序（防租户 run 堆积拖慢前端）
- **agent 推理参数**：`AgentConfig.model_params`（temperature / max_tokens / top_p…）透传到 LLM provider，按 agent 独立配置；持久化于 SQLite
- **流式 SSE 输出（M4）**：`POST /agents/{id}/runs/stream` 基于 LangGraph `astream(stream_mode="messages")` 逐 token 推送；前端 Runs 页 `stream` 模式用 fetch ReadableStream 实时渲染
- **Skill 能力包**：工具集合 + prompt 片段 + 参数 + 可选子工作流（pipeline/fanout/team）；代码内置 + 动态配置；namespace 隔离、priority 合并；CRUD API + 前端管理页
- **OpenAI 兼容 LLM provider**：自定义 base_url 网关（内部路由 / OneAPI）
- **Agent CRUD 补全**：`DELETE /agents/{id}`；`POST /agents` 支持客户端可选稳定 `id`
- **配置 fail-fast**：启动校验 LLM 凭证与存储依赖
- **演示数据播种**：`demo-tenant` 幂等播种（开箱即演示）；真实 LLM 模式额外播种 `real-demo` 业务 pipeline
- **容器化**：多阶段 `Dockerfile`（uv + python:3.12-slim）+ `docker-compose.yml`（app + postgres）
- **示例**：`examples/`（单 agent / pipeline / SSE 消费，均零配置可跑）
- **开源治理**：`SECURITY.md`（漏洞披露）、`CODE_OF_CONDUCT.md`（Contributor Covenant）；`pyproject.toml` 补全 license / authors / classifiers / keywords / urls
- **测试覆盖**：73→238，新增 cancel / health_ready / 分页 / model_params / 未绑定 key 拒绝 / fail-fast / shutdown 超时 / 复合 PK / SSE / executor 背压 / 认证 / 租户实体 / 用户体系 / 级联清理 / LLM 超时 等
- **工程严谨性（CI）**：mypy 类型检查（src 全量，0 错误）+ 覆盖率门禁（`--cov-fail-under=85`，当前 91%）+ PostgresStore 方言无关性验证（CI postgres service job + `test_postgres_store.py`，兑现“方言无关”承诺）

### Changed
- **AgentConfig 字段重命名（breaking）**：`custom_tools` -> `webhook_tool_ids`、`mcp_servers` -> `mcp_server_ids`（内嵌配置 -> 独立资源引用）。旧内嵌字段不再支持，需先建 MCP server / webhook 工具资源再引用
- **builtin skill 单一真相来源**：内置 skill 不再经 store `_builtin` 虚拟租户（该路径为死代码，覆盖保护永不触发）；改为内存注册表 `BUILTIN_SKILLS` 统一管理，路由层叠加暴露，store 只管动态 skill
- **DRY 收敛**：`RunMode`/`ID_RE`/`slugify`/`utc_now`/`uuid_hex` 统一到 `utils.py`；`skill_loader` 抽 `_load_configs`；测试 `_create_agent` 抽到 `tests/helpers.py`（3 文件复用）
- **API 可见性**：`agent.extract_steps`/`final_output`/`executor.safe_error` 由私有提升为公共
- **类型稳健**：消息提取改 `isinstance`；`RunStep.agent_name` 独立字段；`RunStatus` 迁 StrEnum 并新增 `CANCELLED`
- **可观测性**：未知工具名记 warning；后台任务异常经 done_callback 记录；request_id 贯穿日志与响应头
- **SQLite**：WAL + synchronous=NORMAL + busy_timeout；`AgentRow` 新增 `model_params` 列；ORM 迁移 SQLAlchemy 2.0 `Mapped`/`mapped_column` 注解（mypy 类型友好，行字段正确推断为标量类型）
- **Executor 可靠性**：Semaphore 背压 + `shutdown()` 优雅关闭 + `dispatch()` 统一分发 + `cancel()`；错误信息脱敏截断
- **前端可访问性 + 移动端**：modal `role=dialog`/Esc/焦点陷阱；nav 键盘可达；窄屏 drawer 适配
- **代码风格**：统一 ruff（line-length 100，double quote）

### Removed
- 删除未使用的 `tenants/` 上下文模块（死代码：ContextVar 只写不读）
- 删除 `core/skills/__init__.py` 的 `skill` 装饰器别名、`skill_loader._run_id`、`main.py` 直用 `uuid.uuid4`
- 从 git 追踪移除 `docs/superpowers/` 工具产物、`dashboard.png` 截图（已被 .gitignore 但仍 tracked）
- 删除 store 层 `_builtin` 虚拟租户的 get/list/覆盖保护死代码与 `TenantViolationError`（覆盖保护移至路由层）

### Fixed
- **__version__ 包名错误**：`importlib.metadata.version("symphony")` 改为 `"symphony-platform"`（实际 distribution 名），修复版本号总回退 `0.0.0` 致 OpenAPI info 与 `/health` 版本失真。
- **skill_ids 持久化丢失**：SQLite/Postgres 后端 `AgentRow` 缺 `skill_ids` 列致 agent 的 skill 关联重启后静默丢失（InMemoryStore 不受影响，故长期未暴露）；补列 + 迁移
- **stream finally 覆盖 CANCELLED**：流式 run 客户端断开时，若 run 已被并发 cancel 标记 CANCELLED，finally 不再误覆写为 FAILED（排除集合补 CANCELLED）
- **切换租户后 Runs 页 agent 下拉缓存**：`renderRuns` 改为每次拉当前租户 agents
- **Mock 工具参数**：`MockChatModel` 按 tool schema 自动生成匹配参数
- **lifespan 测试污染**：lifespan 通过 `dependency_overrides` 解析 store
- **动态 skill 修改实时生效**：修改后对所有挂载它的 agent 立即生效；内置 skill 经 `/skills` API 可见且不可删/改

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
