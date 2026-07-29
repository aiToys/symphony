"""配置 fail-fast 校验测试：错误配置启动即失败，优于运行时才暴露。"""

import pytest
from pydantic import ValidationError

from symphony.config import Settings


def test_postgres_requires_database_url():
    s = Settings(storage_backend="postgres", database_url="")
    with pytest.raises(ValueError, match="DATABASE_URL"):
        s.require_storage_deps()


def test_postgres_with_url_passes():
    s = Settings(storage_backend="postgres", database_url="postgresql+asyncpg://u:p@h:5432/db")
    s.require_storage_deps()  # 不抛


def test_openai_requires_api_key():
    s = Settings(llm_mode="openai", openai_api_key="")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        s.require_llm_creds()


def test_anthropic_requires_api_key():
    s = Settings(llm_mode="anthropic", anthropic_api_key="")
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        s.require_llm_creds()


def test_openai_compatible_requires_base_url_and_key():
    s = Settings(
        llm_mode="openai_compatible",
        openai_compatible_base_url="",
        openai_compatible_api_key="",
    )
    with pytest.raises(ValueError, match="openai_compatible"):
        s.require_llm_creds()


def test_mock_needs_no_credentials():
    """mock 模式零配置，不应触发任何凭证校验。"""
    s = Settings(llm_mode="mock")
    s.require_llm_creds()  # 不抛
    s.require_storage_deps()  # mock 模式默认 memory，也不抛


def test_invalid_storage_backend_rejected():
    """Literal 类型在构造期拒绝非法值（pydantic 校验）。"""
    with pytest.raises(ValidationError):
        Settings(storage_backend="redis")  # type: ignore[arg-type]


def test_invalid_llm_mode_rejected():
    with pytest.raises(ValidationError):
        Settings(llm_mode="gemini")  # type: ignore[arg-type]


def test_parse_tenants_plain_and_named():
    """bootstrap 租户解析：纯 id / id:name / 无效条目。"""
    s = Settings(tenants="acme,globex:Globex Ltd., :bad ,x:")
    assert s.parse_tenants() == [("acme", "acme"), ("globex", "Globex Ltd."), ("x", "x")]
    assert Settings().parse_tenants() == []


def test_admin_api_keys_set():
    from symphony.config import Settings

    assert Settings(admin_api_keys="a, b ,").admin_api_keys_set == {"a", "b"}
    assert Settings().admin_api_keys_set == set()


def test_llm_with_timeout_injects_default():
    """_with_timeout 在 params 缺省时注入全局默认超时（防真实 LLM 无响应无限挂起）。"""
    from symphony.config import settings
    from symphony.core.llm import _with_timeout

    assert _with_timeout({}, "timeout") == {"timeout": settings.llm_request_timeout}


def test_llm_with_timeout_respects_explicit():
    """agent.model_params 显式设置的超时优先，不被默认值覆盖；不同 provider 的 key 互不干扰。"""
    from symphony.config import settings
    from symphony.core.llm import _with_timeout

    assert _with_timeout({"timeout": 5}, "timeout") == {"timeout": 5}
    # OpenAI 用 timeout、Anthropic 用 default_request_timeout，二者互不覆盖
    assert _with_timeout({"timeout": 5}, "default_request_timeout") == {
        "timeout": 5,
        "default_request_timeout": settings.llm_request_timeout,
    }
