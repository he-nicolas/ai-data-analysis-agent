# ADR 0001: Azure OpenAI provider via the v1 API with Entra ID auth

- Status: accepted
- Date: 2026-12-14

## Context

The agent supports Groq and OpenAI. For the Azure deployment it needs
Azure OpenAI models deployed in Microsoft Foundry, selectable with `LLM_PROVIDER=azure_openai`.

Azure OpenAI offers two client styles:

1. The legacy data-plane API: the `AzureOpenAI` / `AzureChatOpenAI` classes, with a
   required `api-version` query parameter that must be bumped periodically.
2. The **v1 API** (`https://<resource>.openai.azure.com/openai/v1/`): OpenAI-compatible,
   no `api-version`, usable with the standard `OpenAI` / `ChatOpenAI` clients.

Auth can be an API key or a Microsoft Entra ID token.

## Decision

- Use the **v1 API** through the existing `OpenAI` and `ChatOpenAI` clients, with only
  `base_url` changed. No new client classes and no API-version management; the Azure
  path shares code with the OpenAI path.
- **Default to Entra ID** (`DefaultAzureCredential` + bearer-token provider passed as
  `api_key`). If `AZURE_OPENAI_API_KEY` is set, use it instead (local fallback).
- `LLM_MODEL` / `GUARD_LLM_MODEL` hold **deployment names** for this provider.
- Create clients lazily (on first use), not at import time, so modules and tests can
  be imported without credentials.

## Consequences

- In Azure Container Apps, the app authenticates with its **managed identity** (role
  *Cognitive Services OpenAI User* on the Foundry resource). There is no Azure OpenAI key to
  store, rotate or leak. A secret store (e.g. Key Vault) only has to hold the remaining
  third-party secrets (Groq, LangSmith).
- Locally, `az login` is enough, because `DefaultAzureCredential` picks up the CLI login.
- Adds the `azure-identity` dependency.
- Switching providers (e.g. back to Groq) remains a single env var change.
