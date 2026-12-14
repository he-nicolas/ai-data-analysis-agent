# ADR 0006: OpenTelemetry to Application Insights, alongside LangSmith

- Status: accepted
- Date: 2026-12-14

## Context

LangSmith shows what the agent did (prompts, tool calls, answers), but not how the service
behaves operationally: request rates, latency percentiles, failures, dependency calls, and
token usage per request. These belong in the platform's monitoring, next to the Container Apps
logs, where operations teams look.

## Decision

- **OpenTelemetry with the Azure Monitor distro** (`azure-monitor-opentelemetry`), enabled only
  when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, so local runs and tests are unaffected.
  - FastAPI requests are instrumented, with `/health` excluded (liveness probes every 30 s
    would be noise and cost ingestion).
  - Log records of the `ai_data_analysis_agent` loggers are exported and correlated with the
    request that produced them.
  - `run_agent` adds searchable attributes to the request span: `app.data_source`,
    `app.source_type`, `app.session_id`, `app.answerable`.
- **GenAI semantic conventions** via `opentelemetry-instrumentation-openai-v2`: every
  OpenAI / Azure OpenAI call becomes a span with model, input/output tokens and duration, the
  basis for cost per request. **Prompt and completion content is not captured** (the default);
  content inspection stays in LangSmith, which avoids storing user questions and data in two
  places.
- **Workspace-based Application Insights** on the existing Log Analytics workspace: no separate
  data store, and the workspace's daily ingestion cap still applies.
- **Keyless ingestion**: local auth is disabled on Application Insights. The backend's managed
  identity has *Monitoring Metrics Publisher* and exports with `DefaultAzureCredential`. The
  connection string then only identifies the resource and grants no access.
- `opentelemetry-util-genai` is pinned to `<1.2`: `opentelemetry-instrumentation-openai-v2`
  2.4b0 imports a module that util-genai 1.2 renamed, but declares only a lower bound. Both are
  beta packages; remove the pin once a compatible release exists.

## Consequences

- Two observability tools with distinct roles: LangSmith for LLM behaviour and debugging
  answers, Application Insights for service health, performance, failures and token usage.
- The frontend is not instrumented, so traces start at the backend.
- Telemetry needs both infrastructure (setting and role, via `infra/deploy.sh`) and code (via
  CD); the infrastructure was applied first, and older code ignores the setting.
