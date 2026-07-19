"""应用配置：基于 pydantic-settings，从环境变量 / .env 加载。"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 静态资源目录（项目根 / static），供内置控制台与 StaticFiles 使用
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


class Settings(BaseSettings):
    """全局配置。

    P0 支持 LLM_MODE 切换：mock（默认，零配置）或 openai（需配 key）。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM
    llm_mode: str = "mock"  # mock | openai | anthropic | openai_compatible
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"
    # OpenAI 兼容服务（如内部路由网关、OneAPI 等）：自定义 base_url + api_key
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = ""
    openai_compatible_model: str = ""

    # 服务
    host: str = "0.0.0.0"
    port: int = 8000

    # 存储后端：memory（默认）| sqlite（文件持久化）| postgres（生产，需 DATABASE_URL）
    storage_backend: str = "memory"
    sqlite_path: str = "symphony.db"
    database_url: str = ""  # postgresql+asyncpg://user:pass@host:5432/db

    # 认证：逗号分隔的 API key；为空则关闭认证（开发模式）
    api_keys: str = ""

    @property
    def api_keys_set(self) -> set[str]:
        """解析为有效 key 集合（去空白、去空项）。"""
        return {k.strip() for k in self.api_keys.split(",") if k.strip()}


settings = Settings()
