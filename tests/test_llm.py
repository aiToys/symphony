"""LLM Provider 测试。"""

import pytest

from symphony.config import settings
from symphony.core.llm import LLMProvider, MockChatModel


def test_get_mock_returns_mock_model():
    assert isinstance(LLMProvider.get("mock"), MockChatModel)


def test_get_openai_without_key_raises(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        LLMProvider.get("openai")


def test_get_anthropic_without_key_raises(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        LLMProvider.get("anthropic")


def test_get_unknown_mode_raises(monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "nonexistent")
    with pytest.raises(ValueError, match="unknown llm mode"):
        LLMProvider.get()


def test_get_openai_compatible_without_base_url_raises(monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "openai_compatible")
    monkeypatch.setattr(settings, "openai_compatible_base_url", "")
    with pytest.raises(RuntimeError, match="OPENAI_COMPATIBLE_BASE_URL"):
        LLMProvider.get()


def test_get_openai_compatible_without_api_key_raises(monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "openai_compatible")
    monkeypatch.setattr(settings, "openai_compatible_base_url", "https://example.com/api/v1")
    monkeypatch.setattr(settings, "openai_compatible_api_key", "")
    with pytest.raises(RuntimeError, match="OPENAI_COMPATIBLE_API_KEY"):
        LLMProvider.get()


def test_get_openai_compatible_without_model_raises(monkeypatch):
    monkeypatch.setattr(settings, "llm_mode", "openai_compatible")
    monkeypatch.setattr(settings, "openai_compatible_base_url", "https://example.com/api/v1")
    monkeypatch.setattr(settings, "openai_compatible_api_key", "secret")
    monkeypatch.setattr(settings, "openai_compatible_model", "")
    with pytest.raises(RuntimeError, match="model 未指定"):
        LLMProvider.get()


def test_get_openai_compatible_uses_agent_model_name(monkeypatch):
    """agent.model 为具体模型名时，应优先使用该模型名。"""
    monkeypatch.setattr(settings, "llm_mode", "openai_compatible")
    monkeypatch.setattr(settings, "openai_compatible_base_url", "https://example.com/api/v1")
    monkeypatch.setattr(settings, "openai_compatible_api_key", "secret")
    monkeypatch.setattr(settings, "openai_compatible_model", "fallback-model")
    model = LLMProvider.get("qwen3.6-plus")
    assert model.model_name == "qwen3.6-plus"
