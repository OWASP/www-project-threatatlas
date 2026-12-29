import pytest

from app.ai.agent import _clip, build_agent
from app.ai.encryption import DecryptionError, decrypt_api_key, encrypt_api_key, mask_api_key
from app.models import AIConfig


def _cfg(**kw):
    return AIConfig(provider="openai", model_name="gpt-5.4", api_key_encrypted=encrypt_api_key("sk-test"), **kw)


def test_build_agent_passes_model_settings():
    agent = build_agent(_cfg(temperature=0.3, max_tokens=1234), enable_tools=False)
    assert agent.model_settings["temperature"] == 0.3
    assert agent.model_settings["max_tokens"] == 1234


def test_clip():
    assert _clip("a" * 500) == "a" * 200
    assert _clip("a" * 2000, 1000) == "a" * 1000
    assert _clip(None) is None


def test_decrypt_failure_and_mask():
    with pytest.raises(DecryptionError, match="re-enter"):
        decrypt_api_key(b"not-a-fernet-token")
    assert mask_api_key("sk-abcdefghijkl") == "sk-...****"
