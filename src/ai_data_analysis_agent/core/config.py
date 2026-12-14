import os
from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str | None = None) -> str | None:
    """Read an env var, treating empty strings (e.g. `LLM_MODEL=` copied from
    .env.example) as unset so the default still applies."""
    return os.getenv(name) or default


class Settings:
    GROQ_API_KEY: str | None = _env("GROQ_API_KEY")
    OPENAI_API_KEY: str | None = _env("OPENAI_API_KEY")

    # Azure OpenAI (Microsoft Foundry). Endpoint is the resource URL, e.g.
    # https://<resource>.openai.azure.com. If AZURE_OPENAI_API_KEY is unset,
    # Entra ID (DefaultAzureCredential: az login locally, managed identity in Azure) is used.
    AZURE_OPENAI_ENDPOINT: str | None = _env("AZURE_OPENAI_ENDPOINT")
    AZURE_OPENAI_API_KEY: str | None = _env("AZURE_OPENAI_API_KEY")

    LLM_PROVIDER: str = _env("LLM_PROVIDER", "groq")
    # For azure_openai, these are *deployment* names, not model names.
    LLM_MODEL: str = _env("LLM_MODEL", "openai/gpt-oss-20b")
    GUARD_LLM_MODEL: str = _env("GUARD_LLM_MODEL", "llama-3.1-8b-instant")

    EXAMPLE_DB = _env("EXAMPLE_DB")
    EXAMPLE_FILE = _env("EXAMPLE_FILE")

    UPLOAD_DIR = _env("UPLOAD_DIR")
