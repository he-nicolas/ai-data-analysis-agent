"""LLM provider abstraction.

Two entry points:
- `call_llm`: plain prompt -> text, used for the guardrail, SQL correction,
  pandas code generation and eval judging.
- `get_llm`: a LangChain chat model, used by the LangGraph agents.

Supported `LLM_PROVIDER` values: groq, openai, azure_openai.
"""

from functools import lru_cache
from typing import Callable, Optional

from groq import Groq
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_groq import ChatGroq
from langchain_openai import ChatOpenAI
from langsmith import traceable
from openai import OpenAI

from ai_data_analysis_agent.core.config import Settings

SUPPORTED_PROVIDERS = ("groq", "openai", "azure_openai")

_AZURE_TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"


def _azure_base_url() -> str:
    """Azure OpenAI v1 API base URL (OpenAI-compatible, no api-version needed)."""
    endpoint = Settings.AZURE_OPENAI_ENDPOINT
    if not endpoint:
        raise ValueError("AZURE_OPENAI_ENDPOINT must be set when LLM_PROVIDER=azure_openai")
    endpoint = endpoint.rstrip("/")
    if not endpoint.endswith("/openai/v1"):
        endpoint += "/openai/v1"
    return endpoint + "/"


def _azure_credential() -> str | Callable[[], str]:
    """API key if configured, otherwise an Entra ID bearer-token provider.

    The token provider is refreshed automatically by the OpenAI SDK on each
    request, and works with `az login` locally and a managed identity in Azure,
    so no secret is needed in production.
    """
    if Settings.AZURE_OPENAI_API_KEY:
        return Settings.AZURE_OPENAI_API_KEY

    from azure.identity import DefaultAzureCredential, get_bearer_token_provider

    return get_bearer_token_provider(DefaultAzureCredential(), _AZURE_TOKEN_SCOPE)


@lru_cache(maxsize=1)
def _get_client() -> Groq | OpenAI:
    """Raw SDK client for the configured provider, created on first use."""
    provider = Settings.LLM_PROVIDER
    if provider == "groq":
        return Groq(api_key=Settings.GROQ_API_KEY)
    if provider == "openai":
        return OpenAI(api_key=Settings.OPENAI_API_KEY)
    if provider == "azure_openai":
        return OpenAI(base_url=_azure_base_url(), api_key=_azure_credential())
    raise ValueError(f"Unknown LLM_PROVIDER: {provider!r} (expected one of {SUPPORTED_PROVIDERS})")


@traceable(name="llm_call")
def call_llm(prompt: str, model: Optional[str] = None) -> str:
    """Single-turn completion. For azure_openai, `model` is a deployment name."""
    response = _get_client().chat.completions.create(
        model=model or Settings.LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.choices[0].message.content


def get_llm() -> BaseChatModel:
    """LangChain chat model for the configured provider."""
    provider = Settings.LLM_PROVIDER
    if provider == "groq":
        return ChatGroq(api_key=Settings.GROQ_API_KEY, model=Settings.LLM_MODEL, temperature=0)
    if provider == "openai":
        return ChatOpenAI(api_key=Settings.OPENAI_API_KEY, model=Settings.LLM_MODEL, temperature=0)
    if provider == "azure_openai":
        return ChatOpenAI(
            base_url=_azure_base_url(),
            api_key=_azure_credential(),
            model=Settings.LLM_MODEL,
            temperature=0,
        )
    raise ValueError(f"Unknown LLM_PROVIDER: {provider!r} (expected one of {SUPPORTED_PROVIDERS})")
