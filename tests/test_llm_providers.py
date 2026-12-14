"""Provider wiring tests: no network calls, only client construction."""

import pytest
from langchain_openai import ChatOpenAI
from openai import OpenAI

from ai_data_analysis_agent.core import llm
from ai_data_analysis_agent.core.config import Settings


@pytest.fixture(autouse=True)
def _reset_client_cache():
    llm._get_client.cache_clear()
    yield
    llm._get_client.cache_clear()


@pytest.fixture
def azure(monkeypatch):
    monkeypatch.setattr(Settings, "LLM_PROVIDER", "azure_openai")
    monkeypatch.setattr(Settings, "AZURE_OPENAI_ENDPOINT", "https://my-res.openai.azure.com/")
    monkeypatch.setattr(Settings, "AZURE_OPENAI_API_KEY", None)
    monkeypatch.setattr(Settings, "LLM_MODEL", "gpt-main")
    return monkeypatch


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://my-res.openai.azure.com",
        "https://my-res.openai.azure.com/",
        "https://my-res.openai.azure.com/openai/v1",
        "https://my-res.openai.azure.com/openai/v1/",
    ],
)
def test_azure_base_url_normalized(monkeypatch, endpoint):
    monkeypatch.setattr(Settings, "AZURE_OPENAI_ENDPOINT", endpoint)
    assert llm._azure_base_url() == "https://my-res.openai.azure.com/openai/v1/"


def test_azure_requires_endpoint(azure):
    azure.setattr(Settings, "AZURE_OPENAI_ENDPOINT", None)
    with pytest.raises(ValueError, match="AZURE_OPENAI_ENDPOINT"):
        llm._get_client()


def test_azure_uses_api_key_when_set(azure):
    azure.setattr(Settings, "AZURE_OPENAI_API_KEY", "secret")
    client = llm._get_client()
    assert isinstance(client, OpenAI)
    assert str(client.base_url) == "https://my-res.openai.azure.com/openai/v1/"
    assert client.api_key == "secret"


def test_azure_falls_back_to_entra_id_token_provider(azure):
    credential = llm._azure_credential()
    assert callable(credential)


def test_azure_chat_model(azure):
    chat = llm.get_llm()
    assert isinstance(chat, ChatOpenAI)
    assert chat.model_name == "gpt-main"
    assert chat.openai_api_base == "https://my-res.openai.azure.com/openai/v1/"


def test_unknown_provider(monkeypatch):
    monkeypatch.setattr(Settings, "LLM_PROVIDER", "nope")
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        llm._get_client()
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        llm.get_llm()
