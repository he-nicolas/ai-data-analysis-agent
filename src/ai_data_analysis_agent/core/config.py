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
    GUARD_LLM_MODEL: str = _env("GUARD_LLM_MODEL", "openai/gpt-oss-20b")

    # Paths are relative to the working directory (repo root locally, /app in the image).
    EXAMPLE_DB: str = _env("EXAMPLE_DB", "data/example_db/Digital-Music-Store.db")
    EXAMPLE_FILE: str = _env("EXAMPLE_FILE", "data/example_file/Product-Sales-Region.xlsx")
    UPLOAD_DIR: str = _env("UPLOAD_DIR", "data/uploaded_files")
