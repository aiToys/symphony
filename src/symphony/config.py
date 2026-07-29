"""应用配置：基于 pydantic-settings，从环境变量 / .env 加载。"""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# 静态资源目录（项目根 / static），供内置控制台与 StaticFiles 使用
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

LLMMode = Literal["mock", "openai", "anthropic", "openai_compatible"]
StorageBackend = Literal["memory", "sqlite", "postgres"]


class Settings(BaseSettings):
    """全局配置。

    支持 LLM_MODE 切换：mock（默认，零配置）或 openai / anthropic / openai_compatible。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM
    llm_mode: LLMMode = "mock"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"
    # OpenAI 兼容服务（如内部路由网关、OneAPI 等）：自定义 base_url + api_key
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = ""
    openai_compatible_model: str = ""
    # LLM 单次请求超时（秒）：真实 provider 无响应时避免无限挂起占用执行器槽位；
    # agent.model_params 中显式设置 timeout / default_request_timeout 优先级更高，可覆盖。
    llm_request_timeout: float = 60.0

    # 服务
    host: str = "0.0.0.0"
    port: int = 8000
    # 执行器并发：全局上限 + 每租户上限（0=不限，防 noisy neighbor 独占全局槽位）
    max_concurrency: int = 16
    max_concurrency_per_tenant: int = 0

    # 存储后端：memory（重启即失）| sqlite（文件持久化，推荐）| postgres（生产，需 DATABASE_URL）
    storage_backend: StorageBackend = "memory"
    sqlite_path: str = "symphony.db"
    database_url: str = ""  # postgresql+asyncpg://user:pass@host:5432/db

    # 认证：逗号分隔的 API key；为空则关闭认证（开发模式）
    api_keys: str = ""
    # 管理 API Key（逗号分隔）：可访问 /tenants 管理面，不绑定租户；
    # 与 API_KEYS 物理隔离，避免租户 key 越权管理操作。
    admin_api_keys: str = ""
    # 未绑定租户的 key（无冒号的裸 key）是否放行：默认拒绝，强制 key:tenant 绑定，
    # 防止"裸 key 泄露即全局超级权限"。仅显式置真时兼容旧模式。
    allow_unbound_key: bool = False
    # 平台超管 bootstrap：启动 upsert 首个 is_platform_admin 用户（bcrypt 哈希）
    admin_email: str = ""
    admin_password: str = ""
    # session token 生命周期（天）：opaque token 过期阈值
    session_ttl_days: int = 7
    # 登录限流：login_window_secs 秒内 login_max_attempts 次失败后返回 429（按 email 计数），
    # 防 /auth/login 暴力破解。bcrypt 慢（~235ms/次）是天然减速，此为应用层兜底。
    login_max_attempts: int = 10
    login_window_secs: int = 600
    # 启动 bootstrap 租户清单：逗号分隔，条目形如 ``id`` 或 ``id:name``（name 缺省回退 id）。
    # 严格准入下，确保首批租户在服务就绪前已存在。
    tenants: str = ""
    # 是否对外暴露 /docs /redoc /openapi.json：开发默认开，生产建议关闭以收敛攻击面
    expose_docs: bool = True

    # 演示数据：启动时为 demo-tenant 幂等播种 skills/agents/历史 Run，开箱即可演示
    seed_demo_data: bool = True
    # checkpointer thread 数上限（防内存无限增长 OOM；超出按 LRU 淘汰最旧会话）
    max_checkpoint_threads: int = 1000
    # agent ReAct 递归上限：LangGraph 默认 25 偏低，真实 LLM 多步工具调用/幻觉循环易触顶。
    # 触顶时 run_agent 捕获 GraphRecursionError 优雅降级（返回错误信息，不让 run 抛 500）。
    agent_recursion_limit: int = 50
    # Run 保留天数：终态 run 超过此天数自动清理（防表膨胀；0=禁用自动清理）
    run_ttl_days: int = 30

    @property
    def api_keys_set(self) -> set[str]:
        """解析为有效 key 集合（去空白、去空项）。"""
        return {k.strip() for k in self.api_keys.split(",") if k.strip()}

    @property
    def admin_api_keys_set(self) -> set[str]:
        """管理 key 集合（去空白、去空项）。"""
        return {k.strip() for k in self.admin_api_keys.split(",") if k.strip()}

    def parse_tenants(self) -> list[tuple[str, str]]:
        """解析 bootstrap 租户清单：``acme,globex:Globex Ltd.`` → [(id, name), ...]。

        条目 ``id`` 或 ``id:name``（name 缺省回退 id）；空白与无效条目跳过。
        """
        result: list[tuple[str, str]] = []
        for item in self.tenants.split(","):
            item = item.strip()
            if not item:
                continue
            tid, sep, name = item.partition(":")
            tid = tid.strip()
            if not tid:
                continue
            result.append((tid, (name.strip() or tid) if sep else tid))
        return result

    def parse_api_keys(self) -> dict[str, str | None]:
        """解析 API key 到绑定租户的映射。

        格式 ``key1:tenant-a,key2:tenant-b``：
        - ``key:tenant`` 表示该 key 仅能访问指定租户（绑定，推荐）；
        - 无冒号的 ``key`` 视为不绑定（``None``），需显式开启
          ``ALLOW_UNBOUND_KEY=1`` 才放行（默认拒绝，防越权）。

        用于认证中间件校验 ``X-API-Key`` 与 ``X-Tenant-ID`` 一致性，防止
        “同一 key 改 header 即跨租户访问”的越权（H4 多租户安全加固）。
        """
        result: dict[str, str | None] = {}
        for item in self.api_keys.split(","):
            item = item.strip()
            if not item:
                continue
            key, sep, tenant = item.partition(":")
            key = key.strip()
            if not key:
                continue
            result[key] = tenant.strip() or None if sep else None
        return result

    def require_llm_creds(self) -> None:
        """fail-fast：所选 LLM 模式缺少必要凭证时立即抛错，避免运行时才暴露。

        mock 模式无需凭证；其余模式缺 key/base_url 时启动即失败。
        """
        if self.llm_mode == "openai" and not self.openai_api_key:
            raise ValueError("LLM_MODE=openai 需配置 OPENAI_API_KEY")
        if self.llm_mode == "anthropic" and not self.anthropic_api_key:
            raise ValueError("LLM_MODE=anthropic 需配置 ANTHROPIC_API_KEY")
        if self.llm_mode == "openai_compatible" and not (
            self.openai_compatible_base_url and self.openai_compatible_api_key
        ):
            raise ValueError(
                "LLM_MODE=openai_compatible 需配置 OPENAI_COMPATIBLE_BASE_URL 与 OPENAI_COMPATIBLE_API_KEY"
            )

    def require_storage_deps(self) -> None:
        """fail-fast：postgres 后端缺 DATABASE_URL 时立即抛错。"""
        if self.storage_backend == "postgres" and not self.database_url:
            raise ValueError("STORAGE_BACKEND=postgres 需配置 DATABASE_URL")


settings = Settings()
